import argparse
import hashlib
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import __version__
from .cli import chat_loop
from .common import run_async

FROZEN = bool(getattr(sys, "frozen", False))
BASE = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent.parent


def application():
    from .web import create_app
    return create_app(os.environ.get("STAR_CHAT_DATA", BASE / "data"))


def instance(port, root):
    import httpx
    try:
        response = httpx.get(f"http://127.0.0.1:{port}/api/ping", timeout=1, trust_env=False)
        return response.json().get("instance") == hashlib.sha256(str(root).encode()).hexdigest()
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def open_window(port):
    url = f"http://127.0.0.1:{port}/"
    if os.name == "nt":
        for root in ["ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"]:
            for path in ["Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"]:
                browser = Path(os.environ.get(root, "")) / path
                if browser.is_file():
                    subprocess.Popen([str(browser), "--app="+url, "--window-size=1440,940"])
                    return
    webbrowser.open(url)


def open_ready(port, root):
    for _ in range(100):
        time.sleep(.15)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=.25):
                if instance(port, root):
                    open_window(port)
                    return
        except OSError:
            continue


def main():
    # A Windows one-file build ignores PYTHONUTF8. Keep redirected text and
    # pipes readable across locales, including questions with emoji.
    if os.name == "nt" and not os.environ.get("PYTHONIOENCODING"):
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace" if stream is sys.stdin else "backslashreplace")
    parser = argparse.ArgumentParser(description="Star Chat · 多模型聊天工作台")
    parser.add_argument("--version", action="version", version=f"Star Chat {__version__}")
    ui = parser.add_mutually_exclusive_group()
    ui.add_argument("--web", action="store_true", help="启动本机 Web 服务")
    ui.add_argument("--desktop", action="store_true", help="启动服务并打开独立窗口")
    ui.add_argument("--cli", action="store_true", help="启动命令行（源码默认）")
    parser.add_argument("--port", type=int, default=os.getenv("STAR_CHAT_PORT", "8765"))
    parser.add_argument("--data-dir", default=os.getenv("STAR_CHAT_DATA", str(BASE / "data")))
    parser.add_argument("--config", help="CLI 使用独立的原版配置文件")
    parser.add_argument("--account", help="CLI 登录本地账号")
    parser.add_argument("--ask", help="CLI 单次提问")
    parser.add_argument("--file", action="append", default=[], help="CLI 附件路径，可重复指定")
    parser.add_argument("--file-scope", choices=("all", "roots"), default="all", help="全部节点或仅首层读取原件")
    parser.add_argument("--reload", action="store_true", help="开发模式，Python 文件改变时重启 Web 服务")
    args = parser.parse_args()
    if FROZEN and not (args.web or args.ask is not None or args.file or args.cli or args.config or args.account):
        args.desktop = True
    if FROZEN and args.reload:
        parser.error("Python 源码重载请使用源码版。")
    try:
        root = Path(args.data_dir).expanduser().resolve()
        if args.web or args.desktop:
            if args.config or args.account or args.ask is not None or args.file:
                parser.error("Web 模式请在界面中登录、导入配置或提问。")
            if not 1 <= args.port <= 65535:
                parser.error("端口范围 1 到 65535。")
            import uvicorn
            os.environ["STAR_CHAT_DATA"] = str(root)
            if args.desktop:
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1", args.port)) == 0:
                        if instance(args.port, root):
                            open_window(args.port)
                            return 0
                        parser.error("端口已被占用，请使用 --port 选择其他端口。")
                threading.Thread(target=open_ready, args=(args.port, root), daemon=True).start()
            print(f"Star Chat  http://127.0.0.1:{args.port}/   数据目录 {root}", flush=True)
            if args.reload and os.name == "nt":
                from .reloader import run_with_reload
                run_with_reload(BASE / "star_chat", root, args.port)
            elif os.name == "nt":
                server = uvicorn.Server(uvicorn.Config(application(), host="127.0.0.1", port=args.port,
                                                       access_log=False))
                run_async(server.serve())
                if not server.started:
                    return 1
            else:
                uvicorn.run("star_chat.__main__:application" if args.reload else application(),
                            host="127.0.0.1", port=args.port, factory=args.reload,
                            reload=args.reload, access_log=False,
                            reload_dirs=[str(BASE / "star_chat")] if args.reload else None)
        else:
            run_async(chat_loop(root, args.config, args.account, args.ask, args.file, args.file_scope))
    except KeyboardInterrupt:
        print("\n已退出。")
    except (OSError, ValueError, RuntimeError, LookupError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

