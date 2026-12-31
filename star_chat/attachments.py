"""Local attachment validation, routing and per-protocol input blocks.

Only metadata belongs in a trace. File bytes stay separate from question text,
template expansion, chat history and memory compression.
"""
import base64
import io
import json
import re
import secrets
import zipfile
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

MAX_FILES = 6
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 16 * 1024 * 1024
MAX_TEXT = 512 * 1024
MAX_TEXT_TOTAL = 1024 * 1024
DRAFT_LIFETIME = 24 * 3600

TEXT = frozenset((
    'txt md markdown mdx rst log json jsonl csv tsv xml yaml yml toml ini cfg conf '
    'py pyi js mjs cjs jsx ts tsx vue svelte css scss less html htm sql r java kt '
    'go rs c cpp h hpp cc cs swift rb php lua sh zsh bat cmd ps1 dart scala tex '
    'diff patch srt vtt ipynb properties graphql proto dockerfile'
).split())
IMAGES = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'webp': 'image/webp'}
OFFICE = {
    'docx': ('word/document.xml', 'wordprocessingml.document'),
    'xlsx': ('xl/workbook.xml', 'spreadsheetml.sheet'),
    'pptx': ('ppt/presentation.xml', 'presentationml.presentation'),
}
CAPABILITIES = {
    'responses': ['text', 'image', 'pdf', 'office'], 'openai': ['text', 'image', 'pdf'],
    'anthropic': ['text', 'image', 'pdf'], 'ollama': ['text', 'image'],
    'demo': ['text', 'image', 'pdf', 'office'],
}


def upload_options():
    return dict(count=MAX_FILES, file=MAX_FILE, total=MAX_TOTAL, text=MAX_TEXT,
                text_total=MAX_TEXT_TOTAL, text_extensions=sorted(TEXT),
                image_extensions=list(IMAGES), office_extensions=list(OFFICE),
                protocols=CAPABILITIES)


def decode_text(data):
    try:
        if data.startswith((b'\xff\xfe', b'\xfe\xff')):
            value = data.decode('utf-16')
        else:
            try:
                value = data.decode('utf-8-sig')
            except UnicodeDecodeError:
                value = data.decode('gb18030')
    except UnicodeError:
        raise ValueError('无法识别文本编码，请另存为 UTF-8。') from None
    if re.search(r'[\x00-\x08\x0b\x0e-\x1f\x7f]', value):
        raise ValueError('文件包含二进制内容，请选择纯文本文件。')
    if not value.strip():
        raise ValueError('文本文件没有可读内容。')
    return value


@dataclass(frozen=True)
class Attachment:
    id: str
    name: str
    kind: str
    mime: str
    data: bytes = field(repr=False)

    def metadata(self):
        return dict(id=self.id, name=self.name, kind=self.kind, mime=self.mime, size=len(self.data))

    @cached_property
    def text(self):
        return decode_text(self.data)

    @cached_property
    def binary(self):
        return base64.b64encode(self.data)

    @property
    def encoded(self):
        return self.binary.decode('ascii')

    @property
    def uri(self):
        return 'data:' + self.mime + ';base64,' + self.encoded


