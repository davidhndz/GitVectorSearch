"""Dry run: chunk every .py file of the given repo folders (no embedding) and print the numbers.

    python scripts/chunking/py_dryrun.py NAME=PATH [NAME=PATH ...]

Uses the same file selection as the indexer (git-tracked, EXCLUDE_DIRS, size cap) but only .py files.
"""
import logging
import sys
from collections import Counter
from pathlib import Path

from codesearch.chunker import chunk_file
from codesearch.files import collect_files
from codesearch.registry import RepoConfig

SEC_PER_CHUNK = 6.0


class Catch(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record.getMessage())


def main(args):
    catch = Catch()
    logging.getLogger("codesearch").addHandler(catch)
    logging.getLogger("codesearch").setLevel(logging.WARNING)
    logging.getLogger("codesearch").propagate = False
    for arg in args:
        name, path = arg.split("=", 1)
        repo = RepoConfig(name, Path(path), include_extensions=[".py"])
        files = collect_files(repo)
        catch.records.clear()
        chunks = []
        for rel in files:
            text = (repo.path / rel).read_bytes().decode("utf-8-sig", errors="replace")
            chunks += chunk_file(name, rel.as_posix(), text)
        kinds = Counter(c.kind for c in chunks)
        lines = sum(len(c.code.splitlines()) for c in chunks)
        print(f"\n=== {name}: {len(files)} files, {len(chunks)} chunks, {lines} chunk-lines")
        print("  by kind:", dict(kinds.most_common()))
        print(f"  est. embed time @ {SEC_PER_CHUNK:.0f}s/chunk: {len(chunks) * SEC_PER_CHUNK / 60:.0f} min")
        from codesearch.embed import build_embed_text
        chars = sum(len(build_embed_text(c)) for c in chunks)
        print(f"  embed text: {chars / 1e6:.2f}M chars (~{chars / 3.3 / 1e3:.0f}k tokens at 3.3 chars/token)")
        print("  5 largest chunks (by code lines; span in brackets):")
        for c in sorted(chunks, key=lambda c: -len(c.code.splitlines()))[:5]:
            print(f"    {len(c.code.splitlines()):4d} lines [{c.end_line - c.start_line + 1}]  {c.kind:13s} {c.path}:{c.start_line}  {c.symbol}")
        big = [c for c in chunks if len(build_embed_text(c)) / 3.3 > 2000]
        print(f"  chunks over ~2000 tokens: {len(big)}", [(c.kind, c.symbol) for c in big[:6]])
        anon = [c for c in chunks if "<anonymous>" in c.symbol or (c.kind != "file" and not c.symbol)]
        print(f"  anonymous/empty symbols: {len(anon)}", [(c.path, c.kind) for c in anon[:5]])
        print(f"  parse/chunk warnings: {len(catch.records)}", catch.records[:5])
        per_file = Counter(c.path for c in chunks)
        print("  most chunks per file:", per_file.most_common(4))
        # test-ness
        from codesearch.search import _is_test_path
        t = sum(1 for c in chunks if _is_test_path(c.path))
        print(f"  chunks in test paths: {t} ({100 * t // max(1, len(chunks))}%)")
        # symbol duplicates (ambiguous labels)
        dup = [(k, v) for k, v in Counter((c.path, c.symbol) for c in chunks if c.symbol).items() if v > 1]
        print(f"  duplicate (path,symbol) pairs: {len(dup)}", dup[:5])


if __name__ == "__main__":
    main(sys.argv[1:])
