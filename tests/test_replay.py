import asyncio
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from star_chat.blueprints import PRESETS
from star_chat.cli import chat_loop
from star_chat.config import Workflow, default_config
from star_chat.engine import Session, run_turn
from star_chat.providers import APIError
from star_chat.replay import adopt, prepare
from star_chat.storage import Store
from star_chat.web import create_app
from star_chat.workspace import Conflict, Workspace


def graph(config=None):
    return Workflow(Path('config.json'), config or default_config())


def sample(wf, question='原始问题', old=False):
    nodes = {}
    for i, n in wf.nodes.items():
        role = wf.resolve_role(n)
        result = dict(node=i, role=n['role'], stage=n.get('stage', i), depends=n.get('depends', []),
                      answer='旧结果-' + i, status='ok', attempts=2, started_at=1, finished_at=2,
                      provider=role['provider'], model=role['model'])
        if not old:
            result['own_from'] = n.get('own_from')
        nodes[i] = result
    trace = dict(preset=wf.data['workflow']['preset'], nodes=nodes, outputs=wf.data['outputs'],
                 question=question, answer='原回复', started_at=1, finished_at=2)
    return dict(chat='chat', id=123, question=question, trace=trace)


def insert(db, cid, source):
    db.record('guest', cid, source['question'], '原回复', 'ok', source['trace'])
    return db.turns('guest', cid)[-1]['id']


async def respond(provider, role, messages, timeout, **kwargs):
    text = '本轮新回答 ' + role['model']
    kwargs['emit'](text)
    return text


