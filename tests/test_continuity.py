import contextlib
import copy
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from star_chat.cli import chat_loop
from star_chat.common import read_json
from star_chat.designer import local_patch
from star_chat.engine import Session, compact_session, history_messages
from star_chat.storage import Store
from star_chat.workspace import Workspace


class ContinuityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = Store(self.root)
        self.addCleanup(self.db.close)
        self.ws = Workspace(self.db.profile("guest"))

    async def commands(self, *lines):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch("builtins.input", side_effect=[*lines, "/exit"]), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            await chat_loop(self.root)
        self.assertEqual(stderr.getvalue(), "")
        return stdout.getvalue()

    async def test_cli_design_cancel_apply_library_restore(self):
        before = self.ws.path.read_bytes()
        output = await self.commands("/design 三人团队讨论两轮", "", "", "n")
        self.assertIn("已取消", output)
        self.assertEqual(before, self.ws.path.read_bytes())
        output = await self.commands("/save-design 初始", "/design 三人团队讨论两轮", "", "", "y",
                                     "/save-design 团队 A", "/designs", "/load-design 初始", "y")
        self.assertIn("10 个节点", output)
        self.assertEqual(self.ws.reload().data["workflow"]["preset"], "n1")
        self.assertIn("团队 A", self.ws.library_names())
        await self.commands("/versions", "/restore 1", "y")
        self.assertEqual(len(self.ws.reload().nodes), 10)

    async def test_cli_model_selection(self):
        await self.commands("/model", "2", "1", "demo-b")
        wf = self.ws.reload()
        self.assertEqual(wf.resolve_role(wf.nodes["answer_2"])["model"], "demo-b")
        self.assertEqual(wf.resolve_role(wf.nodes["answer_1"])["model"], "Star Demo")
        await self.commands("/mode custom", "/model", "3", "1", "demo-c")
        self.assertEqual(self.ws.reload().nodes["answer_3"]["model"], "demo-c")
        await self.commands("/model", "0", "1", "demo-all", "y")
        wf = self.ws.reload()
        self.assertEqual({wf.resolve_role(n)["model"] for n in wf.nodes.values()}, {"demo-all"})

    async def test_cli_inspects_without_requests(self):
        output = await self.commands("/check")
        self.assertIn("正常发出 0 次模型请求", output)
        self.assertIn("4 个节点 · 离线演示", output)

    async def test_cli_compare_historical_nodes_in_requested_order(self):
        chat = self.db.new_chat("guest", "轨迹")
        def result(i):
            return dict(stage="回答", provider="demo", model=f"模型{i}", answer=f"样本{i}",
                        status="ok" if i != 2 else "error", error="" if i != 2 else "中途停止")
        trace = dict(question="历史问题", nodes={f"a{i}": result(i) for i in range(4)})
        self.db.record("guest", chat, "历史问题", "结果", "ok", trace)
        output = await self.commands("/chats", "/use 1", "/compare a3 a2 a3")
        self.assertIn("历史问题", output)
        self.assertLess(output.index("样本3"), output.index("样本2"))
        self.assertIn("中途停止", output)
        self.assertEqual(output.count("样本3"), 1)
        self.assertNotIn("样本1", output)

    async def test_cli_branch_before_selected_question(self):
        history = [{"user": f"问题{i}", "assistant": f"回答{i}"} for i in range(1, 5)]
        original = self.db.new_chat("guest", "原记录", Session(history, "前三轮的摘要", 3))
        file = self.root / "分支.json"
        output = await self.commands("/use 1", "/history", "/branch 2", f'/save "{file}"')
        self.assertIn("保留前 1 轮", output)
        self.assertIn("[2] 你> 问题2", output)
        self.assertEqual(read_json(file), Session(history[:1]).export())
        self.assertEqual(self.db.session("guest", original, full=True), Session(history, "前三轮的摘要", 3))
        self.assertEqual(len(self.db.chats("guest")), 2)

    def test_branch_preserves_only_eligible_memory_and_earlier_traces(self):
        db = self.db
        chat = db.new_chat("guest", "原对话")
        for i, status in enumerate(["ok", "cancelled", "ok", "ok"]):
            db.record("guest", chat, f"问题{i}", f"回答{i}", status, {"step": i})
        db.remember("guest", chat, "涵盖问题0、问题2", 2)
        turns = db.turns("guest", chat)
        early = db.branch_before("guest", chat, turns[2]["id"], "早")
        self.assertEqual(db.session("guest", early).memory, "")
        self.assertEqual(len(db.session("guest", early).history), 1)
        later = db.branch_before("guest", chat, turns[3]["id"], "晚")
        self.assertEqual(db.session("guest", later).memory, "涵盖问题0、问题2")
        self.assertEqual(db.session("guest", later).history, [])
        self.assertEqual([t["trace"] for t in db.turns("guest", later)], [{"step": i} for i in range(3)])
        with self.assertRaises(LookupError):
            db.branch_before("other", chat, turns[0]["id"], "无权限")
        with self.assertRaises(LookupError):
            db.branch_before("guest", early, turns[0]["id"], "其他对话的消息")
        self.assertEqual(len(db.chats("guest")), 3)
        db.delete("guest", chat)
        self.assertEqual(len(db.turns("guest", later)), 3)

    async def test_memory_custom_prompt_and_transcript_roundtrip(self):
        history = [{"user":"问题"+str(i),"assistant":"回答"+str(i)} for i in range(4)]
        chat = self.db.new_chat("guest", "存档", Session(history))
        self.db.remember("guest", chat, "已总结前两轮", 2)
        file = self.root / "含 空格.json"
        await self.commands("/chats", "/use 1", f'/save "{file}"', f'/load "{file}"')
        saved = read_json(file)
        self.assertEqual(saved["history"], history)
        self.assertEqual(saved["compressed"], 2)
        clone = next(c["id"] for c in self.db.chats("guest") if c["id"] != chat)
        self.assertEqual(self.db.session("guest", clone).history, history[2:])
        self.assertEqual(len(self.db.turns("guest", clone)), 4)
        full = Session.parse(saved)
        self.assertEqual(history_messages(self.ws.current, full)[0]["content"], "问题2")
        data = copy.deepcopy(self.ws.current.data)
        data["runtime"]["history_turns"] = 1
        data["providers"]["local"] = {"url": "https://example.invalid/v1"}
        data["roles"]["memory"].update(provider="local", system="角色 $role", prompt="按日期整理 $stage")
        wf = self.ws.validate(data)
        with patch("star_chat.engine.complete", new=AsyncMock(return_value="新记忆")) as model:
            self.assertEqual(await compact_session(wf, full, {}), 1)
            messages = model.call_args.args[2]
            self.assertEqual(messages[0]["content"], "角色 memory")
            payload = messages[-1]["content"]
            self.assertIn("按日期整理 整理工作记忆", payload)
            self.assertIn("问题2", payload)
            self.assertNotIn("问题1", payload)
            self.assertNotIn("问题3", payload)
            self.assertEqual(full.history, history[3:])
            self.assertEqual(full.memory, "新记忆")

    def test_legacy_and_malformed_import(self):
        self.assertEqual(Session.parse({"version":1,"history":[]}).compressed, 0)
        for fields in ({"compressed":-1}, {"compressed":1}, {"compressed":True}, {"title":[]}):
            with self.assertRaises(ValueError):
                Session.parse({"version":1,"history":[],**fields})

    def test_local_design_chinese_numbers_and_prompt_content(self):
        patch_data = local_patch("N的N次方，十层，每层两人，并发设为十二。最终提示词改为：讨论团队决策 $previous")
        self.assertEqual(patch_data["workflow"], {"preset":"layers","layers":10,"width":2})
        self.assertEqual(patch_data["runtime"], {"concurrency":12})
        self.assertEqual(patch_data["roles"]["synthesizer"]["prompt"], "讨论团队决策 $previous")
