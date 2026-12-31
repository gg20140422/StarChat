"""Package only distributable files. Run after build_windows.py from the source tree."""
import re
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from zipfile import ZIP_DEFLATED, ZipFile

from star_chat import __version__
from build_layout import layout_for

ROOT = Path(__file__).resolve().parent
LAYOUT = layout_for(ROOT)
RELEASE = LAYOUT.downloads
PREFIX = f"StarChat-{__version__}"
EXAMPLE = "examples/双视角复核.json"
VERSION_PATTERN = r"[0-9]+\.[0-9]+\.[0-9]+"


def check_release_notes(root, release, version):
    """Check the two public Markdown files before replacing any release files."""
    def version_key(value):
        return tuple(map(int, value.split(".")))

    intro = (root / "发布介绍.md").read_text(encoding="utf-8-sig")
    title, *sections = intro.split("\n## ")
    if not title.startswith(f"# Star Chat {version} 发布"):
        raise ValueError(f"发布介绍.md 的标题应使用当前版本 {version}。")
    if len(sections) != 2:
        raise ValueError("发布介绍.md 只保留一节最新功能更新和一节完整功能介绍，旧更新请移入历代更新.md。")
    update, _, details = sections[0].partition("\n")
    features, _, overview = sections[1].partition("\n")
    if not re.fullmatch(rf"最新功能更新 · {re.escape(version)}｜\S.*", update) or not details.strip():
        raise ValueError(f"请填写 {version} 的最新功能更新和主题。")
    if features != "完整功能介绍" or not overview.strip():
        raise ValueError("发布介绍.md 缺少完整功能介绍。")

    history = (root / "历代更新.md").read_text(encoding="utf-8-sig")
    archived = set()
    previous = version_key(version)
    for block in history.split("\n## ")[1:]:
        heading, _, body = block.partition("\n")
        number, _, subject = heading.partition("｜")
        if not re.fullmatch(VERSION_PATTERN, number) or not subject.strip() or not body.strip():
            raise ValueError(f"历代更新.md 的每一节都需要版本号、主题和正文，请检查 {heading!r}。")
        if version_key(number) >= previous:
            raise ValueError(f"历代更新.md 只收录往期版本，按版本号降序且不重复，请检查 {number}。")
        archived.add(number)
        previous = version_key(number)
    if not archived:
        raise ValueError("历代更新.md 缺少往期更新。")
    for path in release.glob("StarChat-*.zip"):
        match = re.fullmatch(rf"StarChat-({VERSION_PATTERN})-(?:Source|Windows-x64)\.zip", path.name)
        if match and version_key(match[1]) < version_key(version) and match[1] not in archived:
            raise ValueError(f"历代更新.md 缺少已发布的版本 {match[1]}。")


def archive(label, files, destination=None):
    name = f"{PREFIX}-{label}"
    destination = destination or RELEASE
    destination.mkdir(parents=True, exist_ok=True)
    output = destination / (name + ".zip")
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
    check_release_notes(ROOT, RELEASE, __version__)
    shared = ["README.md", "发布介绍.md", "历代更新.md", "StarChat-CLI.cmd", EXAMPLE]
    windows = ["StarChat.exe", "ThirdPartyNotices.txt", "使用说明.txt", *shared]
    examples = {path.relative_to(ROOT).as_posix(): path
                for path in ROOT.glob("examples/**/*")
                if path.is_file() and path.suffix.lower() in (".json", ".md", ".txt")}
    windows_files = {rel: ROOT / rel for rel in windows}
    windows_files.update(examples)
    for rel in ("StarChat.exe", "ThirdPartyNotices.txt"):
        windows_files[rel] = LAYOUT.binary / rel
    for path in windows_files.values():
        if not path.is_file():
            raise ValueError(f"Missing distribution file: {path}. Run build_windows.py first.")
    for folder in (LAYOUT.personal, LAYOUT.binary if not LAYOUT.personal else None):
        if folder:
            copy_files(windows_files, folder)
    binary = archive("Windows-x64", windows_files)
    source = {rel: ROOT / rel for rel in [
        *shared, "snippet.py", "requirements.txt", ".gitignore", "build_windows.py",
        "Star Chat.cmd", "build_layout.py", "package_release.py", "使用说明.txt", "assets/star.ico",
        "frontend/package.json", "frontend/package-lock.json", "frontend/test.mjs", "frontend/diff.test.mjs",
        "frontend/files.test.mjs",
        "frontend/tsconfig.json", "frontend/index.html", "frontend/vite.config.js",
        "frontend/public/star.svg", "star_chat/static/index.html", "star_chat/static/star.svg",
    ]}
    for pattern in ("star_chat/*.py", "tests/test_*.py", "frontend/src/*.ts",
                    "frontend/src/*.tsx", "frontend/src/*.css",
                    "star_chat/static/assets/*.js", "star_chat/static/assets/*.css"):
        for path in ROOT.glob(pattern):
            source[path.relative_to(ROOT).as_posix()] = path
    source.update(examples)
    source["ThirdPartyNotices.txt"] = LAYOUT.binary / "ThirdPartyNotices.txt"
    code = archive("Source", source, LAYOUT.source_archives)
    if LAYOUT.repository:
        sync_source(source, LAYOUT.repository)
    for directory in {RELEASE, LAYOUT.source_archives}:
        write_checksums(directory, sorted(directory.glob("StarChat-*.zip")))
    if LAYOUT.personal:
        write_checksums(LAYOUT.personal, [LAYOUT.personal / "StarChat.exe"])
    print(f"Windows package: {binary}")
    print(f"Source package: {code}")
    if LAYOUT.repository:
        print(f"GitHub source: {LAYOUT.repository}")
        print(f"Personal application: {LAYOUT.personal}")


def copy_files(files, destination):
    for rel, source in files.items():
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.resolve() != target.resolve():
            copyfile(source, target)


def sync_source(files, destination):
    """Remove only unchanged generated files from a previous publish."""
    import json

    manifest = ROOT / ".build" / "published-source.json"
    old = json.loads(manifest.read_text(encoding="utf8")) if manifest.exists() else {}
    for rel, digest in old.items():
        target = (destination / rel).resolve()
        if not target.is_relative_to(destination.resolve()):
            raise ValueError("Invalid published-source manifest.")
        if rel not in files and target.is_file():
            if sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Published file changed locally. Keep a copy before removing it: {target}")
            target.unlink()
    copy_files(files, destination)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({rel: sha256(path.read_bytes()).hexdigest()
                                   for rel, path in files.items()}, ensure_ascii=False, indent=2),
                        encoding="utf8")


def write_checksums(directory, files):
    lines = [f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in files]
    (directory / "SHA256SUMS.txt").write_text("".join(lines), encoding="ascii")


if __name__ == "__main__":
    main()
