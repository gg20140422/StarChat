"""Loopback-only HTTP API. Each turn owns a snapshot and outlives the browser connection."""
import asyncio
import hashlib
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr

from . import __version__
from .attachments import MAX_FILE, MAX_FILES, recipients, upload_options, validate_file
from .blueprints import PRESETS
from .config import validate_provider
from .designer import propose
from .engine import Session, compact_session, inspect_workflow, preview_messages, run_turn
from .providers import APIError, probe
from .replay import adopt, prepare, start_branch
from .storage import Store, credentials
from .workspace import Conflict, Workspace

log = logging.getLogger("star_chat")
STATIC = Path(__file__).parent / "static"


class Account(BaseModel):
    action: Literal["login", "register", "change", "logout"]
    name: str = Field("", max_length=32)
    password: SecretStr = SecretStr("")
    previous: SecretStr = SecretStr("")


class Config(BaseModel):
    config: dict


class Credential(BaseModel):
    key: SecretStr
    remember: bool = False


class Save(Config):
    revision: str
    secrets: dict[str, Credential] = {}


class Proposal(Config):
    request: str = Field(min_length=1, max_length=6000)
    provider: str
    model: str


class PromptPreview(Config):
    node: str
    question: str = Field(min_length=1, max_length=12000)


class DesignFile(Config):
    design: dict


class Check(BaseModel):
    name: str
    provider: dict
    key: SecretStr | None = None
    model: str = ""


class Ask(BaseModel):
    question: str = Field(max_length=250000)
    chat: str = ""
    revision: str
    branch_from: int | None = Field(default=None, gt=0, strict=True)
    files: list[str] = Field(default_factory=list, max_length=MAX_FILES)
    file_scope: Literal["all", "roots"] = "all"


class Edit(BaseModel):
    title: str | None = None
    pinned: bool | None = None


class FileList(BaseModel):
    ids: list[str] = Field(max_length=MAX_FILES)


class NodeChoice(BaseModel):
    node: str = Field(min_length=1)


class RerunOptions(BaseModel):
    node: str = ""
    provider: str = ""
    model: str = ""


class ConfirmRerun(RerunOptions):
    tag: str = Field(min_length=1)
    instruction: str = Field("", max_length=6000)


class Job:
    def __init__(self, owner, cid, question):
        self.owner, self.cid, self.question = owner, cid, question
        self.trace = {}
        self.queues = set()
        self.task = None
        self.done = False

    def notify(self, event):
        if not self.queues:
            return
        # Freeze a snapshot before the next token can mutate self.trace. A
        # slow subscriber must not see later deltas both in the snapshot and
        # as separate events. Encode just once even with several viewers.
        message = None if event["type"] == "done" else packet(event)
        snapshot = None
        for q in list(self.queues):
            if q.full():
                while not q.empty():
                    q.get_nowait()
                if snapshot is None:
                    snapshot = packet({"type": "start", "trace": self.trace})
                q.put_nowait(snapshot)
                if message is not None:
                    continue
            q.put_nowait(message)

    async def events(self):
        q = asyncio.Queue(256)
        self.queues.add(q)
        try:
            if self.done:
                q.put_nowait(None)
            yield packet({"type": "start", "trace": self.trace})
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), 12)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if ev is None:
                    break
                yield ev
            yield packet({"type": "done"})
        finally:
            self.queues.discard(q)

    async def run(self, db, wf, keys, jobs, replay=None, files=(), file_scope="all"):
        status, answer = "error", ""
        try:
            answer, _ = await run_turn(wf, db.session(self.owner, self.cid), self.question,
                                       keys=keys, trace=self.trace, notify=self.notify, replay=replay,
                                       files=files, file_scope=file_scope)
            status = "ok"
        except asyncio.CancelledError:
            status = "cancelled"
            self.trace["error"] = "已停止生成。"
        except (ValueError, RuntimeError) as exc:
            self.trace["error"] = str(exc)
        except Exception:
            log.exception("Unexpected turn failure")
            self.trace["error"] = "运行失败，请查看本地终端。"
        finally:
            try:
                db.record(self.owner, self.cid, self.question, answer, status, self.trace, files)
            finally:
                jobs.pop(self.cid, None)
                self.done = True
                self.notify({"type": "done"})