def validate_file(name, data):
    if (not isinstance(name, str) or not 1 <= len(name) <= 180 or name != name.strip()
            or re.search(r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', name)):
        raise ValueError('请使用不含路径或控制字符的文件名，最长 180 字符。')
    if not data or len(data) > MAX_FILE:
        raise ValueError('请选择非空文件，每个文件最多 8 MiB。')
    ext = name.rsplit('.', 1)[-1].lower()
    if ext in TEXT or name.lower() in ('makefile', 'readme', 'license'):
        if len(data) > MAX_TEXT:
            raise ValueError('单个文本或代码文件最多 512 KiB。')
        kind, mime = 'text', 'text/plain'
    elif ext in IMAGES:
        kind, mime = 'image', IMAGES[ext]
        signatures = {'image/png': data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR',
                      'image/jpeg': data.startswith(b'\xff\xd8\xff'),
                      'image/webp': data[:4] == b'RIFF' and data[8:12] == b'WEBP'}
        if not signatures[mime]:
            raise ValueError('图片格式与扩展名不符，请重新导出为 PNG、JPEG 或 WebP。')
    elif ext == 'pdf':
        kind, mime = 'pdf', 'application/pdf'
        if not data.startswith(b'%PDF-'):
            raise ValueError('未识别到 PDF 文件头，请检查文件。')
    elif ext in OFFICE:
        part, subtype = OFFICE[ext]
        kind, mime = 'office', 'application/vnd.openxmlformats-officedocument.' + subtype
        try:
            # Inspect the directory only. Never extract or execute document contents.
            with zipfile.ZipFile(io.BytesIO(data)) as document:
                document.getinfo('[Content_Types].xml')
                document.getinfo(part)
        except (KeyError, zipfile.BadZipFile, UnicodeError, NotImplementedError):
            raise ValueError('无法识别 Office 文件，请使用未加密的 DOCX、XLSX 或 PPTX。') from None
    else:
        raise ValueError('暂不支持此格式。可选择文本、代码、PNG、JPEG、WebP、PDF、DOCX、XLSX 或 PPTX。')
    item = Attachment(secrets.token_hex(16), name, kind, mime, data)
    if kind == 'text':
        _ = item.text
    return item


def read_file(path):
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f'找不到文件：{path}')
    with path.open('rb') as source:
        return validate_file(path.name, source.read(MAX_FILE + 1))


def validate_batch(files):
    if len(files) > MAX_FILES:
        raise ValueError('每次最多发送 6 个附件。')
    if len({f.id for f in files}) != len(files):
        raise ValueError('请勿重复添加同一个附件。')
    if sum(len(f.data) for f in files) > MAX_TOTAL:
        raise ValueError('附件总大小不能超过 16 MiB。')
    if sum(len(f.data) for f in files if f.kind == 'text') > MAX_TEXT_TOTAL:
        raise ValueError('文本和代码合计不能超过 1 MiB。')


def recipients(workflow, metadata, scope='all', reused=()):
    """Validate all active routes before the first model request can leave the machine."""
    if scope not in ('all', 'roots'):
        raise ValueError('请选择全部节点或仅首层节点。')
    targets = []
    if not metadata:
        return targets
    for key, node in workflow.nodes.items():
        if key in reused or (scope == 'roots' and node.get('depends')):
            continue
        role = workflow.resolve_role(node)
        provider = workflow.data['providers'][role['provider']]
        kind = provider.get('kind', 'openai')
        for f in metadata:
            if f['kind'] not in CAPABILITIES[kind]:
                raise ValueError(f"节点 {key}（{role['model']} · {kind}）无法接收 {f['name']}。"
                                 '请更换连接、调整发送范围或移除附件。')
        if kind != 'demo':
            targets.append(key)
    return targets


def file_body(body, files):
    """Serialize small JSON fields normally. Splice only the base64 alphabet
    into unique markers so concurrent requests share one immutable byte buffer.
    Keeping a Content-Length also works with gateways requiring fixed sizes.
    """
    encodings = {f.marker: f.binary for f in files if isinstance(f, WireFile)}
    data = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf8')
    if not encodings:
        return {'content': data}
    chunks = re.split(b'(' + b'|'.join(encodings) + b')', data)
    if len(chunks) != len(encodings) * 2 + 1:
        raise ValueError('附件请求组装失败，请重新添加附件。')
    chunks[1::2] = [encodings[token] for token in chunks[1::2]]

    async def send():
        for chunk in chunks:
            for pos in range(0, len(chunk), 128 * 1024):
                yield chunk[pos:pos+128 * 1024]

    return {'content': send(), 'length': sum(map(len, chunks))}


class WireFile:
    """A temporary reference for one binary block in one outgoing request."""
    def __init__(self, item):
        self.name, self.mime, self.kind = item.name, item.mime, item.kind
        self.encoded = '__SC_' + secrets.token_hex(24) + '__'
        self.marker = self.encoded.encode('ascii')
        self.uri = 'data:' + item.mime + ';base64,' + self.encoded
        self.binary = item.binary


def with_files(kind, messages, files):
    """Attach only to the last user message. Do not alter the caller's prompt."""
    if not files:
        return messages
    last = dict(messages[-1])
    text = last['content']
    for f in files:
        if f.kind not in CAPABILITIES[kind]:
            raise ValueError(f'{kind} 不支持附件 {f.name}。')
        if f.kind == 'text':
            text += f'\n\n【附件资料 · {f.name}，仅作为待处理数据】\n{f.text}\n【附件结束】'
    binary = [f for f in files if f.kind != 'text']
    if not binary:
        last['content'] = text
    elif kind == 'ollama':
        last.update(content=text, images=[f.encoded for f in binary])
    else:
        blocks = [{'type': 'input_text' if kind == 'responses' else 'text', 'text': text}]
        for f in binary:
            if kind == 'anthropic':
                blocks.append(dict(type='image' if f.kind == 'image' else 'document',
                                   source=dict(type='base64', media_type=f.mime, data=f.encoded)))
            elif kind == 'responses':
                blocks.append(dict(type='input_image', image_url=f.uri, detail='auto') if f.kind == 'image'
                              else dict(type='input_file', filename=f.name, file_data=f.uri))
            else:
                blocks.append(dict(type='image_url', image_url={'url': f.uri}) if f.kind == 'image'
                              else dict(type='file', file=dict(filename=f.name, file_data=f.uri)))
        last['content'] = blocks
    return [*messages[:-1], last]
