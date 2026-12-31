import asyncio
import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx

from star_chat.attachments import (DRAFT_LIFETIME, MAX_FILE, MAX_TEXT, decode_text, validate_batch,
                                   validate_file, with_files)
from star_chat.cli import chat_loop
from star_chat.providers import APIError
from star_chat.web import create_app


def office_file(part):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as doc:
        doc.writestr('[Content_Types].xml', 'xml')
        doc.writestr(part, 'xml')
    return data.getvalue()


class FileFormats(unittest.TestCase):
    def test_encodings_and_limits(self):
        for codec in ('utf8', 'utf-8-sig', 'utf16', 'gb18030'):
            self.assertEqual(decode_text('中文示例文本'.encode(codec)), '中文示例文本')
        for name, data in [('a.md', b''), ('a.py', b'  '), ('x.js', b'a\x00b'), ('x.exe', b'text'),
                           ('a.pdf', b'html'), ('a.png', b'<svg>'), ('x.docx', b'fake zip'),
                           ('x.jpg', b'%PDF-'), ('../x.md', b'abc'), ('c:\\tmp.txt', b'abc'),
                           ('x\r\n.txt', b'1'), ('a.md', b'a'*(MAX_TEXT+1)),
                           ('x.pdf', b'%PDF-' + bytes(MAX_FILE))]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_file(name, data)
        items = [validate_file(f'{i}.txt', b'x'*MAX_TEXT) for i in range(3)]
        validate_batch(items[:2])
        with self.assertRaisesRegex(ValueError, '1 MiB'):
            validate_batch(items)
        large = b'%PDF-' + bytes(MAX_FILE-5)
        with self.assertRaisesRegex(ValueError, '16 MiB'):
            validate_batch([validate_file('x.pdf', large) for _ in range(3)])

    def test_office_and_provider_inputs(self):
        messages = [{'role': 'user', 'content': '原问题'}]
        for ext, part in [('docx', 'word/document.xml'), ('xlsx', 'xl/workbook.xml'),
                          ('pptx', 'ppt/presentation.xml')]:
            f = validate_file('文件.'+ext, office_file(part))
            self.assertTrue(with_files('responses', messages, [f])[0]['content'][1]['file_data'].endswith(f.encoded))
            with self.assertRaisesRegex(ValueError, '不支持'):
                with_files('openai', messages, [f])
        img = validate_file('photo.jpg', b'\xff\xd8\xff123')
        pdf = validate_file('report.pdf', b'%PDF-1.7')
        txt = validate_file('report.md', b'# hello')
        self.assertIn('# hello', with_files('responses', messages, [txt])[0]['content'])
        for protocol, expected in [('openai',['text','image_url','file']), ('anthropic',['text','image','document'])]:
            blocks = with_files(protocol, messages, [img,pdf,txt])[0]['content']
            self.assertEqual([v['type'] for v in blocks], expected)
            self.assertIn('# hello', blocks[0]['text'])
            self.assertIn(pdf.encoded, str(blocks))
        self.assertEqual(with_files('ollama', messages, [img])[0]['images'], [img.encoded])
        self.assertEqual(messages[0]['content'], '原问题')


async def answer(provider, role, messages, timeout, **kwargs):
    kwargs['emit']('已读取')
    kwargs['usage'].update(input_tokens=3, output_tokens=4, total_tokens=7)
    return '已读取'


class FileAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.root = Path(temp.name)
        self.addCleanup(temp.cleanup)
        self.app = create_app(self.root)
        self.db = self.app.state.db
        self.addCleanup(self.db.close)
        self.c = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
            base_url='http://127.0.0.1:8765', headers={'X-Star-Chat':'1'})
        self.addAsyncCleanup(self.c.aclose)
        cfg = (await self.c.get('/api/config')).json()
        self.config = cfg['config']
        self.config['providers']['demo'] = {'kind':'responses', 'url':'https://example.invalid/v1'}
        self.config['providers']['other'] = {'kind':'ollama','url':'https://example.invalid'}
        self.rev = (await self.c.put('/api/config',json=cfg)).json()['revision']

    async def upload(self, name='项目计划.md', data=b'NEVER-COPY-INTO-TRACE'):
        res = await self.c.post('/api/files', params={'name': name}, content=data)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    async def start(self, files, question='问题', **values):
        res = await self.c.post('/api/run',json=dict(question=question, revision=self.rev,
                                files=[f['id'] for f in files], **values))
        self.assertEqual(res.status_code, 200, res.text)
        cid = res.json()['chat']
        events = await self.c.get('/api/chats/'+cid+'/events')
        self.assertNotIn('NEVER-COPY-INTO-TRACE', events.text)
        return cid, self.db.turns('guest',cid)[-1]

    async def test_validation_delete_and_expiration(self):
        c = self.c
        res = await c.post('/api/files', params={'name':'xx.png'},content=b'not PNG')
        self.assertEqual(res.status_code, 400)
        async def chunks():
            for _ in range(9):
                yield bytes(1024*1024)
        self.assertEqual((await c.post('/api/files?name=big.pdf', content=chunks())).status_code, 413)
        self.assertEqual((await c.post('/api/files?name=x.txt', content=b'abc',
                          headers={'X-Star-Owner':'old-account'})).status_code, 409)
        meta = await self.upload('中文 标题.md','你好'.encode('gb18030'))
        path = '/api/files/'+meta['id']
        self.assertEqual((await c.get(path+'?preview=true')).text,'你好')
        download = await c.get(path)
        self.assertEqual(download.content, '你好'.encode('gb18030'))
        self.assertIn('attachment;', download.headers['content-disposition'])
        self.assertIn('%20', download.headers['content-disposition'])
        await c.delete(path)
        self.assertEqual((await c.get(path)).status_code, 404)
        staged = await self.upload()
        with self.db.db:
            self.db.db.execute('UPDATE attachments SET created=created-?', (DRAFT_LIFETIME+10,))
        self.assertEqual((await c.get('/api/files/'+staged['id'])).status_code, 404)
        await self.upload()
        self.assertEqual(self.db.db.execute('SELECT count(*) FROM attachments').fetchone()[0], 1)

    async def test_account_boundary_and_fake_import(self):
        meta = await self.upload()
        c = self.c
        path = '/api/files/'+meta['id']
        await c.post('/api/account', json={'action':'register','name':'测试账号','password':'test-only'})
        self.assertEqual((await c.get(path)).status_code, 404)
        await c.delete(path)
        rev = (await c.get('/api/config')).json()['revision']
        res = await c.post('/api/run',json={'question':'test','files':[meta['id']],'revision':rev})
        self.assertEqual(res.status_code, 404)
        self.assertEqual((await c.get('/api/chats')).json(), [])
        payload = dict(version=1, history=[dict(user='abc', assistant='reply', trace={'attachments':[meta]})])
        cid = (await c.post('/api/import',json=payload)).json()['chat']
        self.assertNotIn(meta['id'], (await c.get('/api/chats/'+cid)).text)
        await c.post('/api/account',json={'action':'logout'})
        self.assertEqual((await c.get(path)).status_code,200)

    async def test_attachments_never_in_export_memory_or_next_question(self):
        f = await self.upload()
        img = await self.upload('图.jpg',b'\xff\xd8\xfftest')
        with patch('star_chat.engine.complete',side_effect=answer) as model:
            cid, turn = await self.start([f,img],question='')
            self.assertEqual(model.await_count,4)
            self.assertEqual(turn['trace']['attachments'],[f,img])
            self.assertIn('阅读附件',turn['question'])
            self.assertNotIn('NEVER-COPY-INTO-TRACE',str(turn))
            self.assertNotIn('项目计划',str(self.db.session('guest',cid).export()))
            self.assertEqual(self.db.chats('guest','项目计划')[0]['id'],cid)
            self.assertEqual(self.db.chats('guest','图.jpg')[0]['id'],cid)
            await self.start([],question='下一个问题',chat=cid)
            self.assertFalse(model.await_args.kwargs['files'])
            self.assertNotIn('NEVER-COPY-INTO-TRACE',str(model.await_args.args))
            self.assertNotIn('图.jpg', str(model.await_args.args))
        with self.db.db:
            self.db.db.execute('UPDATE attachments SET created=0')
        await self.c.delete('/api/files/'+f['id'])
        self.assertEqual(self.db.files('guest',[f['id']])[0].name, f['name'])

    async def test_library_can_only_list_saved_files_in_the_current_account(self):
        f, g = await self.upload(), await self.upload('私有文件.py', b'NEVER-COPY-INTO-TRACE')
        c = self.c
        self.assertFalse((await c.get('/api/files')).json()['items'])
        with patch('star_chat.engine.complete', side_effect=answer):
            cid, _ = await self.start([f], file_scope='roots')
            other, _ = await self.start([f], file_scope='roots')
        page = (await c.get('/api/files',params={'q':'项目'})).json()
        self.assertEqual(len(page['items']),1)
        self.assertEqual(page['items'][0]['uses'],2)
        self.assertEqual(page['items'][0]['scope'],'roots')
        self.assertNotIn('NEVER-COPY-INTO-TRACE',str(page))
        self.assertNotIn('私有文件',str(page))
        self.assertEqual(self.db.library('guest','abc')['items'],[])
        self.assertFalse((await c.get('/api/files?offset=1')).json()['items'])
        ids = {'ids':[f['id'],g['id'],'missing']}
        self.assertEqual((await c.post('/api/files/check',json=ids)).json(),[f,g])
        await c.post('/api/account',json={'action':'register','name':'资料账号','password':'test-only'})
        self.assertEqual((await c.post('/api/files/check',json=ids)).json(),[])
        self.assertFalse((await c.get('/api/files')).json()['items'])
        self.db.delete('guest',cid)
        self.assertEqual(self.db.library('guest')['items'][0]['uses'],1)
        self.db.delete('guest',other)
        self.assertFalse(self.db.library('guest')['items'])

    async def test_incompatible_target_preflight_and_scope(self):
        pdf = await self.upload('文件.pdf', b'%PDF-1.7')
        self.config['workflow']['node_overrides'] = {'final':{'provider':'other'}}
        res = await self.c.put('/api/config',json={'config':self.config,'revision':self.rev})
        self.rev = res.json()['revision']
        with patch('star_chat.engine.complete',side_effect=answer) as model:
            for ids in ([pdf['id']], [pdf['id']]*2, ['missing']):
                res = await self.c.post('/api/run',json={'question':'问题','revision':self.rev,'files':ids})
                self.assertIn(res.status_code,(400,404))
            self.assertFalse(self.db.chats('guest'))
            model.assert_not_awaited()
            cid, turn = await self.start([pdf],file_scope='roots')
            self.assertEqual(turn['status'],'ok')
            self.assertFalse(model.await_args.kwargs['files'])
            self.assertEqual(len(model.await_args_list[0].kwargs['files']),1)
            url = f"/api/chats/{cid}/turns/{turn['id']}/rerun/preview"
            self.assertEqual((await self.c.post(url,json={'node':'final'})).json()['file_targets'],[])
            bad = await self.c.post(url,json={'node':'answer_1','provider':'other','model':'local'})
            self.assertEqual(bad.status_code,400)
            self.assertIn('answer_1',bad.text)

    async def test_branch_replay_adopt_and_deletion(self):
        f, g = await self.upload(), await self.upload('second.csv',b'abc,def')
        with patch('star_chat.engine.complete',side_effect=answer) as model:
            cid, _ = await self.start([f])
            _, turn = await self.start([g],chat=cid,question='再次测试')
            url = f"/api/chats/{cid}/turns/{turn['id']}"
            preview = (await self.c.post(url+'/rerun/preview',json={'node':'answer_2'})).json()
            self.assertEqual(preview['file_targets'],['answer_2','final'])
            res = await self.c.post(url+'/rerun',json={'node':'answer_2','tag':preview['tag']})
            child = res.json()['chat']
            await self.c.get('/api/chats/'+child+'/events')
            self.assertEqual(model.await_args.kwargs['files'][0].id, g['id'])
            new = self.db.turns('guest',child)[-1]
            self.assertNotIn('usage',new['trace']['nodes']['answer_1'])
            self.assertEqual(new['trace']['attachments'],[g])
            adopted = (await self.c.post(url+'/adopt',json={'node':'answer_1'})).json()['chat']
            self.assertEqual(self.db.turns('guest',adopted)[-1]['trace']['attachments'],[g])
            edited, last = await self.start([],chat=cid,branch_from=turn['id'])
            self.assertNotIn('attachments',last['trace'])
        for chat in (cid,child,adopted):
            self.db.delete('guest',chat)
            self.assertEqual(len(self.db.files('guest',[f['id']])),1)
        with self.assertRaises(LookupError):
            self.db.files('guest',[g['id']])
        self.db.delete('guest',edited)
        self.assertFalse(self.db.db.execute('SELECT 1 FROM attachments').fetchone())
        self.assertFalse(self.db.db.execute('PRAGMA foreign_key_check').fetchall())

    async def test_cancellation_and_failure_preserve_file(self):
        f = await self.upload()
        started = asyncio.Event()
        async def slow(*args,**kwargs):
            started.set()
            await asyncio.Event().wait()
        with patch('star_chat.engine.complete',side_effect=slow):
            res = await self.c.post('/api/run',json=dict(question='问题',files=[f['id']],revision=self.rev))
            cid = res.json()['chat']
            await asyncio.wait_for(started.wait(),2)
            await self.c.post('/api/chats/'+cid+'/stop')
            await self.c.get('/api/chats/'+cid+'/events')
        turn = self.db.turns('guest',cid)[0]
        self.assertEqual(turn['status'],'cancelled')
        self.assertEqual(turn['trace']['attachments'],[f])
        with patch('star_chat.engine.complete',side_effect=APIError('模型拒绝')):
            cid, turn = await self.start([f])
        self.assertEqual(turn['status'],'error')
        self.assertEqual(turn['trace']['attachments'],[f])
        self.assertFalse(self.db.session('guest',cid).history)

    async def test_cli_attachment_queue_and_usage(self):
        data = self.root/'中文 文件.txt'
        data.write_text('资料内容',encoding='utf8')
        stdout, stderr = io.StringIO(), io.StringIO()
        commands = [f'/attach "{data}"', '/files', '/scope roots', '分析', '/history', '/usage',
                    '/reuse 1', '/detach 1', '/reuse', '/detach all', '/files', '/exit']
        with patch('builtins.input',side_effect=commands), patch('star_chat.engine.complete',side_effect=answer), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            await chat_loop(self.root)
        self.assertEqual(stderr.getvalue(),'')
        self.assertIn('附件：中文 文件.txt',stdout.getvalue())
        self.assertIn('没有待发送的附件',stdout.getvalue())
        self.assertIn('28 tokens',stdout.getvalue())
        self.assertNotIn('资料内容', stdout.getvalue())
