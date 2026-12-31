"""Windows development server. Use a process event instead of console Ctrl+C for reload."""
import asyncio
import multiprocessing as mp
import sys
import time

from .common import run_async


def _serve(root, port, stop):
    import uvicorn
    from .web import create_app

    async def run():
        server = uvicorn.Server(uvicorn.Config(
            create_app(root), host="127.0.0.1", port=port,
            access_log=False, timeout_graceful_shutdown=2,
        ))
        parent = mp.parent_process()

        async def monitor():
            while not stop.is_set() and parent.is_alive():
                await asyncio.sleep(.15)
            server.should_exit = True

        watcher = asyncio.create_task(monitor())
        try:
            await server.serve()
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    try:
        run_async(run())
    except KeyboardInterrupt:
        pass


def _snapshot(directory):
    return {path: path.stat().st_mtime_ns for path in directory.rglob("*.py")}


def run_with_reload(directory, root, port):
    """Restart only our own worker after edits settle. Keep serving during syntax errors."""
    ctx = mp.get_context("spawn")
    before = _snapshot(directory)
    while True:
        stop = ctx.Event()
        worker = ctx.Process(target=_serve, args=(root, port, stop), daemon=True)
        worker.start()
        try:
            while worker.is_alive():
                time.sleep(.4)
                try:
                    after = _snapshot(directory)
                    if after == before:
                        continue
                    time.sleep(.25)
                    if after != _snapshot(directory):
                        continue
                    for path in after:
                        compile(path.read_bytes(), str(path), "exec")
                except OSError:
                    continue
                except SyntaxError as exc:
                    before = after
                    print(f"保留当前服务，修正后将重试。{exc}", file=sys.stderr, flush=True)
                    continue
                before = after
                print("检测到 Python 文件变化，正在重新加载…", flush=True)
                break
            else:
                if worker.exitcode:
                    raise RuntimeError("开发服务启动或运行失败，请检查终端输出和端口。")
                return
        finally:
            stop.set()
            worker.join(timeout=7)
            if worker.is_alive():
                worker.terminate()
                worker.join()
            worker.close()
