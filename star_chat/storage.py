"""Account-scoped SQLite history. Account passwords protect app access, not the OS files."""
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from pathlib import Path

from .attachments import DRAFT_LIFETIME, MAX_FILES, Attachment, validate_batch
from .engine import Session


def uid():
    return secrets.token_hex(16)


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def credentials(name, password):
    if not re.fullmatch(r"[\w.-]{2,32}", name) or name.casefold() in {"guest", "访客", "本地访客"}:
        raise ValueError("用户名需为 2～32 个汉字、字母、数字、点、短横线或下划线。")
    if not 8 <= len(password) <= 256:
        raise ValueError("密码长度需为 8～256 位。")
    salt = secrets.token_bytes(16)
    return salt, password_hash(password, salt)


class Store:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "star.db", timeout=5, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS users(
                id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE, salt BLOB, digest BLOB);
            INSERT OR IGNORE INTO users VALUES ('guest','本地访客',NULL,NULL);
            CREATE TABLE IF NOT EXISTS tokens(
                hash TEXT PRIMARY KEY, owner TEXT REFERENCES users(id) ON DELETE CASCADE,
                expires REAL);
            CREATE TABLE IF NOT EXISTS chats(
                id TEXT PRIMARY KEY, owner TEXT REFERENCES users(id) ON DELETE CASCADE,
                title TEXT, updated REAL, pinned INTEGER DEFAULT 0,
                memory TEXT DEFAULT '', compressed INTEGER DEFAULT 0);
            CREATE INDEX IF NOT EXISTS chats_by_user ON chats(owner, pinned DESC,updated DESC);
            CREATE TABLE IF NOT EXISTS turns(
                id INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT REFERENCES chats(id) ON DELETE CASCADE,
                question TEXT, answer TEXT, status TEXT, trace TEXT, created REAL);
            CREATE INDEX IF NOT EXISTS turns_by_chat ON turns(chat,id);
            -- Removing an original deletes only the link. Each branch owns
            -- its own independent transcript, memory and node traces.
            CREATE TABLE IF NOT EXISTS forks(
                child TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
                parent_turn INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
                position INTEGER NOT NULL, kind TEXT NOT NULL, node TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS forks_by_turn ON forks(parent_turn);
            CREATE TABLE IF NOT EXISTS attachments(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL, kind TEXT NOT NULL, mime TEXT NOT NULL, created REAL NOT NULL,
                content BLOB NOT NULL);
            CREATE INDEX IF NOT EXISTS files_by_owner ON attachments(owner,created);
            CREATE TABLE IF NOT EXISTS turn_files(
                turn INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
                file TEXT NOT NULL REFERENCES attachments(id), PRIMARY KEY(turn,file));
            CREATE INDEX IF NOT EXISTS turns_by_file ON turn_files(file);
        """)
        with self.db:
            self._expire_files()

    def close(self):
        self.db.close()

    def change_marker(self):
        # SQLite's data_version only advances on commits made by a different
        # connection (for example the CLI). Include local writes as well.
        return self.db.total_changes, self.db.execute("PRAGMA data_version").fetchone()[0]

    def profile(self, owner):
        return self.root / "profiles" / owner

    def _expire_files(self):
        self.db.execute("""DELETE FROM attachments WHERE created<? AND NOT EXISTS
                         (SELECT 1 FROM turn_files WHERE file=attachments.id)""",
                        (time.time() - DRAFT_LIFETIME,))

    def _store_file(self, owner, item):
        self.db.execute("INSERT INTO attachments VALUES (?,?,?,?,?,?,?)",
                        (item.id, owner, item.name, item.kind, item.mime, time.time(), item.data))

    def stage_file(self, owner, item):
        with self.db:
            self._expire_files()
            size, count = self.db.execute("""SELECT coalesce(sum(length(content)),0), count(*)
                FROM attachments a WHERE owner=? AND NOT EXISTS
                (SELECT 1 FROM turn_files WHERE file=a.id)""", (owner,)).fetchone()
            if size + len(item.data) > 128 * 1024 * 1024 or count >= 128:
                raise ValueError("本地暂存区已满，请移除未发送的附件。")
            self._store_file(owner, item)
        return item.metadata()

    def discard_file(self, owner, file_id):
        # Removing a draft must never remove a file shared by saved turns.
        with self.db:
            self.db.execute("""DELETE FROM attachments WHERE owner=? AND id=? AND NOT EXISTS
                (SELECT 1 FROM turn_files WHERE file=attachments.id)""", (owner, file_id))

    def library(self, owner, query="", offset=0, limit=40):
        """Return one row per saved attachment without reading the file blobs into Python."""
        rows = self.db.execute("""WITH recent AS (
               SELECT a.id,max(tf.turn) AS latest,count(*) AS uses FROM attachments a
               JOIN turn_files tf ON a.id=tf.file JOIN turns t ON t.id=tf.turn
               JOIN chats c ON c.id=t.chat AND c.owner=a.owner
               WHERE a.owner=? AND instr(lower(a.name),lower(?))>0 GROUP BY a.id)
            SELECT a.id,a.name,a.mime,a.kind,length(a.content) AS size,r.uses,
                   c.title,t.created AS last_used,json_extract(t.trace,'$.file_scope') AS scope
            FROM recent r JOIN attachments a ON a.id=r.id JOIN turns t ON t.id=r.latest
            JOIN chats c ON c.id=t.chat ORDER BY last_used DESC,a.id LIMIT ? OFFSET ?""",
            (owner, query.strip(), limit+1, offset)).fetchall()
        return dict(items=[dict(row) for row in rows[:limit]], more=len(rows)>limit)

    def existing_files(self, owner, ids):
        return [dict(r) for file_id in ids for r in self.db.execute("""
            SELECT id,name,kind,mime,length(content) AS size FROM attachments a
            WHERE owner=? AND id=? AND (created>=? OR EXISTS
            (SELECT 1 FROM turn_files WHERE file=a.id))""", (owner,file_id,time.time()-DRAFT_LIFETIME))]

    def files(self, owner, ids):
        if len(ids) > MAX_FILES or len(ids) != len(set(ids)):
            raise ValueError("每次最多发送 6 个不同的附件。")
        result = []
        for file_id in ids:
            row = self.db.execute("""SELECT id,name,kind,mime,content FROM attachments a
                WHERE owner=? AND id=? AND (created>=? OR EXISTS
                (SELECT 1 FROM turn_files WHERE file=a.id))""",
                (owner, file_id, time.time() - DRAFT_LIFETIME)).fetchone()
            if not row:
                raise LookupError("附件已过期或不存在，请移除后重新上传。")
            result.append(Attachment(*row))
            validate_batch(result)
        return result

    def _link_files(self, owner, turn, files):
        for item in files:
            # A CLI file may be new. The source of a running branch may also
            # have been deleted since launch. Preserve this job's snapshot.
            if not self.db.execute("SELECT 1 FROM attachments WHERE id=? AND owner=?",
                                   (item.id, owner)).fetchone():
                self._store_file(owner, item)
            self.db.execute("INSERT INTO turn_files VALUES (?,?)", (turn, item.id))

    def new_user(self, name, salt_digest):
        owner = uid()
        try:
            with self.db:
                self.db.execute("INSERT INTO users VALUES (?,?,?,?)", (owner, name, *salt_digest))
        except sqlite3.IntegrityError:
            raise ValueError("用户名已存在。") from None
        return owner

    def user(self, owner):
        row = self.db.execute("SELECT id,name FROM users WHERE id=?", (owner,)).fetchone()
        if not row:
            raise LookupError("账号不存在。")
        return dict(row)

    def account(self, name):
        return self.db.execute("SELECT * FROM users WHERE name=? AND id!='guest'", (name,)).fetchone()

    @staticmethod
    def verify(row, password):
        digest = password_hash(password, row["salt"] if row else bytes(16))
        if not row or not hmac.compare_digest(digest, row["digest"]):
            raise ValueError("用户名或密码不正确。")
        return row["id"]

    def change(self, owner, name, salt_digest):
        try:
            with self.db:
                self.db.execute("UPDATE users SET name=?,salt=?,digest=? WHERE id=? AND id!='guest'",
                                (name, *salt_digest, owner))
                self.db.execute("DELETE FROM tokens WHERE owner=?", (owner,))
        except sqlite3.IntegrityError:
            raise ValueError("用户名已存在。") from None

    def issue(self, owner):
        token = secrets.token_urlsafe(32)
        with self.db:
            self.db.execute("DELETE FROM tokens WHERE expires<?", (time.time(),))
            self.db.execute("INSERT INTO tokens VALUES (?,?,?)",
                            (self._token(token), owner, time.time()+86400*14))
        return token

    @staticmethod
    def _token(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def authenticate(self, token):
        if not token:
            return "guest"
        row = self.db.execute("SELECT owner FROM tokens WHERE hash=? AND expires>?",
                              (self._token(token), time.time())).fetchone()
        return row[0] if row else None

    def logout(self, token):
        with self.db:
            self.db.execute("DELETE FROM tokens WHERE hash=?", (self._token(token),))

    def chats(self, owner, q=""):
        result = []
        for r in self.db.execute("""
            SELECT c.id,c.title,c.updated,c.pinned,p.id AS parent,f.parent_turn,f.position,f.kind,f.node
            FROM chats c LEFT JOIN forks f ON f.child=c.id
            LEFT JOIN turns t ON t.id=f.parent_turn LEFT JOIN chats p ON p.id=t.chat AND p.owner=c.owner
            WHERE c.owner=? AND (?='' OR instr(lower(c.title),lower(?))>0 OR EXISTS(
                SELECT 1 FROM turns WHERE chat=c.id AND
                (instr(lower(question),lower(?))>0 OR instr(lower(answer),lower(?))>0 OR EXISTS(
                    SELECT 1 FROM turn_files tf JOIN attachments a ON a.id=tf.file
                    WHERE tf.turn=turns.id AND a.owner=c.owner AND instr(lower(a.name),lower(?))>0))))
            ORDER BY c.pinned DESC, c.updated DESC""", (owner, q, q, q, q, q)):
            item = {k: r[k] for k in ("id", "title", "updated", "pinned")}
            if r["parent"]:
                item["origin"] = {k: r[k] for k in ("parent", "parent_turn", "position", "kind", "node")}
            result.append(item)
        return result

    def chat(self, owner, cid):
        row = self.db.execute("SELECT * FROM chats WHERE owner=? AND id=?", (owner, cid)).fetchone()
        if not row:
            raise LookupError("未找到此对话。")
        return dict(row)

    def new_chat(self, owner, title, session=None):
        cid = uid()
        with self.db:
            self.db.execute("INSERT INTO chats(id,owner,title,updated,memory,compressed) VALUES (?,?,?,?,?,?)",
                            (cid, owner, title.strip()[:80] or "新对话", time.time(),
                             session.memory if session else "", session.compressed if session else 0))
            if session:
                self.db.executemany("""INSERT INTO turns(chat,question,answer,status,trace,created)
                     VALUES (?,?,?,'ok','{}',?)""", ((cid, t["user"], t["assistant"], time.time())
                                                     for t in session.history))
        return cid

    def turn(self, owner, cid, turn):
        row = self.db.execute("""SELECT t.* FROM turns t JOIN chats c ON c.id=t.chat
            WHERE c.owner=? AND c.id=? AND t.id=?""", (owner, cid, turn)).fetchone()
        if not row:
            raise LookupError("未找到这条消息。")
        return dict(row, trace=json.loads(row["trace"]))

    def fork_pair(self, owner, child):
        """Return just the two diverging turns, not the other chat's entire history."""
        self.chat(owner, child)
        row = self.db.execute("""SELECT t.chat,f.parent_turn,f.position FROM forks f
            JOIN turns t ON t.id=f.parent_turn WHERE f.child=?""", (child,)).fetchone()
        if not row:
            raise LookupError("原对话或分支关联已不存在。")
        parent = self.turn(owner, row["chat"], row["parent_turn"])
        first = self.db.execute("SELECT id FROM turns WHERE chat=? ORDER BY id LIMIT 1 OFFSET ?",
                                (child, row["position"]-1)).fetchone()
        return dict(parent=parent, child=self.turn(owner, child, first[0]) if first else None)

    def branch_before(self, owner, cid, turn, title, *, kind="edit", node="", adopted=None):
        """Fork the transcript immediately before a particular question."""
        target = uid()
        with self.db:
            chat = self.chat(owner, cid)
            if not self.db.execute("SELECT 1 FROM turns WHERE chat=? AND id=?", (cid, turn)).fetchone():
                raise LookupError("未找到要重新生成的消息。")
            position, earlier = self.db.execute("""
                SELECT count(*)+1, count(CASE WHEN status='ok' THEN 1 END)
                FROM turns WHERE chat=? AND id<?""", (cid, turn)).fetchone()
            # A summary cannot be split. Drop it if it includes the selected
            # question or a later answer, and use the retained text instead.
            keep = chat["compressed"] <= earlier
            prefix = {"rerun": "重跑", "retry": "续跑", "adopt": "采纳"}.get(kind, "分支")
            self.db.execute("""
                INSERT INTO chats(id,owner,title,updated,memory,compressed) VALUES (?,?,?,?,?,?)
            """, (target, owner, prefix + " · " + " ".join(title.split())[:36], time.time(),
                  chat["memory"] if keep else "", chat["compressed"] if keep else 0))
            self.db.execute("""
                INSERT INTO turns(chat,question,answer,status,trace,created)
                SELECT ?,question,answer,status,trace,created FROM turns
                WHERE chat=? AND id<? ORDER BY id
            """, (target, cid, turn))
            # Pair copied turns by position, since turn ids are global and can
            # have gaps. Branches share immutable file bytes, not a chat link.
            if position > 1:
                self.db.execute("""WITH original AS (
                    SELECT id,row_number() OVER (ORDER BY id) AS pos FROM turns WHERE chat=? AND id<?),
                    copied AS (SELECT id,row_number() OVER (ORDER BY id) AS pos FROM turns WHERE chat=?)
                    INSERT INTO turn_files(turn,file)
                    SELECT copied.id,tf.file FROM original JOIN copied USING(pos)
                    JOIN turn_files tf ON tf.turn=original.id""", (cid, turn, target))
            self.db.execute("INSERT INTO forks VALUES (?,?,?,?,?)", (target, turn, position, kind, node))
            if adopted is not None:
                new = self.db.execute("""INSERT INTO turns(chat,question,answer,status,trace,created)
                    VALUES (?,?,?,'ok',?,?)""", (target, adopted["question"], adopted["answer"],
                                                json.dumps(adopted, ensure_ascii=False), time.time()))
                self.db.execute("INSERT INTO turn_files SELECT ?,file FROM turn_files WHERE turn=?",
                                (new.lastrowid, turn))
        return target

    def edit(self, owner, cid, *, title=None, pinned=None):
        row = self.chat(owner, cid)
        with self.db:
            self.db.execute("UPDATE chats SET title=?,pinned=? WHERE owner=? AND id=?",
                            ((title or "").strip()[:80] or row["title"],
                             row["pinned"] if pinned is None else int(pinned), owner, cid))

    def delete(self, owner, cid):
        self.chat(owner, cid)
        with self.db:
            refs = self.db.execute("""SELECT DISTINCT file FROM turn_files tf
                JOIN turns t ON t.id=tf.turn WHERE t.chat=?""", (cid,)).fetchall()
            self.db.execute("DELETE FROM chats WHERE owner=? AND id=?", (owner, cid))
            self.db.executemany("""DELETE FROM attachments WHERE owner=? AND id=? AND NOT EXISTS
                (SELECT 1 FROM turn_files WHERE file=attachments.id)""", ((owner, r[0]) for r in refs))

    def session(self, owner, cid, full=False):
        row = self.chat(owner, cid)
        history = [dict(user=r[0], assistant=r[1]) for r in self.db.execute(
            "SELECT question,answer FROM turns WHERE chat=? AND status='ok' ORDER BY id", (cid,))]
        return Session(history if full else history[row["compressed"]:], row["memory"],
                       row["compressed"] if full else 0)

    def remember(self, owner, cid, memory, count):
        self.chat(owner, cid)
        with self.db:
            self.db.execute("UPDATE chats SET memory=?, compressed=compressed+?, updated=? WHERE id=? AND owner=?",
                            (memory, count, time.time(), cid, owner))

    def turns(self, owner, cid):
        self.chat(owner, cid)
        result = []
        for r in self.db.execute("SELECT * FROM turns WHERE chat=? ORDER BY id", (cid,)):
            t = dict(r)
            t["trace"] = json.loads(t["trace"])
            result.append(t)
        return result

    def record(self, owner, cid, question, answer, status, trace, files=()):
        self.chat(owner, cid)
        now = time.time()
        with self.db:
            new = self.db.execute("""INSERT INTO turns(chat,question,answer,status,trace,created)
                             VALUES (?,?,?,?,?,?)""",
                            (cid, question, answer, status, json.dumps(trace, ensure_ascii=False), now))
            self._link_files(owner, new.lastrowid, files)
            self.db.execute("UPDATE chats SET updated=? WHERE id=? AND owner=?", (now, cid, owner))

