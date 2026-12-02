"""Build the Docker beta package: a self-contained folder someone can run with Docker and Claude Desktop.

    python scripts/package_beta.py                      # the default repos, into beta-pack/
    python scripts/package_beta.py --repos mes-repo,qms-repo --out my-pack

The folder holds the server source, a Dockerfile and docker-compose.yml, the index (data/), the checkouts
of the indexed files (repos/) and a README. It contains source code: do not share it until the owner of that
code has agreed. beta-pack/ is gitignored for that reason.
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPOS = "mes-repo,qms-repo,thrs-customer-portal,zendesk-co-shipments,softco-integration"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repos", default=DEFAULT_REPOS, help="comma-separated repo names from --registry")
    ap.add_argument("--registry", default="repos.yaml")
    ap.add_argument("--out", default="beta-pack")
    ap.add_argument("--force", action="store_true", help="replace --out if it exists")
    args = ap.parse_args()

    out = (ROOT / args.out).resolve()
    if out.exists():
        if not args.force:
            sys.exit(f"{out} exists. Use --force to replace it.")
        shutil.rmtree(out)
    names = [n.strip() for n in args.repos.split(",") if n.strip()]
    src_reg = yaml.safe_load((ROOT / args.registry).read_text(encoding="utf-8"))["repos"]
    by_name = {e["name"]: e for e in src_reg}
    missing = [n for n in names if n not in by_name]
    if missing:
        sys.exit(f"Not in {args.registry}: {', '.join(missing)}")

    # 1. Index just these repos into a scratch folder. The embedding cache of the live index is reused so
    #    unchanged files are not embedded again; it is NOT copied into the package (it holds every repo's text).
    build = ROOT / "data-beta-build"
    build.mkdir(exist_ok=True)
    live_cache = ROOT / "data" / "embed_cache.sqlite"
    if live_cache.exists() and not (build / "embed_cache.sqlite").exists():
        shutil.copy(live_cache, build / "embed_cache.sqlite")
    shutil.rmtree(build / "lancedb", ignore_errors=True)
    shutil.rmtree(build / "meta", ignore_errors=True)
    build_reg = build / "registry.yaml"
    build_reg.write_text(yaml.safe_dump({"repos": [by_name[n] for n in names]}), encoding="utf-8")
    os.environ["CODESEARCH_DATA_DIR"] = str(build)
    os.environ["CODESEARCH_REGISTRY"] = str(build_reg)
    sys.path.insert(0, str(ROOT / "src"))
    from codesearch import config, indexer, store                    # noqa: E402  (after the env is set)
    from codesearch.files import collect_files                       # noqa: E402
    from codesearch.registry import load_registry                    # noqa: E402

    registry = load_registry(build_reg)
    for n in names:
        print(f"== indexing {n}")
        print(indexer.index_repo(n, registry, progress=lambda s: None, force=True))

    # 2. data/: the index only, with machine-specific paths removed from the metadata.
    out.mkdir(parents=True)
    shutil.copytree(build / "lancedb", out / "data" / "lancedb")
    shutil.copytree(build / "meta", out / "data" / "meta")
    for f in (out / "data" / "meta" / "repos").glob("*.json"):
        m = json.loads(f.read_text(encoding="utf-8"))
        m["path"] = f"/repos/{m['repo']}"
        f.write_text(json.dumps(m, indent=2), encoding="utf-8")

    # 3. repos/: exactly the files that were indexed, byte for byte (read_code checks their hashes).
    container_repos = []
    for n in names:
        r = registry[n]
        files = collect_files(r)
        for rel in files:
            dst = out / "repos" / n / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(r.path / rel, dst)
        print(f"== {n}: {len(files)} files copied")
        e = dict(by_name[n])
        e["path"] = f"/repos/{n}"
        container_repos.append(e)
    (out / "registry.yaml").write_text(
        "# Repos served by this package (paths are inside the container).\n" + yaml.safe_dump({"repos": container_repos}, sort_keys=False),
        encoding="utf-8")

    # 4. server source + Docker files.
    shutil.copytree(ROOT / "src", out / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"))
    shutil.copy(ROOT / "pyproject.toml", out / "pyproject.toml")
    for name, dst in (("Dockerfile", "Dockerfile"), ("docker-compose.yml", "docker-compose.yml"),
                      ("dockerignore", ".dockerignore"), ("README.md", "README.md"),
                      ("cleanup.ps1", "cleanup.ps1"), ("cleanup.cmd", "cleanup.cmd")):
        shutil.copy(ROOT / "docker" / name, out / dst)

    table = store.open_table()
    print(f"\nPackage written to {out}\n{table.count_rows()} chunks, repos: {', '.join(names)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