class ReplayEngine(unittest.IsolatedAsyncioTestCase):
    def test_all_presets_recompute_exactly_the_descendants(self):
        for preset in PRESETS:
            config = default_config()
            config['workflow']['preset'] = preset
            wf = graph(config)
            source = sample(wf, old=True)
            for selected in wf.nodes:
                with self.subTest(preset=preset, node=selected):
                    plan = prepare(wf, source, selected)
                    def affected(i):
                        return i == selected or any(affected(dep) for dep in wf.nodes[i].get('depends', []))
                    self.assertEqual(set(plan.reused), {i for i in wf.nodes if not affected(i)})
                    self.assertEqual(plan.report['requests'], 0)
                    self.assertEqual(plan.report['max_requests'], 0)

    async def test_unordered_diamond_and_independent_output(self):
        cfg = default_config()
        cfg['workflow'] = {'preset':'custom'}
        cfg['nodes'] = [dict(id=i, role='member', depends=deps, prompt='$node $previous') for i, deps in [
            ('final', ['b', 'c']), ('c', ['a', 'd']), ('b', ['a']), ('a', []), ('d', [])]]
        cfg['outputs'] = ['final', 'd']
        wf = graph(cfg)
        source = sample(wf)
        original = copy.deepcopy(source)
        plan = prepare(wf, source, 'a', instruction='按 $10 预算估算 $own')
        self.assertEqual(plan.report['reuse'], ['d'])
        with patch('star_chat.engine.complete', side_effect=respond) as model:
            answer, trace = await run_turn(wf, Session(), plan.question, replay=plan)
        self.assertEqual(model.await_count, 4)
        prompts = [args.args[2][-1]['content'] for args in model.await_args_list]
        self.assertEqual(sum('按 $10 预算估算 $own' in p for p in prompts), 1)
        self.assertIn('旧结果-d', ''.join(prompts))
        self.assertNotIn('旧结果-a', ''.join(prompts))
        self.assertIn('## d\n\n旧结果-d', answer)
        self.assertEqual(trace['nodes']['d']['attempts'], 0)
        self.assertNotIn('started_at', trace['nodes']['d'])
        self.assertEqual(source, original)

    def test_partial_failure_invalidates_successful_descendants_and_cancellations(self):
        wf = graph()
        source = sample(wf)
        nodes = source['trace']['nodes']
        nodes['answer_1'].update(status='error', answer='部分输出')
        nodes['answer_2'].update(status='cancelled')
        plan = prepare(wf, source)
        self.assertEqual(plan.action, {'kind':'retry','node':''})
        self.assertEqual(plan.report['reuse'], ['answer_3'])
        self.assertEqual([r['reason'] for r in plan.report['run']], ['unfinished','unfinished','downstream'])
        nodes['answer_3'].update(answer='  ')
        self.assertFalse(prepare(wf, source).reused)
        with self.assertRaises(ValueError):
            prepare(wf, source, instruction='给谁？')
        with self.assertRaises(ValueError):
            prepare(wf, sample(wf))

    def test_graph_changes_rejected_even_with_same_node_count(self):
        source = sample(graph())
        for field in ('id', 'role', 'depends', 'own_from', 'outputs'):
            with self.subTest(field=field):
                cfg = default_config()
                cfg['workflow']['preset'] = 'custom'
                if field == 'outputs':
                    cfg['outputs'] = ['answer_2']
                elif field == 'id':
                    cfg['nodes'][-1]['id'] = 'changed'
                    cfg['outputs'] = ['changed']
                else:
                    cfg['nodes'][-1][field] = {'role':'member', 'depends':['answer_1'], 'own_from':'answer_1'}[field]
                with self.assertRaises(Conflict):
                    prepare(graph(cfg), source, 'answer_1')

    async def test_one_time_model_and_instruction_do_not_leak(self):
        config = default_config()
        config['providers']['extra'] = {'url':'https://example.invalid/v1','retries':3}
        wf = graph(config)
        source = sample(wf)
        source['trace']['nodes']['answer_1']['provider'] = 'retired'
        plan = prepare(wf, source, 'answer_2', 'extra', 'one-time', '仅处理 $node')
        self.assertEqual((plan.report['requests'],plan.report['max_requests']), (1, 4))
        self.assertEqual(wf.data, config)
        def handler(req):
            payload = json.loads(req.content)
            self.assertEqual(payload['model'], 'one-time')
            self.assertTrue(payload['messages'][-1]['content'].endswith('仅处理 $node'))
            return httpx.Response(200, json={'choices':[{'message':{'content':'新的模型结果'}}]})
        events = []
        with patch('star_chat.providers.demo', side_effect=lambda info,emit: emit('本地总结')):
            _, result = await run_turn(plan.workflow, Session(), plan.question, replay=plan,
                                       transport=httpx.MockTransport(handler), notify=events.append)
        self.assertEqual(result['nodes']['answer_1']['provider'], 'retired')
        self.assertEqual(result['nodes']['answer_2']['answer'], '新的模型结果')
        self.assertEqual({e['node'] for e in events if e['type']=='node'}, {'answer_2', 'final'})
        with self.assertRaises(ValueError):
            await run_turn(plan.workflow, Session(), '篡改问题', replay=plan)

    async def test_stop_and_resume_an_incomplete_run(self):
        wf = graph()
        plan = prepare(wf, sample(wf), 'final')
        trace = {}
        task = asyncio.create_task(run_turn(wf, Session(), plan.question, trace=trace, replay=plan))
        await asyncio.sleep(.04)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(trace['nodes']['final']['status'], 'cancelled')
        self.assertEqual([n['status'] for n in trace['nodes'].values()].count('ok'), 3)
        retry = prepare(wf, dict(sample(wf), trace=trace))
        self.assertEqual(len(retry.reused), 3)
        with patch('star_chat.engine.complete', side_effect=respond) as model:
            _, final = await run_turn(wf, Session(), retry.question, replay=retry)
        self.assertEqual(model.await_count, 1)
        self.assertEqual(final['action']['kind'], 'retry')


