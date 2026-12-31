"""Run after npm ci && npm run build in frontend. Build in an isolated virtual environment."""
import importlib.metadata as md
import json
from pathlib import Path
import subprocess
import sys

from star_chat import __version__
from build_layout import layout_for

ROOT = Path(__file__).resolve().parent
RELEASE = layout_for(ROOT).binary
TEMP = ROOT / ".build" / "pack"


def notices():
    result = [f"Star Chat {__version__} · 第三方组件与许可 / Third-party notices\n"]
    packages = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf8"))
    for name, spec in packages["packages"].items():
        if not name or spec.get("dev"):
            continue
        base = ROOT / "frontend" / name
        files = [f for f in base.iterdir()
                 if f.is_file() and f.name.lower().startswith(("licence","license","copying"))]
        if not files:
            continue
        result.append(f'\n{name.split("node_modules/")[-1]} {spec["version"]}\n')
        for f in files:
            result.append(f.read_text(encoding="utf8", errors="replace"))
    for dist in md.distributions():
        for path in dist.files or ():
            if ".dist-info/" in str(path) and path.name.lower().startswith(("licence","license","copying")):
                result.append(f'\n{dist.name} {dist.version}\n')
                result.append(Path(dist.locate_file(path)).read_text(encoding="utf8",errors="replace"))
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.exists():
        result.append(python_license.read_text(encoding="utf8"))
    (RELEASE / "ThirdPartyNotices.txt").write_text("\n".join(result),encoding="utf8")


if __name__ == "__main__":
    if not (ROOT / "star_chat" / "static" / "index.html").is_file():
        raise SystemExit("Build frontend first.")
    RELEASE.mkdir(parents=True,exist_ok=True)
    TEMP.mkdir(parents=True,exist_ok=True)
    notices()
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile",
                    "--console", "--name", "StarChat", "--icon", str(ROOT / "assets/star.ico"),
                    "--workpath", str(TEMP / "work"), "--specpath", str(TEMP),
                    "--distpath", str(RELEASE),
                    "--add-data", str(ROOT / "star_chat" / "static") + ":star_chat/static",
                    "--collect-submodules", "uvicorn", "--log-level", "WARN",
                    str(ROOT / "snippet.py")], cwd=ROOT, check=True)

