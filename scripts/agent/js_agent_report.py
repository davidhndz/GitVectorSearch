"""Per-query report of the single-arm MCP trial on the JS/TS repos: one HTML page and one CSV.

    CODESEARCH_DATA_DIR=data-js CODESEARCH_REGISTRY=evals/registries/js.yaml python scripts/agent/js_agent_report.py LABEL

Reads evals/results/agent/<label>/ (summary.jsonl and the raw per-run event files written by
agent_trial.py) and writes report.html and runs.csv next to them.

Grading is by line range, like the retrieval eval: a citation is `correct` when the chunk it names
(repo + path + symbol, looked up in the index) overlaps the labeled lines by at least half of the smaller
of the two. `right file` = the path matches but not the labeled place. The page lists hit headers only,
never code; the raw event streams (git-ignored) hold the full tool results.
"""
import csv
import html
import json
import re
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

import yaml

from codesearch import config, store
from codesearch.agent_eval import normalize_path, parse_citations

ROOT = Path(config.PROJECT_ROOT) / "evals" / "results" / "agent"
HIT = re.compile(r"^(\d+)\. (\S+?)/(\S.*?):(\d+)-(\d+) (.*)$")
TOOL_PREFIX = "mcp__code-search__"


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def overlaps(lo, hi, c_lo, c_hi) -> bool:
    ov = min(hi, c_hi) - max(lo, c_lo) + 1
    return ov > 0 and ov * 2 >= min(hi - lo + 1, c_hi - c_lo + 1)


def expected_lines(rec: dict) -> list[tuple[str, str, int, int]]:
    return [(e["repo"], normalize_path(e["path"]), *e["lines"]) for e in rec["expected"] if e.get("lines")]


def hit_is_answer(rec: dict, repo: str, path: str, lo: int, hi: int) -> bool:
    return any(repo == r and normalize_path(path) == p and overlaps(a, b, lo, hi) for r, p, a, b in expected_lines(rec))


def grade(rec: dict, chunks: dict) -> dict:
    """verdict: correct | right file | miss | no citation."""
    cites = rec["grade"].get("citations") or []
    if not cites:
        return {"verdict": "no citation", "detail": []}
    detail, best = [], "miss"
    for c in cites:
        repo, path, sym = c.get("repo") or rec["repo"], normalize_path(c.get("path", "")), (c.get("symbol") or "").lower()
        cands = chunks.get((repo, path), [])
        if not cands:
            detail.append((c, "no such file in the index"))
            continue
        raw = (c.get("symbol") or "")
        named = [k for k in cands if raw and k["symbol"] == raw] \
            or [k for k in cands if raw and k["symbol"].endswith("." + raw.rsplit(".", 1)[-1])]
        pool = named or cands                       # no symbol (or one that is no chunk, e.g. a const inside a module chunk): any chunk of that file
        hit = next((k for k in pool for _, p, a, b in expected_lines(rec) if p == path and overlaps(a, b, k["start_line"], k["end_line"])), None)
        if hit:
            detail.append((c, f"overlaps the label via {hit['symbol'] or '(file)'} {hit['start_line']}-{hit['end_line']}"))
            best = "correct"
        elif any(p == path for _, p, _, _ in expected_lines(rec)):
            detail.append((c, "right file, not the labeled lines"))
            best = best if best == "correct" else "right file"
        else:
            detail.append((c, "other file"))
    return {"verdict": best, "detail": detail}