class ReplayStorage(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Store(self.root)
        self.addCleanup(self.db.close)
        self.space = Workspace(self.db.profile('guest'))
        self.chat = self.db.new_chat('guest', '原对话', Session([{'user':'旧问题','assistant':'旧回答'}]))
        self.db.record('guest', self.chat, '跳过的轮次', '', 'cancelled', {})
        self.turn = insert(self.db, self.chat, sample(self.space.current, old=True))
        self.db.record('guest', self.chat, '晚些时候', '后文', 'ok', {})

    def test_adopt_retains_only_safe_memory_and_linked_pair(self):
        db = self.db
        db.remember('guest', self.chat, '涵盖第一轮', 1)
        original = db.turns('guest', self.chat)
        child = adopt(db, 'guest', self.chat, self.turn, 'answer_2')
        session = db.session('guest', child)
        self.assertEqual(session, Session([{'user':'原始问题','assistant':'旧结果-answer_2'}], '涵盖第一轮'))
        self.assertEqual(db.turns('guest', self.chat), original)
        pair = db.fork_pair('guest', child)
        self.assertEqual(pair['parent'], original[2])
        self.assertEqual(pair['child']['trace']['outputs'], ['answer_2'])
        self.assertEqual(pair['child']['trace']['action']['kind'], 'adopt')
        self.assertEqual(prepare(self.space.current, pair['child'], 'final').report['reuse'],
                         ['answer_1','answer_2','answer_3'])
        link = next(c for c in db.chats('guest') if c['id']==child)['origin']
        self.assertEqual(link, dict(parent=self.chat, parent_turn=self.turn, position=3, kind='adopt', node='answer_2'))
        db.remember('guest', self.chat, '包含第三轮', 1)
        second = adopt(db, 'guest', self.chat, self.turn, 'answer_3')
        self.assertEqual(db.session('guest', second).memory, '')
        self.assertEqual(len(db.session('guest', second).history), 2)
        db.delete('guest', self.chat)
        self.assertFalse(any('origin' in c for c in db.chats('guest')))
        self.assertEqual(db.session('guest', child), session)
        self.assertIsNone(db.db.execute('PRAGMA foreign_key_check').fetchone())

    def test_child_deletion_and_empty_branch(self):
        child = self.db.branch_before('guest', self.chat, self.turn, '编辑')
        self.assertIsNone(self.db.fork_pair('guest', child)['child'])
        self.db.delete('guest', child)
        self.assertEqual(self.db.db.execute('select count(*) from forks').fetchone()[0], 0)
        self.assertEqual(len(self.db.turns('guest', self.chat)), 4)

    def test_adopt_failed_or_inaccessible_nodes_is_atomic(self):
        source = sample(self.space.current)
        source['trace']['nodes']['answer_1'].update(status='error', answer='未完成')
        tid = insert(self.db, self.chat, source)
        for node in ('missing','answer_1'):
            with self.assertRaises(ValueError):
                adopt(self.db, 'guest', self.chat, tid, node)
        with self.assertRaises(LookupError):
            adopt(self.db, 'other', self.chat, tid, 'answer_2')
        self.assertEqual(len(self.db.chats('guest')), 1)
        second = self.db.new_chat('guest','另一个')
        with self.assertRaises(LookupError):
            adopt(self.db, 'guest', second, tid, 'answer_2')
        child = adopt(self.db, 'guest', self.chat, tid, 'answer_2')
        with self.assertRaises(LookupError):
            self.db.fork_pair('other', child)

    async def commands(self, *lines):
        out, err = io.StringIO(), io.StringIO()
        with patch('builtins.input', side_effect=['/use 1', *lines, '/exit']), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            await chat_loop(self.root)
        self.assertEqual(err.getvalue(), '')
        return out.getvalue()

    async def test_cli_cancel_adopt_rerun_and_return(self):
        with patch('star_chat.engine.complete', side_effect=respond) as model:
            output = await self.commands('/rerun 3:answer_1', 'n', '/adopt 3:answer_2', '/diff', '/diff answer_2', '/branches',
                                         '/branches 1', '/rerun 3:final --model 仅列出 $5 预算', '1', '临时模型',
                                         'y', '/compare final answer_2')
        self.assertEqual(model.await_count, 1)
        self.assertIn('仅列出 $5 预算', model.await_args.args[2][-1]['content'])
        self.assertIn('已取消', output)
        self.assertIn('已切换：原对话', output)
        self.assertIn('两份正文相同', output)
        self.assertIn('-原回复', output)
        self.assertIn('+旧结果-answer_2', output)
        self.assertIn('已复用', output)
        self.assertIn('本轮新回答 临时模型', output)
        self.assertEqual(len(self.db.chats('guest')), 3)
        self.assertNotIn('临时模型', self.space.path.read_text(encoding='utf8'))

    async def test_cli_retry_latest(self):
        source = sample(self.space.current)
        source['trace']['nodes']['final'].update(status='error')
        insert(self.db, self.chat, source)
        with patch('star_chat.engine.complete', side_effect=respond) as model:
            text = await self.commands('/retry', 'y')
        self.assertIn('重跑 final', text)
        self.assertEqual(model.await_count, 1)
        self.assertEqual(self.db.chats('guest')[0]['origin']['kind'], 'retry')


class ReplayAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app = create_app(Path(temp.name))
        self.db = db = app.state.db
        self.addCleanup(db.close)
        self.c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
            base_url='http://127.0.0.1:8765', headers={'X-Star-Chat':'1'})
        self.addAsyncCleanup(self.c.aclose)
        self.cid = db.new_chat('guest','原对话', Session([{'user':'之前','assistant':'历史'}]))
        self.tid = insert(db, self.cid, sample(graph()))
        db.record('guest',self.cid,'后续问题','后续答案','ok',{})
        self.url = f'/api/chats/{self.cid}/turns/{self.tid}'

    async def test_readonly_preview_and_stream_with_exact_history(self):
        c = self.c
        original = self.db.turns('guest', self.cid)
        spec = dict(node='answer_2', provider='demo', model='临时选型')
        with patch('star_chat.engine.complete', side_effect=respond) as model:
            preview = (await c.post(self.url+'/rerun/preview', json=spec)).json()
            self.assertEqual(preview['reuse'], ['answer_1','answer_3'])
            self.assertEqual(len(self.db.chats('guest')), 1)
            model.assert_not_awaited()
            body = dict(spec, tag=preview['tag'], instruction='本次 $question',
                        question='替换问题', reused={'answer_1':'伪造结果'})
            cid = (await c.post(self.url+'/rerun', json=body)).json()['chat']
            events = (await c.get(f'/api/chats/{cid}/events')).text
            self.assertEqual(model.await_count, 2)
        self.assertIn('"type":"done"', events)
        prompts = [args.args[2] for args in model.await_args_list]
        self.assertEqual(prompts[0][1], {'role':'user','content':'之前'})
        self.assertEqual(prompts[0][2], {'role':'assistant','content':'历史'})
        self.assertIn('本次 $question', prompts[0][-1]['content'])
        self.assertNotIn('本次 $question', prompts[1][-1]['content'])
        self.assertIn('旧结果-answer_1', prompts[1][-1]['content'])
        self.assertIn('本轮新回答 临时选型', prompts[1][-1]['content'])
        self.assertNotRegex(str(prompts), '后续问题|后续答案|原回复|替换问题|伪造结果')
        pair = (await c.get(f'/api/chats/{cid}/fork')).json()
        self.assertEqual(pair['parent'], original[1])
        self.assertEqual(pair['child']['question'], '原始问题')
        self.assertEqual(self.db.turns('guest', self.cid), original)

    async def test_old_preview_cannot_spend_after_config_or_skill_changes(self):
        c = self.c
        ws = Workspace(self.db.profile('guest'))
        data = default_config()
        path = ws.root/'skills'/'tone.md'
        path.write_text('口语化', encoding='utf8')
        data['roles']['synthesizer']['skills'] = ['tone']
        ws.save(data, ws.revision)
        spec = {'node':'final'}
        with patch('star_chat.engine.complete') as model:
            for kind in ('skill','config','selection','broken'):
                prior = (await c.post(self.url+'/rerun/preview', json=spec)).json()
                body = dict(spec, tag=prior['tag'])
                if kind == 'skill':
                    path.write_text('精简', encoding='utf8')
                elif kind == 'config':
                    data['roles']['synthesizer']['prompt'] = '按优先级列出 $previous'
                    ws.save(data, ws.revision)
                elif kind == 'selection':
                    body['node'] = 'answer_2'
                else:
                    ws.path.write_text('{', encoding='utf8')
                reply = await c.post(self.url+'/rerun', json=body)
                self.assertEqual(reply.status_code, 409)
                self.assertEqual(len(self.db.chats('guest')), 1)
            model.assert_not_awaited()

    async def test_missing_trace_and_unknown_models_do_not_create_branches(self):
        first = self.db.turns('guest', self.cid)[0]['id']
        empty = f'/api/chats/{self.cid}/turns/{first}'
        for path, body in [(empty+'/rerun/preview',{'node':'final'}),
                           (empty+'/adopt',{'node':'answer_1'}),
                           (self.url+'/rerun/preview',{'node':'final','provider':'none','model':'bad'}),
                           (self.url+'/rerun/preview',{'node':'bad'}),
                           (self.url+'/rerun/preview',{})]:
            self.assertEqual((await self.c.post(path, json=body)).status_code, 400)
        self.assertEqual(len(self.db.chats('guest')), 1)

    async def test_adopt_is_account_scoped_and_works_without_workflow(self):
        c = self.c
        cfg = (await c.get('/api/config')).json()
        cfg['config']['workflow']['preset'] = 'direct'
        await c.put('/api/config', json=cfg)
        with patch('star_chat.engine.complete') as model:
            res = await c.post(self.url+'/rerun/preview', json={'node':'final'})
            self.assertEqual(res.status_code, 409)
            child = (await c.post(self.url+'/adopt',json={'node':'answer_3'})).json()['chat']
            model.assert_not_awaited()
        self.assertEqual(self.db.session('guest',child).history[-1]['assistant'], '旧结果-answer_3')
        result = await c.post('/api/account',json=dict(action='register',name='分支测试',password='test-placeholder'))
        self.assertEqual(result.status_code, 200)
        self.assertEqual((await c.get(f'/api/chats/{child}/fork')).status_code, 404)
        for action in ('adopt', 'rerun/preview', 'rerun'):
            self.assertEqual((await c.post(self.url+'/'+action,json={'node':'answer_1','tag':'x'})).status_code,404)
        self.assertEqual((await c.get('/api/chats')).json(), [])

    async def test_resume_after_provider_failure_preserves_successful_results(self):
        c = self.c
        spec = {'node':'final'}
        preview = (await c.post(self.url+'/rerun/preview', json=spec)).json()
        with patch('star_chat.engine.complete', side_effect=APIError('模拟失败')):
            cid = (await c.post(self.url+'/rerun', json=dict(spec,tag=preview['tag']))).json()['chat']
            await c.get(f'/api/chats/{cid}/events')
        failed = self.db.turns('guest',cid)[-1]
        self.assertEqual(failed['status'],'error')
        url = f"/api/chats/{cid}/turns/{failed['id']}/rerun"
        report = (await c.post(url+'/preview', json={})).json()
        self.assertEqual([r['node'] for r in report['run']], ['final'])
        with patch('star_chat.engine.complete', side_effect=respond) as model:
            new = (await c.post(url, json={'tag':report['tag']})).json()['chat']
            await c.get(f'/api/chats/{new}/events')
            self.assertEqual(model.await_count, 1)
        self.assertEqual(self.db.turns('guest',new)[-1]['status'],'ok')
        self.assertEqual(self.db.turns('guest',cid)[-1],failed)
