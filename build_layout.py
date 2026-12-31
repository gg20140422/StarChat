"""Locations shared by the build and distribution tools."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BuildLayout:
    source: Path
    binary: Path
    downloads: Path
    source_archives: Path
    repository: Path | None = None
    personal: Path | None = None


def layout_for(source):
    source = Path(source).resolve()
    workspace = source.parent
    if (source.name == "Code" and (workspace / "own").is_dir()
            and (workspace / "github" / "code").is_dir()
            and (workspace / "github" / "release").is_dir()):
        repository = workspace / "github" / "code"
        return BuildLayout(source, source / ".build" / "windows",
                           workspace / "github" / "release", repository / "versions",
                           repository, workspace / "own")
    release = source / "release"
    return BuildLayout(source, release, release, release)
