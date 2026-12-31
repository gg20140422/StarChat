import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from star_chat.attachments import validate_file
from star_chat.config import Workflow, default_config
from star_chat.engine import Session, run_turn
from star_chat.providers import APIError, complete, make_payload, request_parts
from star_chat.workspace import Workspace


def output(text='好的', **fields):
    return dict(status='completed', output=[
        {'type': 'reasoning', 'content': [{'type': 'output_text', 'text': 'private'}]},
        {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]}],
        usage={'input_tokens': 15, 'output_tokens': 22, 'total_tokens': 37}, **fields)


def stream(*events):
    return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, text=': keepalive\n\n' + ''.join(
        (f'event: {e["type"]}\n' if 'type' in e else '') + 'data: ' + json.dumps(e, ensure_ascii=False) + '\n\n'
        for e in events))


def remote():
    c = default_config()
    c['providers']['demo'] = {'kind': 'responses', 'url': 'https://example.invalid/v1/responses/'}
    return c


class ResponsesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.provider = remote()['providers']['demo']
        self.role = {'model': 'local-model', 'params': {'max_tokens': 800, 'reasoning': {'effort': 'low'}}}
        self.messages = [{'role': 'system', 'content': '系统'}, {'role': 'user', 'content': '前文'},
                         {'role': 'assistant', 'content': '回复'}, {'role': 'user', 'content': '问题'}]
        self.chunks, self.usage = [], {}

    async def fetch(self, reply, files=()):
        def handler(req):
            self.assertEqual(str(req.url), 'https://example.invalid/v1/responses')
            self.assertEqual(req.headers['Authorization'], 'Bearer test-only')
            self.body = json.loads(req.content)
            return reply
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await complete(self.provider, self.role, self.messages, 5, key='test-only', client=client,
                                  emit=self.chunks.append, usage=self.usage, files=files)

    async def test_json_instructions_history_and_output(self):
        self.provider.update(stream=False, url='https://example.invalid/v1')
        result = output()
        result['output'].append({'type': 'message', 'content': [{'type': 'refusal', 'refusal': '请改写问题'}]})
        self.assertEqual(await self.fetch(httpx.Response(200, json=result)), '好的请改写问题')
        self.assertEqual(self.body, dict(input=self.messages[1:], instructions='系统', store=False,
                         model='local-model', stream=False, max_output_tokens=800, reasoning={'effort': 'low'}))
        self.assertEqual(self.usage, result['usage'])
        self.assertIn('max_tokens', self.role['params'])

    async def test_full_endpoint_and_streaming_no_duplicates(self):
        self.assertEqual(request_parts(self.provider, '')[1], 'https://example.invalid/v1')
        items = [{'type': 'response.created'}, {'type': 'response.reasoning_text.delta', 'delta': 'private'},
                 {'type': 'response.output_text.delta', 'delta': '好'},
                 {'type': 'response.output_text.delta', 'delta': '的'},
                 {'type': 'response.output_text.done', 'text': '好的'},
                 {'type': 'response.completed', 'response': output()}]
        self.assertEqual(await self.fetch(stream(*items)), '好的')
        self.assertEqual(self.chunks, ['好', '的'])
        self.assertTrue(self.body['stream'])
        self.assertFalse(self.body['store'])
        self.assertEqual(self.usage['total_tokens'], 37)

    async def test_stream_fallback_refusal_and_event_names(self):
        for reply, expected in [
            (stream({'type': 'response.completed', 'response': output()}), '好的'),
            (stream({'type': 'response.refusal.delta', 'delta': '拒绝'}, {'type': 'response.completed'}), '拒绝'),
            (stream({'type': 'response.output_text.done', 'text': '完整'}, {'type': 'response.completed'}), '完整'),
            (httpx.Response(200, text='event: response.output_text.delta\ndata: {"delta":"代理"}\n\ndata: [DONE]\n'), '代理'),
            (httpx.Response(200, json={'output_text': '兼容'}), '兼容')]:
            self.chunks.clear()
            self.assertEqual(await self.fetch(reply), expected)
            self.assertEqual(self.chunks, [expected])

    async def test_errors_incomplete_and_stream_interruption(self):
        partial = {'type': 'response.output_text.delta', 'delta': '未完成'}
        for event in ('response.failed', 'response.incomplete', 'response.cancelled', 'error'):
            with self.subTest(event=event), self.assertRaises(APIError) as cm:
                await self.fetch(stream(partial, {'type': event, 'response': {'error': {'message': 'private'}}}))
            self.assertNotIn('private', str(cm.exception))
            self.assertFalse(cm.exception.retryable)
        with self.assertRaisesRegex(APIError, '中断') as cm:
            await self.fetch(stream(partial))
        self.assertTrue(cm.exception.retryable)
        with self.assertRaisesRegex(APIError, 'max_output_tokens'):
            await self.fetch(httpx.Response(200, json={'status': 'incomplete', 'output_text': 'partial',
                             'incomplete_details': {'reason': 'max_output_tokens'}}))
        with self.assertRaisesRegex(APIError, '有效文本'):
            await self.fetch(httpx.Response(200, json=output('')))

    async def test_inline_image_pdf_and_code_do_not_modify_prompt(self):
        before = copy.deepcopy(self.messages)
        files = [validate_file('图片.jpg', b'\xff\xd8\xffDATA'), validate_file('说明.pdf', b'%PDF-1.7'),
                 validate_file('test.py', b'print("$question")')]
        await self.fetch(httpx.Response(200, json=output()), files)
        self.assertEqual(self.messages, before)
        blocks = self.body['input'][-1]['content']
        self.assertEqual([b['type'] for b in blocks], ['input_text', 'input_image', 'input_file'])
        self.assertIn('print("$question")', blocks[0]['text'])
        self.assertIn('data:image/jpeg;base64,', blocks[1]['image_url'])
        self.assertEqual(blocks[2], dict(type='input_file', filename='说明.pdf', file_data=files[1].uri))
        self.assertNotIn('file_id', str(self.body))
        self.assertEqual(self.body['input'][:-1], self.messages[1:-1])

    async def test_chunked_file_body_matches_all_native_payloads(self):
        from star_chat.attachments import WireFile, file_body
        f = validate_file('资料.pdf',b'%PDF-abc'+bytes(range(256))*900)
        img = validate_file('另一个.jpg',b'\xff\xd8\xff'+bytes(range(128))*3000)
        txt = validate_file('原文.md','加入一行 📈 "内容" 和 \\ 路径'.encode())
        for kind in ('responses','anthropic','openai','ollama'):
            files=[img,txt] if kind=='ollama' else [img,txt,f]
            wire=[v if v.kind=='text' else WireFile(v) for v in files]
            payload=make_payload(kind,self.role,self.messages,True,wire)[1]
            request=file_body(payload,wire)
            chunks=[part async for part in request['content']]
            self.assertLessEqual(max(map(len,chunks)),128*1024)
            self.assertEqual(sum(map(len,chunks)),request['length'])
            self.assertEqual(json.loads(b''.join(chunks)),make_payload(kind,self.role,self.messages,True,files)[1])

    def test_probe_shape_and_reserved_fields(self):
        path, body = make_payload('responses', {'model': 'test'}, self.messages[-1:], True)
        self.assertEqual(path, '/responses')
        self.assertNotIn('instructions', body)
        for key in ('store', 'input', 'instructions', 'background', 'previous_response_id', 'conversation', 'prompt'):
            cfg = remote()
            cfg['roles']['member']['params'][key] = 'invalid'
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                Workflow(Path('config.json'), cfg)
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp))
            ws.save(remote(), ws.revision, {'demo': {'key': 'mock-only'}})
            self.assertEqual(ws.key('demo', self.provider)[0], 'mock-only')
            self.assertFalse(ws.key('demo', dict(self.provider, kind='openai'))[0])

    def test_node_options_preserve_inheritance_and_are_specific_to_responses(self):
        cfg = remote()
        cfg['roles']['member'].update(params={'reasoning':{'summary':'auto'}, 'max_tokens':100},
                                      response_options={'effort':'low','max_output_tokens':650})
        cfg['workflow']['node_overrides']['answer_2']={'response_options':{'effort':'high'}}
        wf = Workflow(Path('config.json'),cfg)
        a = wf.resolve_role(wf.nodes['answer_1'])
        b = wf.resolve_role(wf.nodes['answer_2'])
        self.assertEqual(make_payload('responses',a,self.messages,True)[1]['reasoning']['effort'],'low')
        body = make_payload('responses',b,self.messages,False)[1]
        self.assertEqual(body['reasoning'],{'summary':'auto','effort':'high'})
        self.assertEqual(body['max_output_tokens'],650)
        other = make_payload('openai',b,self.messages,False)[1]
        self.assertEqual(other['max_tokens'],100)
        self.assertNotIn('effort',other['reasoning'])
        self.assertNotIn('response_options',other)
        for options in ({'effort':'invalid'}, {'max_output_tokens':0}, {'max_output_tokens':True}, {'extra':5}, []):
            cfg['workflow']['node_overrides']['answer_2']['response_options']=options
            with self.assertRaises(ValueError):
                Workflow(Path('config.json'),cfg)

    async def test_routing_history_and_usage_per_node(self):
        file = validate_file('说明.txt', '正文标记'.encode())
        sent = []
        def handler(req):
            sent.append(json.loads(req.content))
            return httpx.Response(200, json=output())
        cfg = remote()
        wf = Workflow(Path('config.json'), cfg)
        session = Session([{'user': '原问题', 'assistant': '原回答'}])
        answer, trace = await run_turn(wf, session, '总结', files=[file], file_scope='roots',
                                       transport=httpx.MockTransport(handler))
        self.assertEqual(answer, '好的')
        self.assertEqual(len(sent), 4)
        for body in sent:
            self.assertEqual(body['input'][1], {'role': 'assistant', 'content': '原回答'})
        self.assertEqual(['正文标记' in str(b) for b in sent], [True, True, True, False])
        self.assertNotIn('正文标记', str(trace))
        self.assertEqual(trace['attachments'], [file.metadata()])
        self.assertNotIn('file_count', trace['nodes']['final'])
        self.assertEqual(trace['nodes']['answer_1']['file_count'], 1)
        self.assertEqual(sum(n['usage']['total_tokens'] for n in trace['nodes'].values()), 148)

    async def test_stream_cancellation_interrupts_model(self):
        started = asyncio.Event()
        async def handler(req):
            started.set()
            await asyncio.Event().wait()
        trace = {}
        task = asyncio.create_task(run_turn(Workflow(Path('config.json'), remote()), Session(), '问题',
                                   trace=trace, transport=httpx.MockTransport(handler)))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(all(n['status'] == 'cancelled' for n in trace['nodes'].values()))
