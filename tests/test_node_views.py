import json
import unittest

from star_chat.web import Job


class EventDelivery(unittest.IsolatedAsyncioTestCase):
    async def test_slow_viewer_gets_each_token_once(self):
        job = Job("guest", "chat", "对比")
        node = {"answer": ""}
        job.trace["nodes"] = {"a": node}
        slow = job.events()
        fast = job.events()
        await anext(slow)
        await anext(fast)
        # The slow viewer will get a fresh snapshot after overflowing the
        # queue, then the remaining tokens. The fast one gets only deltas.
        for i in range(270):
            token = str(i) + "，"
            node["answer"] += token
            job.notify({"type": "delta", "node": "a", "text": token})
            self.assertEqual(json.loads((await anext(fast))[6:])["text"], token)
        job.done = True
        job.notify({"type": "done"})
        events = [json.loads(line[6:]) async for line in slow]
        self.assertEqual(events[0]["type"], "start")
        self.assertEqual(events[-1]["type"], "done")
        collected = events[0]["trace"]["nodes"]["a"]["answer"]
        collected += "".join(event["text"] for event in events[1:-1])
        self.assertEqual(collected, node["answer"])
        self.assertEqual([json.loads(s[6:]) async for s in fast], [{"type": "done"}])
        self.assertFalse(job.queues)

    async def test_finished_job_closes_reconnected_stream(self):
        job = Job("guest", "chat", "重连")
        job.done = True
        self.assertEqual([json.loads(s[6:])["type"] async for s in job.events()], ["start", "done"])
        self.assertFalse(job.queues)
