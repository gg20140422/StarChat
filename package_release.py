"""Package only distributable files. Run after build_windows.py from the source tree."""
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from zipfile import ZIP_DEFLATED, ZipFile

from star_chat import __version__

ROOT = Path(__file__).resolve().parent
RELEASE = ROOT / "release"
PREFIX = f"StarChat-{__version__}"
EXAMPLE = "examples/双视角复核.json"


def archive(label, files):
    name = f"{PREFIX}-{label}"
    output = RELEASE / (name + ".zip")
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=7) as target:
        for rel, source in sorted(files.items()):
            if source.is_symlink() or not source.is_file():
                raise ValueError(f"Missing distribution file: {source}")
            target.write(source, name + "/" + rel)
    with ZipFile(output) as result:
        if result.testzip() is not None or len(result.namelist()) != len(files):
            raise ValueError(f"Archive check failed: {output}")
    return output


def main():
    shared = ["README.md", "StarChat-CLI.cmd", EXAMPLE]
    windows = ["StarChat.exe", "ThirdPartyNotices.txt", "使用说明.txt", *shared]
    for rel in [*shared, "使用说明.txt"]:
        dest = RELEASE / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT / rel, dest)
    binary = archive("Windows-x64", {rel: RELEASE / rel for rel in windows})
    source = {rel: ROOT / rel for rel in [
        *shared, "snippet.py", "requirements.txt", ".gitignore", "build_windows.py",
        "Star Chat.cmd", "package_release.py", "使用说明.txt", "assets/star.ico",
        "frontend/package.json", "frontend/package-lock.json", "frontend/test.mjs",
        "frontend/tsconfig.json", "frontend/index.html", "frontend/vite.config.js",
        "frontend/public/star.svg", "star_chat/static/index.html", "star_chat/static/star.svg",
    ]}
    for pattern in ("star_chat/*.py", "tests/test_*.py", "frontend/src/*.ts",
                    "frontend/src/*.tsx", "frontend/src/*.css",
                    "star_chat/static/assets/*.js", "star_chat/static/assets/*.css"):
        for path in ROOT.glob(pattern):
            source[path.relative_to(ROOT).as_posix()] = path
    source["ThirdPartyNotices.txt"] = RELEASE / "ThirdPartyNotices.txt"
    code = archive("Source", source)
    lines = [f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
             for path in (RELEASE / "StarChat.exe", binary, code)]
    (RELEASE / "SHA256SUMS.txt").write_text("".join(lines), encoding="ascii")
    print("".join(lines))


if __name__ == "__main__":
    main()
