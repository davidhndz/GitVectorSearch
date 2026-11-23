"""Snapshot every chunk the chunker produces (and the text that would be embedded), then diff.

    python scripts/chunking/snap_chunks.py OUT.json [language ...]      # registry from CODESEARCH_REGISTRY
    python scripts/chunking/snap_chunks.py --diff BEFORE.json AFTER.json

Proof of locality for a chunker change: snapshot every registered repo before and after. C# rows
must be identical (code AND embedded text); Python rows show exactly which chunks moved.
"""
import hashlib
import json
import sys
from collections import Counter


def h(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:12]


def snapshot(out, langs):
    from codesearch import config
    from codesearch.chunker import chunk_file
    from codesearch.embed import build_embed_text
    from codesearch.files import collect_files
    from codesearch.registry import load_registry

    rows = []
    for name, repo in sorted(load_registry(config.REGISTRY_PATH).items()):
        for rel in collect_files(repo):
            text = (repo.path / rel).read_bytes().decode("utf-8-sig", errors="replace")
            for c in chunk_file(name, rel.as_posix(), text):
                if langs and c.language not in langs:
                    continue
                rows.append({"repo": c.repo, "path": c.path, "lang": c.language, "symbol": c.symbol,
                             "kind": c.kind, "start": c.start_line, "end": c.end_line,
                             "code": h(c.code), "embed": h(build_embed_text(c))})
    json.dump(rows, open(out, "w"), indent=0)
    print(len(rows), "chunks ->", out)


def diff(a_path, b_path):
    a, b = json.load(open(a_path)), json.load(open(b_path))
    key = lambda r: (r["repo"], r["path"], r["start"], r["symbol"], r["kind"])
    ka, kb = {key(r): r for r in a}, {key(r): r for r in b}
    same = sum(1 for k in ka if k in kb and ka[k] == kb[k])
    only_a = [k for k in ka if k not in kb]
    only_b = [k for k in kb if k not in ka]
    code_changed = [k for k in ka if k in kb and ka[k]["code"] != kb[k]["code"] or (k in kb and ka[k]["end"] != kb[k]["end"])]
    embed_only = [k for k in ka if k in kb and ka[k]["code"] == kb[k]["code"] and ka[k]["end"] == kb[k]["end"]
                  and ka[k]["embed"] != kb[k]["embed"]]
    langs = Counter(r["lang"] for r in a)
    print(f"before {len(a)} chunks {dict(langs)}, after {len(b)}")
    print(f"identical {same} | removed {len(only_a)} | added {len(only_b)} | "
          f"code/extent changed {len(code_changed)} | embedded text only changed {len(embed_only)}")
    for lang in sorted(langs):
        moved = [k for k in only_a + only_b + code_changed + embed_only if (ka.get(k) or kb.get(k))["lang"] == lang]
        print(f"  {lang}: {len(moved)} chunk(s) differ")
    return only_a, only_b, code_changed, embed_only


if __name__ == "__main__":
    if sys.argv[1] == "--diff":
        diff(sys.argv[2], sys.argv[3])
    else:
        snapshot(sys.argv[1], set(sys.argv[2:]))
