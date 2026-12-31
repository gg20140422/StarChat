import asyncio
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock

import httpx

from star_chat.common import write_json
from star_chat.config import default_config
from star_chat.designer import propose
from star_chat.engine import Session
from star_chat.storage import Store
from star_chat.web import create_app
from star_chat.workspace import Conflict, Workspace


class LiveConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.space = Workspace(self.root)

    def test_hot_changes_and_conflict(self):
        ws = self.space
        rev = ws.revision
        original = ws.current
        data = default_config()
        data["workflow"]["preset"] = "direct"
        write_json(ws.path, data)
        with self.assertRaises(Conflict):
            ws.save(data, rev)
        self.assertEqual(len(ws.current.nodes), 1)
        self.assertEqual(len(original.nodes), 4)
        ws.path.write_text('{"incomplete"', encoding="utf8")
        self.assertEqual(len(ws.reload().nodes), 1)
        self.assertTrue(ws.warning)
        reopened = Workspace(self.root)
        self.assertTrue(reopened.warning)
        self.assertEqual(len(reopened.current.nodes), 1)
        reopened.save(reopened.read_version(ws.history()[0]), reopened.revision)
        self.assertEqual(len(reopened.current.nodes), 4)
        self.assertFalse(reopened.warning)

    def test_architecture_library(self):
        ws = self.space
        d = default_config()
        d["workflow"].update(preset="layers", layers=3, width=2)
        ws.store_design("两路", d, False)
        with self.assertRaises(Conflict):
            ws.store_design("两路", d, False)
        raw = json.loads(ws.design_path("两路").read_text(encoding="utf8"))
        self.assertNotIn("providers", raw)
        self.assertEqual(len(ws.load_design("两路", default_config())["nodes"]), 7)
        with self.assertRaises(ValueError):
            ws.design_path("../../config")

    def test_skill_snapshot(self):
        ws = self.space
        path = ws.root / "skills" / "guide.md"
        path.write_text("version 1", encoding="utf8")
        data = default_config()
        data["roles"]["member"]["skills"] = ["guide"]
        old = ws.save(data, ws.revision)
        path.write_text("version 2", encoding="utf8")
        new = ws.reload()
        self.assertEqual(old.skills.load("guide"), "version 1")
        self.assertEqual(new.skills.load("guide"), "version 2")

    def test_design_example_keeps_current_connections(self):
        data = default_config()
        data["runtime"]["concurrency"] = 2
        data["providers"]["test"] = {"url": "https://example.invalid/v1"}
        data["roles"]["member"].update(provider="test", model="sample")
        path = Path(__file__).resolve().parents[1] / "examples" / "双视角复核.json"
        design = json.loads(path.read_text(encoding="utf8"))
        loaded = self.space.apply_design(design, data)
        self.assertEqual(loaded["providers"], data["providers"])
        self.assertEqual(loaded["roles"]["member"]["model"], "sample")
        self.assertEqual(loaded["runtime"]["concurrency"], 2)
        self.assertEqual(loaded["nodes"][-1]["depends"], ["solution", "counterpoint", "review"])
        with self.assertRaises(ValueError):
            self.space.apply_design(dict(design, providers={}), data)

    def test_missing_skill_restart_and_recovery(self):
        ws = self.space
        path = self.root / "skills" / "notes.md"
        path.write_text("before", encoding="utf8")
        cfg = default_config()
        cfg["roles"]["member"]["skills"] = ["notes"]
        cfg["workflow"]["preset"] = "direct"
        ws.save(cfg, ws.revision)
        original = ws.path.read_bytes()
        path.unlink()
        self.assertEqual(ws.reload().skills.load("notes"), "before")
        reopened = Workspace(self.root)
        self.assertIn("离线演示", reopened.info()["warning"])
        self.assertEqual(original, ws.path.read_bytes())
        path.write_text("after", encoding="utf8")
        self.assertEqual(reopened.reload().skills.load("notes"), "after")
        self.assertEqual(len(reopened.current.nodes), 1)
        self.assertFalse(reopened.warning)

    def test_temp_keys_and_environment(self):
        ws = self.space
        d = default_config()
        p = d["providers"]["test"] = {"url":"https://example.invalid/v1", "key_env":"STAR_CHAT_MOCK_KEY"}
        ws.save(d,ws.revision,{"test":{"key":"only-test-data","remember":False}})
        self.assertEqual(ws.key("test",p),("only-test-data","临时"))
        self.assertNotIn("only-test-data",json.dumps(ws.info()))
        new = Workspace(ws.root)
        with patch.dict(os.environ, {"STAR_CHAT_MOCK_KEY":"test-binding"}):
            self.assertFalse(new.key("test",p)[0])
            write_json(new.root / "env.json", {p["key_env"]:p["url"]})
            self.assertEqual(new.key("test",p)[0],"test-binding")
            p["url"] = "https://other.invalid/v1"
            self.assertFalse(new.key("test",p)[0])
            self.assertFalse(ws.key("test",p)[0])

    @unittest.skipUnless(os.name == "nt", "DPAPI test is Windows only")
    def test_windows_vault_and_endpoint_binding(self):
        ws = self.space
        data = default_config()
        p = data["providers"]["test"] = {"url":"https://example.invalid/v1"}
        ws.save(data, ws.revision, {"test":{"key":"test-value-only","remember":True}})
        self.assertNotIn(b"test-value-only",(ws.root/"vault.json").read_bytes())
        self.assertEqual(Workspace(ws.root).key("test",p)[0],"test-value-only")
        p["url"] = "https://elsewhere.invalid/v1"
        self.assertEqual(ws.key("test",p)[0],"")
        ws.save(data,ws.revision)
        self.assertNotIn("test",ws.vault())

    def test_old_config_with_provider(self):
        data = default_config()
        data["providers"] = {"openai":{"url":"https://api.openai.com/v1", "key_env":"STAR_CHAT_MOCK_KEY"}}
        for role in data["roles"].values():
            role.update(model="gpt-4o-mini", provider="openai")
        file = self.root / "original.json"
        write_json(file, data)
        before = file.read_bytes()
        with patch.dict(os.environ, {"STAR_CHAT_MOCK_KEY":"old-cli"}):
            independent = Workspace(self.root, file)
            self.assertEqual(independent.keys(independent.current), {"openai":"old-cli"})
        self.assertEqual(file.read_bytes(),before)

    def test_history_memory_export(self):
        db = Store(self.root)
        self.addCleanup(db.close)
        session = Session([{"user":"q1","assistant":"a1"},{"user":"q2","assistant":"a2"}])
        chat = db.new_chat("guest","title",Session.parse(session.export()))
        db.remember("guest",chat,"summary",1)
        self.assertEqual(len(db.session("guest",chat).history),1)
        self.assertEqual(len(db.turns("guest",chat)),2)
        self.assertEqual(db.chats("guest","a2")[0]["id"],chat)
        with self.assertRaises(LookupError):
            db.turns("another",chat)
        db.delete("guest",chat)
        self.assertEqual(db.db.execute("SELECT count(*) FROM turns").fetchone()[0],0)


class LocalAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.app = create_app(self.root)
        self.addCleanup(self.app.state.db.close)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                       base_url="http://127.0.0.1:8765",headers={"X-Star-Chat":"1"})
        self.addAsyncCleanup(self.client.aclose)

    async def test_auth_and_owner_history(self):
        c = self.client
        guest = (await c.post("/api/import", json={"version":1,"history":[{"user":"q","assistant":"a"}]})).json()["chat"]
        actions = dict(name="用户一号",password="example-test-pass")
        r = await c.post("/api/account",json=dict(action="register", **actions))
        self.assertEqual(r.status_code,200)
        self.assertNotEqual(r.json()["id"],"guest")
        self.assertEqual((await c.get("/api/chats")).json(),[])
        self.assertEqual((await c.get("/api/chats/"+guest)).status_code,404)
        self.assertEqual((await c.delete("/api/chats/"+guest)).status_code,404)
        new = dict(name="新用户",password="new-example-test-pass")
        r = await c.post("/api/account",json=dict(action="change",previous=actions["password"],**new))
        self.assertEqual(r.json()["name"],new["name"])
        await c.post("/api/account",json={"action":"logout"})
        self.assertEqual(len((await c.get("/api/chats")).json()),1)
        self.assertEqual((await c.post("/api/account",json=dict(action="login",**new))).status_code,200)
        self.assertEqual((await c.get("/api/chats")).json(),[])

    async def test_proposal_and_web_save(self):
        c = self.client
        boot = (await c.get("/api/bootstrap")).json()
        body = dict(config=boot["config"],request="三人团队讨论两轮",provider="demo",model="Star Demo")
        new = (await c.post("/api/propose",json=body)).json()
        self.assertEqual(len(new["config"]["nodes"]),10)
        self.assertEqual((await c.get("/api/revision")).json()["revision"],boot["revision"])
        data = dict(config=new["config"],revision=boot["revision"])
        self.assertEqual((await c.put("/api/config",json=data)).status_code,200)
        self.assertEqual((await c.put("/api/config",json=data)).status_code,409)
        self.assertEqual((await c.post("/api/run",json=dict(question="q",revision=boot["revision"]))).status_code,409)

    async def test_history_marker_tracks_external_writes_and_local_edits(self):
        c = self.client
        tag = (await c.get("/api/bootstrap")).json()["history_tag"]
        async def current():
            return (await c.get("/api/revision")).json()["history_tag"]
        self.assertEqual(await current(), tag)
        cli = Store(self.root)
        self.addCleanup(cli.close)
        cid = cli.new_chat("guest", "来自另一个进程")
        external = await current()
        self.assertNotEqual(external, tag)
        await c.patch("/api/chats/"+cid, json={"title": "网页重命名"})
        updated = await current()
        self.assertNotEqual(updated, external)
        self.assertEqual(updated, await current())
        cli.delete("guest", cid)
        self.assertNotEqual(updated, await current())

    async def test_inspect_draft_accounts_for_ignored_inputs_and_retries(self):
        c = self.client
        ws = (await c.get("/api/config")).json()
        data = ws["config"]
        data["providers"]["local"] = {"url": "https://example.invalid/v1", "retries": 2}
        data["workflow"] = {"preset": "custom"}
        data["nodes"][0].update(provider="local", model="a")
        data["nodes"][1].update(provider="local", model="a")
        data["nodes"][-1].update(depends=["answer_1", "answer_2"], own_from="answer_1",
                                 prompt="请参考 $own，字面量 $$peers", provider="local", model="b")
        with patch("star_chat.engine.complete", new=AsyncMock()) as model:
            report = (await c.post("/api/preview/inspect", json={"config": data})).json()
            model.assert_not_called()
        self.assertEqual((report["nodes"], report["requests"], report["max_requests"]), (4, 3, 9))
        self.assertEqual(len(report["groups"]), 3)
        self.assertEqual(report["groups"][0]["max_requests"], 6)
        warnings = {w["node"]:w["message"] for w in report["warnings"]}
        self.assertIn("通往最终输出", warnings["answer_3"])
        self.assertIn("$peers", warnings["final"])
        self.assertNotIn("$own", warnings["final"])
        self.assertEqual((await c.get("/api/revision")).json()["revision"], ws["revision"])

    async def test_local_design_edits_actual_outputs_and_selected_nodes(self):
        ws = Workspace(self.root/"design")
        data = default_config()
        async def draft(text):
            return await propose(ws, data, text, "demo", "Star Demo")
        data["workflow"]["node_overrides"] = {"final":{"prompt":"旧总结 $previous"}}
        result = await draft("最终提示词改为：先给结论")
        self.assertEqual(result["config"]["nodes"][-1]["prompt"], "先给结论\n$previous")
        self.assertEqual(result["config"]["roles"], data["roles"])
        self.assertEqual(result["check"]["requests"], 0)
        self.assertEqual(result["check"]["warnings"], [])
        result = await draft("把节点 answer_2 的系统提示词改为：你负责检验多轮团队的分工")
        self.assertEqual(result["config"]["workflow"]["preset"], "n1")
        self.assertEqual(result["config"]["nodes"][1]["system"], "你负责检验多轮团队的分工")
        self.assertNotIn("system", result["config"]["nodes"][0])
        result = await draft("改成迭代优化，三轮，最终提示词改为：精简 $previous")
        self.assertEqual(result["config"]["nodes"][-1]["id"], "revise_3")
        self.assertEqual(result["config"]["nodes"][-1]["prompt"], "精简 $previous")
        data["workflow"] = {"preset": "custom"}
        data["outputs"] = ["answer_2", "final"]
        result = await draft("最终提示词改为：检查可行性")
        for idx in (1,-1):
            self.assertEqual(result["config"]["nodes"][idx]["prompt"], "检查可行性\n$previous")
        result = await draft("节点 answer_1 任务提示词改为：检查预算")
        self.assertEqual(result["config"]["nodes"][0]["prompt"], "检查预算")
        with self.assertRaisesRegex(ValueError, "不存在的节点"):
            await draft("把节点 answer_99 的提示词改为：检查日期")
        self.assertEqual(ws.history(), [])

    async def test_local_prompt_preview_uses_unsaved_draft(self):
        c = self.client
        boot = (await c.get("/api/bootstrap")).json()
        data = boot["config"]
        data["workflow"].update(preset="team", rounds=1, width=2)
        data["roles"]["reviser"].update(system="修订 $node", prompt="旧稿 $own 对照 $peers")
        body = dict(config=data, node="round_1_member_2", question="本地问题")
        with patch("star_chat.engine.complete", new=AsyncMock()) as model:
            result = (await c.post("/api/preview/messages", json=body)).json()
            model.assert_not_called()
        self.assertEqual(result["warning"], "")
        self.assertEqual(result["messages"][0]["content"], "修订 round_1_member_2")
        question = result["messages"][1]["content"]
        self.assertIn("本地问题", question)
        self.assertIn("示例自己的上一版 · round_0_member_2", question)
        self.assertIn("示例上游回答 · round_0_member_1", question)
        data["roles"]["reviser"]["prompt"] = "只读自己的稿件 $own"
        self.assertIn("$peers", (await c.post("/api/preview/messages", json=body)).json()["warning"])
        self.assertEqual((await c.get("/api/revision")).json()["revision"], boot["revision"])

    async def test_live_api_finish(self):
        c = self.client
        ws = (await c.get("/api/config")).json()
        body = dict(question="question",revision=ws["revision"])
        chat = (await c.post("/api/run",json=body)).json()["chat"]
        self.assertEqual((await c.post("/api/run",json=dict(**body,chat=chat))).status_code,409)
        result = await c.get("/api/chats/"+chat+"/events")
        self.assertIn('"type":"delta"',result.text)
        self.assertIn('"type":"done"',result.text)
        d = (await c.get("/api/chats/"+chat)).json()
        self.assertFalse(d["running"])
        self.assertEqual(d["turns"][0]["status"],"ok")

    async def test_regenerate_uses_original_prefix_and_leaves_source_intact(self):
        db = self.app.state.db
        c = self.client
        history = [{"user":str(i), "assistant":str(i*10)} for i in range(1,5)]
        cid = db.new_chat("guest", "原会话", Session(history, "摘要包含第3轮", 3))
        turns = db.turns("guest", cid)
        rev = (await c.get("/api/config")).json()["revision"]
        body = dict(question="编辑后的问题", revision=rev, branch_from=turns[1]["id"])
        self.assertEqual((await c.post("/api/run",json=body)).status_code, 400)
        body["chat"] = cid
        self.assertEqual((await c.post("/api/run",json={**body,"branch_from":99999})).status_code, 404)
        self.assertEqual(len(db.chats("guest")), 1)
        with patch("star_chat.web.run_turn", new=AsyncMock(return_value=("新回答",{}))) as run:
            new = (await c.post("/api/run", json=body)).json()["chat"]
            await c.get(f"/api/chats/{new}/events")
            self.assertEqual(run.await_args.args[1], Session(history[:1]))
            self.assertEqual(run.await_args.args[2], "编辑后的问题")
        self.assertNotEqual(cid,new)
        self.assertEqual(db.turns("guest", cid), turns)
        self.assertEqual(db.session("guest", new).history, history[:1]+[{"user":"编辑后的问题","assistant":"新回答"}])

    async def test_model_patch_validation(self):
        ws = Workspace(self.root/"temp")
        config = default_config()
        config["providers"]["x"] = {"url":"https://example.invalid/v1"}
        with patch("star_chat.designer.complete", new=AsyncMock(return_value='{"workflow":{"preset":"direct"}}')) as model:
            result = await propose(ws,config,"simplify","x","model")
            self.assertEqual(len(result["config"]["nodes"]),1)
            self.assertNotIn("https://example.invalid",model.call_args.args[2][-1]["content"])
        for bad in ['{"providers":{}}','{"roles":{"member":{"prompt":"$bad"}}}','not-json']:
            with patch("star_chat.designer.complete",new=AsyncMock(return_value=bad)):
                with self.assertRaises(ValueError):
                    await propose(ws,config,"request","x","model")
        self.assertEqual(len(ws.current.nodes),4)

