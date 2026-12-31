import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from star_chat.blueprints import PRESETS
from star_chat.config import Workflow, default_config
from star_chat.engine import Session, build_node_messages, run_turn
from star_chat.providers import APIError, complete


def build(cfg):
    return Workflow(Path("example-config.json"), cfg)


def remote():
    c = default_config()
    c["runtime"]["retries"] = 0
    c["providers"]["demo"] = {"kind": "openai", "url": "https://test.invalid/v1", "stream": False}
    c["roles"]["member"]["prompt"] = "$node"
    return c


def reply(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


class WorkflowTests(unittest.TestCase):
    def test_presets(self):
        counts = dict(n1=4, direct=1, layers=10, team=10, debate=16, review=6, branches=5,
                      chain=3, custom=4, plan=5, tree=5, refine=5)
        self.assertEqual(set(counts), set(PRESETS))
        for key, count in counts.items():
            with self.subTest(key):
                cfg = default_config()
                cfg["workflow"]["preset"] = key
                wf = build(cfg)
                self.assertEqual(len(wf.nodes), count)
                self.assertTrue(set(wf.data["outputs"]) <= wf.nodes.keys())

    def test_legacy_no_preset(self):
        cfg = default_config()
        del cfg["workflow"]
        cfg.pop("runtime")
        wf = build(cfg)
        self.assertEqual(wf.data["workflow"], {"preset": "custom"})
        self.assertEqual(wf.runtime["concurrency"], 4)

    def test_ten_layers_individual_models(self):
        cfg = default_config()
        cfg["workflow"].update(preset="layers", layers=10, width=5,
                               node_overrides={"layer_10_4": {"model": "custom-4", "prompt": "Read $previous"}})
        wf = build(cfg)
        self.assertEqual(len(wf.nodes), 51)
        self.assertEqual(wf.nodes["layer_10_4"]["model"], "custom-4")
        self.assertEqual(wf.nodes["layer_10_4"]["depends"], [f"layer_9_{i}" for i in range(1, 6)])
        cfg["workflow"]["layers"] = 11
        with self.assertRaises(ValueError):
            build(cfg)

    def test_team_own_and_peers(self):
        cfg = default_config()
        cfg["workflow"].update(preset="team", rounds=1, width=2)
        wf = build(cfg)
        n = wf.nodes["round_1_member_1"]
        results = {f"round_0_member_{i}": {"answer": f"unique-{i}", "status": "ok"} for i in [1, 2]}
        role = wf.resolve_role(n)
        role["prompt"] = "$own $peers $stage $round $$"
        messages = build_node_messages(wf, Session([{"user": "a", "assistant": "b"}], "history"),
                                       n, role, "question", results)
        self.assertEqual(messages[1]["content"], "a")
        self.assertIn("history", messages[-1]["content"])
        self.assertEqual(messages[-1]["content"].count("unique-1"), 1)
        self.assertIn("unique-2", messages[-1]["content"])
        self.assertTrue(messages[-1]["content"].endswith(" 1 $"))

    def test_invalid(self):
        for field, change in [
            ("cycle", lambda c: c["nodes"][0].update(depends=["final"])),
            ("bad dependency", lambda c: c["nodes"][0].update(depends=["ghost"])),
            ("dup node", lambda c: c["nodes"][0].update(id="final")),
            ("outputs", lambda c: c.update(outputs=[])),
            ("own", lambda c: c["nodes"][0].update(own_from="unknown")),
            ("secret", lambda c: c["providers"]["demo"].update(api_key="example")),
            ("template", lambda c: c["roles"]["member"].update(prompt="$banana")),
            ("limit", lambda c: c["runtime"].update(concurrency=0)),
            ("params", lambda c: c["nodes"][1].update(params={"messages": 1})),
            ("skills", lambda c: c.update(skills_dir="../other")),
            ("http", lambda c: c["providers"]["demo"].update(url="http://invalid.test")),
        ]:
            with self.subTest(field):
                cfg = remote()
                cfg["workflow"]["preset"] = "custom"
                change(cfg)
                with self.assertRaises(ValueError):
                    build(cfg)


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_dependency_not_layer_barrier(self):
        cfg = remote()
        cfg["workflow"]["preset"] = "custom"
        cfg["nodes"] = [
            dict(id="fast", role="member"), dict(id="slow", role="member"),
            dict(id="next", role="member", depends=["fast"], prompt="$node $previous")
        ]
        cfg["outputs"] = ["next", "slow"]
        signal = asyncio.Event()

        async def request(req):
            prompt = json.loads(req.content)["messages"][-1]["content"]
            if "slow" in prompt:
                # With a layer barrier, next cannot run and this times out.
                await asyncio.wait_for(signal.wait(), 3)
                return reply("later")
            if "next" in prompt:
                self.assertIn("fast-value", prompt)
                signal.set()
                return reply("first")
            return reply("fast-value")

        result, trace = await run_turn(build(cfg), Session(), "test", transport=httpx.MockTransport(request))
        self.assertIn("first", result)
        self.assertIn("later", result)
        self.assertLessEqual(trace["nodes"]["next"]["started_at"], trace["nodes"]["slow"]["finished_at"])

    async def test_provider_concurrency(self):
        cfg = remote()
        cfg["workflow"].update(width=6)
        cfg["providers"]["demo"]["concurrency"] = 2
        active = peak = 0

        async def request(req):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            await asyncio.sleep(.01)
            active -= 1
            return reply("ok")

        await run_turn(build(cfg), Session(), "ping", transport=httpx.MockTransport(request))
        self.assertEqual(peak, 2)

    async def test_partial_failures_and_abort(self):
        cfg = remote()
        cfg["runtime"]["failure_policy"] = "continue"

        async def request(req):
            prompt = json.loads(req.content)["messages"][-1]["content"]
            if prompt.endswith("answer_2"):
                return httpx.Response(403)
            if "候选结果" in prompt:
                self.assertIn("HTTP 403", prompt)
            return reply("ok")
        tr = httpx.MockTransport(request)
        answer, trace = await run_turn(build(cfg), Session(), "try", transport=tr)
        self.assertEqual(answer, "ok")
        self.assertEqual(trace["nodes"]["answer_2"]["status"], "error")
        cfg["runtime"]["failure_policy"] = "abort"
        t = {}
        with self.assertRaisesRegex(APIError, "403"):
            await run_turn(build(cfg), Session(), "try", trace=t, transport=tr)
        self.assertEqual(t["nodes"]["final"]["status"], "cancelled")

    async def test_retry_and_partial_stream(self):
        cfg = remote()
        cfg["workflow"].update(preset="direct")
        cfg["providers"]["demo"].update(stream=True, retries=1)
        calls = []
        async def handle(req):
            calls.append(1)
            if len(calls) == 1:
                return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"bad"}}]}\n')
            return reply("ok")
        answer, trace = await run_turn(build(cfg), Session(), "q", transport=httpx.MockTransport(handle))
        self.assertEqual(answer, "ok")
        self.assertEqual(trace["nodes"]["answer"]["attempts"], 2)

    async def test_cancellation(self):
        trace = {}
        task = asyncio.create_task(run_turn(build(default_config()), Session(), "q", trace=trace))
        await asyncio.sleep(.03)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(all(n["status"] == "cancelled" for n in trace["nodes"].values()))

    async def test_stream_adapters(self):
        examples = {
            "openai": ("/chat/completions", 'data: {"choices":[{"delta":{"content":"中"}}]}\n\ndata: [DONE]\n'),
            "anthropic": ("/messages", 'event: content_block_delta\ndata: {"delta":{"text":"中"}}\n\ndata: {"type":"message_stop"}\n'),
            "ollama": ("/api/chat", '{"message":{"content":"中"},"done":false}\n{"message":{},"done":true}\n'),
        }
        for kind, (path, payload) in examples.items():
            with self.subTest(kind):
                async def respond(req):
                    self.assertTrue(req.url.path.endswith(path))
                    body = json.loads(req.content)
                    self.assertEqual(body["model"], "test")
                    self.assertTrue(body["stream"])
                    if kind == "anthropic":
                        self.assertEqual(req.headers["x-api-key"], "fake")
                        self.assertEqual(body["system"], "s")
                    else:
                        self.assertEqual(req.headers["Authorization"], "Bearer fake")
                    return httpx.Response(200, text=payload)
                chunks = []
                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    output = await complete({"kind": kind, "url":"https://example.invalid"},
                        {"model":"test"}, [{"role":"system","content":"s"},{"role":"user","content":"q"}],
                        5, key="fake", emit=chunks.append, client=client)
                    self.assertEqual(output, "中")
                    self.assertEqual(chunks, ["中"])

    async def test_nonstream_and_redirect(self):
        for kind, payload in [
            ("openai",{"choices":[{"message":{"content":"ok"}}]}),
            ("ollama",{"message":{"content":"ok"}}),
            ("anthropic",{"content":[{"text":"ok"}]}),
        ]:
            def handle(req):
                return httpx.Response(200,json=payload)
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                p = {"kind":kind, "url":"https://example.invalid", "stream":False}
                self.assertEqual(await complete(p, {"model":"test"}, [{"role":"user","content":"q"}], 5,client=client),"ok")
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(302))) as client:
            with self.assertRaisesRegex(APIError,"302"):
                await complete(p, {"model":"test"}, [{"role":"user","content":"q"}], 5, client=client)

