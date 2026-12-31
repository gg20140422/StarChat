import asyncio
import json
import os
import tempfile
from pathlib import Path
from string import Template
from urllib.parse import urlparse

from .prompts import VARIABLES


def run_async(coro):
    # On Windows, cancelling a parallel request can race Proactor's shutdown
    # of a socket reset by the peer. This application only needs socket I/O.
    if os.name == "nt":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            return runner.run(coro)
    return asyncio.run(coro)


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value) -> None:
    """通过同目录临时文件替换，尽量限制新文件的读取权限。"""
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(dumps(value))
            file.write("\n")
            file.flush()
            os.fsync(fd)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def render(text: str, values: dict) -> str:
    return Template(text).substitute(values)


def check_template(text: str) -> None:
    if not isinstance(text, str):
        raise ValueError("提示词必须是字符串。")
    try:
        render(text, {key: "" for key in VARIABLES})
    except (ValueError, KeyError) as exc:
        raise ValueError(
            f"提示词模板错误：{exc}；字面量 $ 请写成 $$。"
        ) from None


def require_int(value, name: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} 必须是 {low}～{high} 的整数。")


def valid_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
        _ = parsed.port
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and not any(char.isspace() for char in value)
            and not value.rstrip("/").endswith("/chat/completions")
        )
    except (ValueError, TypeError):
        return False
