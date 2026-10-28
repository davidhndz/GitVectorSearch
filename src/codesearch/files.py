import fnmatch
import subprocess
from pathlib import Path, PurePosixPath

from codesearch.config import (
    ALWAYS_INCLUDE_EXTENSIONS,
    EXCLUDE_DIRS,
    EXCLUDE_FILE_GLOBS,
    MAX_FILE_BYTES,
)
from codesearch.languages import code_extensions

from codesearch.registry import RepoConfig


def _git_tracked_files(repo_path: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=repo_path, capture_output=True, check=True,
    ).stdout.decode("utf-8", errors="replace")
    return [p for p in out.split("\0") if p]


def _matches_any(rel: str, patterns: list[str]) -> bool:
    # Test both "a/b.cs" and "/a/b.cs" so "**/Legacy/**" also matches a root-level Legacy folder.
    return any(
        fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch("/" + rel, pat)
        for pat in patterns
    )


def collect_files(repo: RepoConfig) -> list[Path]:
    """Return repo-relative paths (forward slashes) worth indexing."""
    allowed_ext = (
        set(repo.include_extensions)
        if repo.include_extensions is not None
        else code_extensions() | ALWAYS_INCLUDE_EXTENSIONS
    )

    kept: list[Path] = []

    for rel in _git_tracked_files(repo.path):
        p = PurePosixPath(rel)

        if any(part in EXCLUDE_DIRS for part in p.parts[:-1]):
            continue
        if any(fnmatch.fnmatch(p.name, g) for g in EXCLUDE_FILE_GLOBS):
            continue
        if p.suffix not in allowed_ext:
            continue
        if _matches_any(rel, repo.exclude):
            continue

        full = repo.path / rel
        try:
            if full.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:   # tracked in git but deleted on disk
            continue

        kept.append(Path(rel))
    return kept