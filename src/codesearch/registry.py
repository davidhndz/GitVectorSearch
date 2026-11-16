import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from codesearch.config import REGISTRY_PATH

NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class UnknownRepoError(ValueError):
    pass


@dataclass
class RepoConfig:
    name: str
    path: Path
    exclude: list[str] = field(default_factory=list)
    include_extensions: list[str] | None = None
    description: str = ""     # one line for people and agents: what this repo is (shown by list_repos)


def load_registry(registry_path: Path = REGISTRY_PATH) -> dict[str, RepoConfig]:
    data = yaml.safe_load(Path(registry_path).read_text()) or {}
    repos: dict[str, RepoConfig] = {}

    for entry in data.get("repos", []):
        name = entry.get("name")
        if not name or not NAME_RE.match(name):
            raise ValueError(
                f"Bad repo name {name!r}: use only letters, digits, '-' and '_'."
            )
        if name in repos:
            raise ValueError(f"Duplicate repo name in repos.yaml: {name!r}")

        path = Path(entry.get("path", "")).expanduser()
        if not path.is_dir():
            raise ValueError(f"Repo {name!r}: path does not exist: {path}")

        repos[name] = RepoConfig(
            name=name,
            path=path,
            exclude=entry.get("exclude") or [],
            include_extensions=entry.get("include_extensions"),
            description=str(entry.get("description") or "").strip(),
        )
    return repos


def get_repo(name: str, registry: dict[str, RepoConfig] | None = None) -> RepoConfig:
    registry = registry if registry is not None else load_registry()
    if name not in registry:
        known = ", ".join(sorted(registry)) or "(none)"
        raise UnknownRepoError(f"Unknown repo {name!r}. Known repos: {known}")
    return registry[name]