def parse_run(folder: Path, rec: dict) -> list[dict]:
    """Tool calls of one run: input, result text, timing."""
    f = folder / f"{rec['qid']}__{rec['arm']}__r{rec['rep']}.jsonl"
    if not f.exists():
        return []
    calls: dict[str, dict] = {}
    t_sent = 0.0
    for line in f.read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        e, t = d.get("e") or {}, d.get("t", 0)
        if e.get("type") == "harness" and e.get("subtype") == "user_sent":
            t_sent = t
        elif e.get("type") == "assistant":
            for b in e.get("message", {}).get("content", []):
                if isinstance(b, dict) and b.get("type") == "tool_use" and b["id"] not in calls:
                    calls[b["id"]] = {"tool": b["name"].replace(TOOL_PREFIX, ""), "input": b.get("input") or {}, "t": t - t_sent}
        elif e.get("type") == "user":
            for b in e.get("message", {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                    c = b.get("content")
                    text = c if isinstance(c, str) else "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
                    calls[b["tool_use_id"]].update(text=text, took=t - t_sent - calls[b["tool_use_id"]]["t"], error=bool(b.get("is_error")))
    return sorted(calls.values(), key=lambda c: c["t"])


def hits_of(text: str) -> list[dict]:
    return [{"rank": int(m[1]), "repo": m[2], "path": m[3], "lo": int(m[4]), "hi": int(m[5]), "symbol": m[6]}
            for m in map(HIT.match, (text or "").splitlines()) if m]


def pct(a, b) -> str:
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "-"


def badge(v: str) -> str:
    cls = {"correct": "ok", "right file": "mid"}.get(v, "bad")
    return f'<span class="b {cls}">{esc(v)}</span>'


def rejected(c: dict) -> bool:
    """The MCP layer refused the call (e.g. a list argument sent as a string); no search ran."""
    return (c.get("text") or "").startswith("Error executing tool") or bool(c.get("error"))


def search_block(i: int, c: dict, rec: dict) -> str:
    inp, hits = c["input"], hits_of(c.get("text", ""))
    rewrites = []
    for k in ("alternatives", "identifiers"):
        v = inp.get(k)
        if isinstance(v, str):               # the client sent a string where a list is required
            rewrites.append(f"<div><b>{k}</b> (sent as a string, not a list): <code>{esc(v)}</code></div>")
        elif v:
            rewrites.append(f"<div><b>{k}</b>: " + " · ".join(f"<code>{esc(x)}</code>" for x in v) + "</div>")
    if inp.get("hypothetical_code"):
        rewrites.append(f"<div><b>hypothetical_code</b><pre>{esc(inp['hypothetical_code'])}</pre></div>")
    other = ", ".join(f"{k}={esc(inp[k])}" for k in ("repo", "language", "limit", "include_tests") if inp.get(k) not in (None, "", False))
    rank = next((h["rank"] for h in hits if hit_is_answer(rec, h["repo"], h["path"], h["lo"], h["hi"])), None)
    rows = "".join(
        f"<tr class='{'ans' if hit_is_answer(rec, h['repo'], h['path'], h['lo'], h['hi']) else ''}'><td class='num'>{h['rank']}</td>"
        f"<td><code>{esc(h['repo'])}/{esc(h['path'])}:{h['lo']}-{h['hi']}</code></td><td>{esc(h['symbol'])}</td>"
        f"<td>{'&#10003; labeled answer' if hit_is_answer(rec, h['repo'], h['path'], h['lo'], h['hi']) else ''}</td></tr>"
        for h in hits) or f"<tr><td colspan=4><i>{esc((c.get('text') or '')[:200])}</i></td></tr>"
    if rejected(c):
        status = "<span class='b bad'>rejected: argument validation error, nothing was searched</span>"
        rows = f"<tr><td colspan=4><pre>{esc((c.get('text') or '')[:600])}</pre></td></tr>"
    else:
        status = f"answer at rank <b>{rank if rank else 'not returned'}</b>"
    return (f"<div class='call'><div class='ch'>search_code #{i} &middot; {c['t']:.1f}s, took {c.get('took', 0):.1f}s &middot; "
            f"{status}</div>"
            f"<div><b>query</b>: {esc(inp.get('query'))}</div>{''.join(rewrites)}"
            f"{'<div class=small>' + other + '</div>' if other else ''}"
            f"<table class='t'><tr><th>#</th><th>hit</th><th>symbol</th><th></th></tr>{rows}</table></div>")


def other_block(c: dict) -> str:
    inp = c["input"]
    arg = " ".join(f"{k}={esc(v)}" for k, v in inp.items())
    return (f"<div class='call'><div class='ch'>{esc(c['tool'])} &middot; {c['t']:.1f}s, took {c.get('took', 0):.1f}s &middot; "
            f"result {len(c.get('text') or ''):,} chars{' &middot; ERROR' if c.get('error') else ''}</div><div class='small'>{arg}</div></div>")


def question_card(rec: dict, g: dict, calls: list[dict]) -> str:
    t, tk = rec["tel"], rec["tel"]["tokens"]
    exp = "; ".join(f"{e['repo']}/{e['path']}" + (f":{e['lines'][0]}-{e['lines'][1]}" if e.get("lines") else "") +
                    (f" ({e['symbol']})" if e.get("symbol") else "") for e in rec["expected"])
    body = []
    n_search = 0
    for c in calls:
        if c["tool"] == "search_code":
            n_search += 1
            body.append(search_block(n_search, c, rec))
        else:
            body.append(other_block(c))
    cites = "".join(f"<li><code>{esc(c.get('repo'))}/{esc(c.get('path'))}</code> <b>{esc(c.get('symbol'))}</b> &mdash; {esc(why)}</li>"
                    for c, why in g["detail"]) or "<li><i>no parseable citations</i></li>"
    return f"""
<details id="{esc(rec['qid'])}" {'open' if g['verdict'] != 'correct' else ''}>
<summary>{esc(rec['qid'])} &middot; {esc(rec['repo'])} &middot; {esc(rec['type'])}{' &middot; holdout' if rec['holdout'] else ''} &nbsp; {badge(g['verdict'])}
 <span class="mut">{t['tool_calls']} calls &middot; {t['agent_s']:.0f}s &middot; ${(t['cost_usd'] or 0):.3f}</span></summary>
<div class="body">
<p class="q">{esc(rec['question'])}</p>
<p class="small">Labeled answer: {esc(exp)}</p>
{''.join(body)}
<h5>Final answer</h5><pre class="resp">{esc(t['final_text'])}</pre>
<h5>Citations graded</h5><ul class="cites">{cites}</ul>
<p class="small">Tokens read {tk['context_in']:,} (fresh {tk['input']:,}, cache write {tk['cache_creation']:,}, cache read {tk['cache_read']:,}) &middot; output {tk['output']:,} &middot; turns {t['turns']}</p>
</div></details>"""


CSS = """
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--line:#e3e3e3;--card:#fafafa;--ok:#1a7f37;--okbg:#dafbe1;--bad:#b42318;--badbg:#ffebe9;--mid:#9a6700;--midbg:#fff4d1;--code:#f3f3f3;--acc:#0969da}
@media(prefers-color-scheme:dark){:root{--bg:#14161a;--fg:#e8e8e8;--mut:#9aa0a6;--line:#2c2f36;--card:#1b1e23;--ok:#56d364;--okbg:#12261a;--bad:#ff7b72;--badbg:#2d1517;--mid:#d4a72c;--midbg:#2b2411;--code:#22262c;--acc:#58a6ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,Segoe UI,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 80px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 10px}
h5{margin:14px 0 4px;font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--mut)}
.sub{color:var(--mut);margin:0 0 16px}.small{color:var(--mut);font-size:13px;margin:6px 0}.mut{color:var(--mut);font-weight:400;font-size:13px}
table{border-collapse:collapse;width:100%}th,td{padding:5px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{font-size:12px;color:var(--mut);font-weight:600}.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.b{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600}
.b.ok{background:var(--okbg);color:var(--ok)}.b.bad{background:var(--badbg);color:var(--bad)}.b.mid{background:var(--midbg);color:var(--mid)}
details{border:1px solid var(--line);border-radius:8px;margin:8px 0;background:var(--card)}summary{cursor:pointer;padding:10px 12px;font-weight:600}
details>.body{padding:0 12px 12px}.q{font-weight:600;margin:4px 0}
.call{border:1px solid var(--line);border-radius:6px;padding:8px 10px;margin:8px 0;background:var(--bg)}.ch{font-weight:600;margin-bottom:4px}
pre{white-space:pre-wrap;word-wrap:break-word;background:var(--code);padding:8px;border-radius:6px;font:12px/1.45 ui-monospace,Consolas,monospace;margin:4px 0}
pre.resp{font-size:13px}code{background:var(--code);padding:0 4px;border-radius:3px;font-size:12px;word-break:break-all}
.t{font-size:12px}tr.ans td{background:var(--okbg)}.cites{margin:0;padding-left:18px}
.note{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 14px;font-size:14px}a{color:var(--acc)}
"""


def main(label: str) -> None:
    folder = ROOT / label
    recs = [json.loads(x) for x in (folder / "summary.jsonl").read_text(encoding="utf-8").splitlines()]
    recs = [r for r in recs if r["arm"] == "mcp"]
    labels = {e["id"]: e for e in yaml.safe_load(Path("evals/questions/js/agent40.yaml").read_text(encoding="utf-8"))}
    for r in recs:                       # summary.jsonl keeps path+symbol only; the line ranges come from the question file
        r["expected"] = labels[r["qid"]]["expected"]
    chunks: dict = defaultdict(list)
    for k in store.chunk_keys(store.open_table()):
        chunks[(k["repo"], normalize_path(k["path"]))].append(k)

    rows = []
    for r in recs:
        calls = parse_run(folder, r)
        g = grade(r, chunks)
        searches = [c for c in calls if c["tool"] == "search_code"]
        ranks = []
        for c in searches:
            h = hits_of(c.get("text", ""))
            ranks.append(next((x["rank"] for x in h if hit_is_answer(r, x["repo"], x["path"], x["lo"], x["hi"])), None))
        ran = [(c, rk) for c, rk in zip(searches, ranks) if not rejected(c)]     # searches that actually ran
        rows.append({"rec": r, "g": g, "calls": calls, "searches": searches, "ranks": ranks,
                     "ran": ran, "first_ran": ran[0][1] if ran else None})
    rows.sort(key=lambda x: x["rec"]["qid"])
    n = len(rows)
    ok = [x for x in rows if x["g"]["verdict"] == "correct"]
    valid = [x for x in rows if x["rec"]["valid"]]

    def by(key):
        d = defaultdict(list)
        for x in rows:
            d[key(x["rec"])].append(x)
        return d

    def group_table(title, d):
        body = "".join(f"<tr><td>{esc(k)}</td><td class='num'>{len(v)}</td><td class='num'>{pct(sum(x['g']['verdict'] == 'correct' for x in v), len(v))}</td>"
                       f"<td class='num'>{pct(sum(x['g']['verdict'] in ('correct', 'right file') for x in v), len(v))}</td></tr>" for k, v in sorted(d.items()))
        return f"<h5>{esc(title)}</h5><table><tr><th></th><th class='num'>questions</th><th class='num'>correct</th><th class='num'>right file or better</th></tr>{body}</table>"

    first = [x["first_ran"] for x in rows]
    anyr = [min((rk for _, rk in x["ran"] if rk), default=None) for x in rows]
    all_calls = [c for x in rows for c in x["searches"]]
    n_rej = sum(rejected(c) for c in all_calls)
    q_rej = sum(any(rejected(c) for c in x["searches"]) for x in rows)
    calls_per = [x["rec"]["tel"]["tool_calls"] for x in rows]
    searches_per = [len(x["searches"]) for x in rows]
    all_search = [c for x in rows for c in x["searches"]]
    cost = [x["rec"]["tel"]["cost_usd"] or 0 for x in rows]
    secs = [x["rec"]["tel"]["agent_s"] for x in rows]
    ctx = [x["rec"]["tel"]["tokens"]["context_in"] for x in rows]
    outt = [x["rec"]["tel"]["tokens"]["output"] for x in rows]

    def use(k):
        return pct(sum(bool(c["input"].get(k)) for c in all_search), len(all_search))

    summary = f"""
<table class="sum">
<tr><td>Correct (cited chunk overlaps the labeled lines)</td><td class='num'><b>{pct(len(ok), n)}</b></td></tr>
<tr><td>Right file or better</td><td class='num'>{pct(sum(x['g']['verdict'] in ('correct', 'right file') for x in rows), n)}</td></tr>
<tr><td>Valid runs (MCP connected, no timeout, tools only from the MCP set)</td><td class='num'>{pct(len(valid), n)}</td></tr>
<tr><td>Search calls rejected by argument validation (a list argument sent as a string; the agent then retried): calls / questions affected</td><td class='num'>{pct(n_rej, len(all_calls))} / {pct(q_rej, n)}</td></tr>
<tr><td>Labeled answer in the hits of the first search that ran: rank 1 / top 3 / top 7</td><td class='num'>{sum(r == 1 for r in first)} / {sum(bool(r) and r <= 3 for r in first)} / {sum(bool(r) for r in first)} of {n}</td></tr>
<tr><td>Labeled answer in the hits of any search that ran</td><td class='num'>{pct(sum(bool(r) for r in anyr), n)}</td></tr>
<tr><td>Search calls per question (median / mean / max)</td><td class='num'>{st.median(searches_per):.0f} / {st.mean(searches_per):.1f} / {max(searches_per)}</td></tr>
<tr><td>All tool calls per question (median / mean / max)</td><td class='num'>{st.median(calls_per):.0f} / {st.mean(calls_per):.1f} / {max(calls_per)}</td></tr>
<tr><td>Rewrites the agent supplied, share of {len(all_search)} search calls: alternatives / identifiers / hypothetical_code / repo</td><td class='num'>{use('alternatives')} / {use('identifiers')} / {use('hypothetical_code')} / {use('repo')}</td></tr>
<tr><td>Answer time (median / mean)</td><td class='num'>{st.median(secs):.0f}s / {st.mean(secs):.0f}s</td></tr>
<tr><td>Context tokens read per question (median / mean), output tokens (median)</td><td class='num'>{st.median(ctx):,.0f} / {st.mean(ctx):,.0f} &middot; {st.median(outt):,.0f}</td></tr>
<tr><td>Cost per question (median / mean) and total</td><td class='num'>${st.median(cost):.3f} / ${st.mean(cost):.3f} &middot; ${sum(cost):.2f}</td></tr>
</table>"""

    index = "".join(
        f"<tr><td><a href='#{esc(x['rec']['qid'])}'>{esc(x['rec']['qid'])}</a></td><td>{esc(x['rec']['repo'])}</td><td>{esc(x['rec']['type'])}</td>"
        f"<td>{badge(x['g']['verdict'])}</td><td class='num'>{x['first_ran'] or '-'}</td>"
        f"<td class='num'>{len(x['searches'])}</td><td class='num'>{x['rec']['tel']['tool_calls']}</td>"
        f"<td class='num'>{x['rec']['tel']['agent_s']:.0f}s</td><td class='num'>${(x['rec']['tel']['cost_usd'] or 0):.3f}</td>"
        f"<td>{esc(x['rec']['question'][:95])}</td></tr>" for x in rows)

    misses = [x for x in rows if x["g"]["verdict"] != "correct"]
    cards_miss = "".join(question_card(x["rec"], x["g"], x["calls"]) for x in misses)
    cards_ok = "".join(question_card(x["rec"], x["g"], x["calls"]) for x in ok)
    model = rows[0]["rec"]["model"] if rows else ""

    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JS/TS MCP trial {esc(label)}</title><style>{CSS}</style></head><body><main>
<h1>JS/TS MCP trial: {n} questions</h1>
<p class="sub">A headless Claude Code agent ({esc(model)}) with only the four code-search MCP tools answers each question in a fresh session; it writes its own
rewrites (alternatives, identifiers, hypothetical code) for every search_code call. No grep arm. Repos: bulletproof-react, angular-realworld, axios, express
(the JS/TS experiment index). Questions: evals/questions/js/agent40.yaml, 10 per repo stratified by type.</p>
<div class="note">Graded by line range: <b>correct</b> = a cited chunk overlaps the labeled lines (at least half of the smaller). <b>right file</b> = right path, not the labeled place
(for a big file that can still be a fair answer; read the final answer). Hit lists show headers only, never code. Raw tool results are in the git-ignored
<code>*.jsonl</code> next to this file. Misses are expanded; correct runs are collapsed.</div>
<h2>Summary</h2>{summary}
{group_table('By repo', by(lambda r: r['repo']))}{group_table('By question type', by(lambda r: r['type']))}{group_table('By split', by(lambda r: 'holdout' if r['holdout'] else 'not holdout'))}
<h2>All questions</h2>
<table><tr><th>id</th><th>repo</th><th>type</th><th>result</th><th class='num'>rank in 1st search that ran</th><th class='num'>searches</th><th class='num'>calls</th><th class='num'>time</th><th class='num'>cost</th><th>question</th></tr>{index}</table>
<h2>Not correct ({len(misses)})</h2>{cards_miss or '<p>None.</p>'}
<h2>Correct ({len(ok)})</h2>{cards_ok}
</main></body></html>"""
    (folder / "report.html").write_text(page, encoding="utf-8")

    with open(folder / "runs.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "repo", "type", "holdout", "verdict", "rank_first_search", "best_rank_any_search", "searches", "tool_calls",
                    "agent_s", "cost_usd", "context_tokens", "output_tokens", "question", "queries"])
        for x, fr, ar in zip(rows, first, anyr):
            r = x["rec"]
            w.writerow([r["qid"], r["repo"], r["type"], r["holdout"], x["g"]["verdict"], fr or "", ar or "", len(x["searches"]),
                        r["tel"]["tool_calls"], r["tel"]["agent_s"], r["tel"]["cost_usd"], r["tel"]["tokens"]["context_in"],
                        r["tel"]["tokens"]["output"], r["question"], " | ".join(c["input"].get("query", "") for c in x["searches"])])
    print(f"{n} runs -> {folder / 'report.html'}; correct {len(ok)}/{n}")


if __name__ == "__main__":
    main(sys.argv[1])