def packet(event):
    return "data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n"


def create_app(root):
    db = Store(root)
    spaces, jobs, compacting = {}, {}, set()
    identity = hashlib.sha256(str(db.root).encode()).hexdigest()
    cookie = "star_chat_" + identity[:18]

    @asynccontextmanager
    async def lifespan(app):
        yield
        tasks = [j.task for j in jobs.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        db.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db = db

    def space(owner):
        if owner not in spaces:
            spaces[owner] = Workspace(db.profile(owner))
        return spaces[owner]

    def idle(cid):
        if cid in jobs or cid in compacting:
            raise Conflict("该对话有任务在执行。")

    @app.middleware("http")
    async def local(request: Request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if (not re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?", host)
                or (origin and origin not in ("http://"+host, "https://"+host))
                or request.headers.get("sec-fetch-site") == "cross-site"):
            return JSONResponse({"detail": "仅支持本机同源请求。"}, 403)
        if request.url.path.startswith("/api/"):
            if request.method != "GET" and request.headers.get("x-star-chat") != "1":
                return JSONResponse({"detail": "请求来源无效。"}, 403)
            length = request.headers.get("content-length", "0")
            if not re.fullmatch(r"[0-9]{1,18}", length) or int(length) > 10_000_000:
                return JSONResponse({"detail": "请求体太大。"}, 413)
            owner = db.authenticate(request.cookies.get(cookie))
            if not owner and request.url.path != "/api/account":
                res = JSONResponse({"detail": "登录已失效，请刷新。"}, 401)
                res.delete_cookie(cookie)
                return res
            request.state.owner = owner or "guest"
            expected = request.headers.get("x-star-owner")
            if expected and expected != request.state.owner:
                return JSONResponse({"detail": "账号已切换，请刷新后再试。"}, 409)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        return response

    @app.exception_handler(ValueError)
    @app.exception_handler(LookupError)
    @app.exception_handler(APIError)
    async def invalid(request, exc):
        code = 409 if isinstance(exc, Conflict) else 404 if isinstance(exc, LookupError) else 400
        return JSONResponse({"detail": str(exc)}, code)

    @app.post("/api/account")
    async def account(r: Request, spec: Account, response: Response):
        owner = r.state.owner
        name, password = spec.name.strip(), spec.password.get_secret_value()
        if spec.action == "register":
            owner = db.new_user(name, await asyncio.to_thread(credentials, name, password))
        elif spec.action == "login":
            owner = await asyncio.to_thread(db.verify, db.account(name), password)
        elif spec.action == "change":
            if owner == "guest":
                raise ValueError("访客请先注册账号。")
            await asyncio.to_thread(db.verify, db.account(db.user(owner)["name"]), spec.previous.get_secret_value())
            db.change(owner, name, await asyncio.to_thread(credentials, name, password))
        else:
            owner = "guest"
        db.logout(r.cookies.get(cookie, ""))
        if owner == "guest":
            response.delete_cookie(cookie)
        else:
            response.set_cookie(cookie, db.issue(owner), httponly=True, samesite="strict", max_age=86400*14)
        return db.user(owner)

    def listed(owner, q=""):
        return [dict(c, running=c["id"] in jobs) for c in db.chats(owner, q)]

    def history_tag(owner):
        active = [cid for cid, job in jobs.items() if job.owner == owner]
        marker = repr((owner, db.change_marker(), active))
        return hashlib.sha256(marker.encode()).hexdigest()[:24]

    @app.get("/api/ping")
    async def ping():
        return {"instance": identity}

    @app.get("/api/bootstrap")
    async def bootstrap(r: Request):
        owner = r.state.owner
        return dict(user=db.user(owner), history_tag=history_tag(owner), chats=listed(owner),
                    version=__version__, presets=PRESETS, uploads=upload_options(), **space(owner).info())

    @app.get("/api/config")
    async def current(r: Request):
        return space(r.state.owner).info()

    @app.get("/api/revision")
    async def revision(r: Request):
        ws = space(r.state.owner)
        ws.reload()
        return dict(revision=ws.revision, warning=ws.warning, owner=r.state.owner,
                    history_tag=history_tag(r.state.owner), skills=ws.current.skills.names())

    @app.post("/api/preview")
    async def preview(r: Request, body: Config):
        return space(r.state.owner).validate(body.config).data

    @app.post("/api/preview/messages")
    async def messages(r: Request, body: PromptPreview):
        wf = space(r.state.owner).validate(body.config)
        return preview_messages(wf, body.node, body.question)

    @app.post("/api/preview/inspect")
    async def inspect_draft(r: Request, body: Config):
        return inspect_workflow(space(r.state.owner).validate(body.config))

    @app.put("/api/config")
    async def save(r: Request, body: Save):
        ws = space(r.state.owner)
        secrets = {k: {"key": v.key.get_secret_value(), "remember": v.remember} for k,v in body.secrets.items()}
        ws.save(body.config, body.revision, secrets)
        return ws.info()

    @app.get("/api/versions/{stamp}")
    async def version(r: Request, stamp: str):
        ws = space(r.state.owner)
        return ws.validate(ws.read_version(stamp)).data

    @app.get("/api/designs")
    async def designs(r: Request):
        return space(r.state.owner).library_names()

    @app.post("/api/preview/design")
    async def import_design(r: Request, body: DesignFile):
        return space(r.state.owner).apply_design(body.design, body.config)

    @app.put("/api/designs/{name}")
    async def save_design(r: Request, name: str, body: Config, overwrite: bool = False):
        return space(r.state.owner).store_design(name, body.config, overwrite)

    @app.post("/api/designs/{name}")
    async def load_design(r: Request, name: str, body: Config):
        return space(r.state.owner).load_design(name, body.config)

    @app.delete("/api/designs/{name}")
    async def remove_design(r: Request, name: str):
        ws = space(r.state.owner)
        ws.design_path(name).unlink(missing_ok=True)
        return ws.library_names()

    @app.post("/api/check")
    async def check(r: Request, body: Check):
        validate_provider(body.name, body.provider)
        key = (body.key.get_secret_value().strip() if body.key is not None else
               space(r.state.owner).key(body.name, body.provider)[0])
        return await probe(body.provider, key, body.model)

    @app.get("/api/files")
    async def file_library(r: Request, q: str = "", offset: int = Query(default=0, ge=0, le=10_000_000)):
        return db.library(r.state.owner, q, offset)

    @app.post("/api/files/check")
    async def validate_draft(r: Request, body: FileList):
        return db.existing_files(r.state.owner, body.ids)

    @app.post("/api/files")
    async def upload(r: Request, name: str):
        # Stream the raw file with an enforced limit, even for chunked requests.
        # The filename is display metadata only, never a filesystem path.
        data = bytearray()
        async for chunk in r.stream():
            if len(data) + len(chunk) > MAX_FILE:
                raise HTTPException(413, "单个文件不能超过 8 MiB。")
            data.extend(chunk)
        item = await asyncio.to_thread(validate_file, name, bytes(data))
        return db.stage_file(r.state.owner, item)

    @app.get("/api/files/{file_id}")
    async def download(r: Request, file_id: str, preview: bool = False):
        item, = db.files(r.state.owner, [file_id])
        if preview and item.kind == "text":
            return Response(item.text, media_type="text/plain")
        if preview and item.kind == "image":
            return Response(item.data, media_type=item.mime)
        return Response(item.data, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(item.name, safe="")})

    @app.delete("/api/files/{file_id}")
    async def discard(r: Request, file_id: str):
        db.discard_file(r.state.owner, file_id)
        return {"ok": True}

    @app.post("/api/propose")
    async def design(r: Request, body: Proposal):
        return await propose(space(r.state.owner), body.config, body.request, body.provider, body.model)

    @app.get("/api/chats")
    async def chats(r: Request, q: str = ""):
        return listed(r.state.owner, q)

    @app.get("/api/chats/{cid}")
    async def detail(r: Request, cid: str):
        o = r.state.owner
        return dict(**db.chat(o, cid), turns=db.turns(o, cid), running=cid in jobs)

    @app.get("/api/chats/{cid}/fork")
    async def fork_pair(r: Request, cid: str):
        return db.fork_pair(r.state.owner, cid)

    @app.patch("/api/chats/{cid}")
    async def edit(r: Request, cid: str, data: Edit):
        db.edit(r.state.owner, cid, **data.model_dump())
        return listed(r.state.owner)

    @app.delete("/api/chats/{cid}")
    async def delete(r: Request, cid: str):
        idle(cid)
        db.delete(r.state.owner, cid)
        return listed(r.state.owner)

    @app.post("/api/import")
    async def import_chat(r: Request, body: dict):
        return {"chat": db.new_chat(r.state.owner, body.get("title", "导入的对话"), Session.parse(body))}

    @app.post("/api/chats/{cid}/compact")
    async def compact(r: Request, cid: str):
        o = r.state.owner
        idle(cid)
        ws, session = space(o), db.session(o, cid)
        wf = ws.reload()
        compacting.add(cid)
        try:
            count = await compact_session(wf, session, ws.keys(wf))
            db.remember(o, cid, session.memory, count)
            return {"memory": session.memory}
        finally:
            compacting.discard(cid)

    def launch(owner, cid, question, wf, keys, replay=None, files=(), file_scope="all"):
        job = jobs[cid] = Job(owner, cid, question)
        job.task = asyncio.create_task(job.run(db, wf, keys, jobs, replay, files, file_scope))
        return {"chat": cid}

    @app.post("/api/chats/{cid}/turns/{turn}/adopt")
    async def use_answer(r: Request, cid: str, turn: int, body: NodeChoice):
        owner = r.state.owner
        db.chat(owner, cid)
        idle(cid)
        return {"chat": adopt(db, owner, cid, turn, body.node)}

    def rerun_plan(owner, cid, turn, options, instruction=""):
        source = db.turn(owner, cid, turn)
        idle(cid)
        ws = space(owner)
        wf = ws.reload()
        if ws.warning:
            raise Conflict("请先修复配置再重跑。" + ws.warning)
        return prepare(wf, source, options.node, options.provider, options.model, instruction)

    @app.post("/api/chats/{cid}/turns/{turn}/rerun/preview")
    async def plan_rerun(r: Request, cid: str, turn: int, body: RerunOptions):
        return rerun_plan(r.state.owner, cid, turn, body).report

    @app.post("/api/chats/{cid}/turns/{turn}/rerun")
    async def execute_rerun(r: Request, cid: str, turn: int, body: ConfirmRerun):
        owner = r.state.owner
        plan = rerun_plan(owner, cid, turn, body, body.instruction)
        keys = space(owner).keys(plan.workflow)
        files = db.files(owner, plan.file_ids)
        target = start_branch(db, owner, cid, turn, plan, body.tag)
        return launch(owner, target, plan.question, plan.workflow, keys, plan, files)

    @app.post("/api/run")
    async def start(r: Request, body: Ask):
        owner = r.state.owner
        ws = space(owner)
        wf = ws.reload()
        if body.revision != ws.revision:
            raise Conflict("配置已变更，请核对模型和架构后重新发送。")
        if body.files and ws.warning:
            raise Conflict("请先修复配置，核对接收附件的模型。" + ws.warning)
        files = db.files(owner, body.files)
        recipients(wf, [f.metadata() for f in files], body.file_scope)
        question = body.question.strip()
        if not question and files:
            question = "请阅读附件，概括主要内容并列出重点。"
        if not question:
            raise ValueError("请输入问题。")
        keys = ws.keys(wf)
        cid = body.chat
        if cid:
            db.chat(owner, cid)
            idle(cid)
            if body.branch_from is not None:
                cid = db.branch_before(owner, cid, body.branch_from, question)
        elif body.branch_from is not None:
            raise ValueError("请指定原对话。")
        else:
            title = files[0].name if files and not body.question.strip() else question
            cid = db.new_chat(owner, " ".join(title.split())[:36])
        return launch(owner, cid, question, wf, keys, files=files, file_scope=body.file_scope)

    @app.get("/api/chats/{cid}/events")
    async def events(r: Request, cid: str):
        db.chat(r.state.owner, cid)
        job = jobs.get(cid)
        return StreamingResponse(job.events() if job else iter([packet({"type":"done"})]),
                                 media_type="text/event-stream")

    @app.post("/api/chats/{cid}/stop")
    async def stop(r: Request, cid: str):
        db.chat(r.state.owner, cid)
        if cid in jobs:
            jobs[cid].task.cancel()
        return {"ok": True}

    if (STATIC / "index.html").exists():
        app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
    return app

