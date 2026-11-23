"""Per-query report of an agent trial: one self-contained HTML page and one CSV.

    python scripts/agent/agent_report_html.py LABEL

Reads evals/results/agent/<label>/ (summary.jsonl and the raw per-run event files written by
agent_trial.py) and writes report.html and runs.csv next to them. Local files only: the responses
describe internal code, so nothing is uploaded.
"""
import csv
import html
import json
import statistics as st
import sys
from pathlib import Path

import agent_report as ar
from codesearch.agent_eval import tool_timeline

ARMS = ("grep", "mcp")
ARM_NAME = {"grep": "Grep + read (built-in tools)", "mcp": "Code-search (MCP tools)"}


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def n(x, d=0) -> str:
    return f"{x:,.{d}f}"


def load_events(folder: Path, rec: dict):
    f = folder / f"{rec['qid']}__{rec['arm']}__r{rec['rep']}.jsonl"
    if not f.exists():
        return []
    return [(d["t"], d["e"]) for d in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if "e" in d]


def row_for_csv(r: dict) -> dict:
    t, tk = r["tel"], r["tel"]["tokens"]
    return {
        "question_id": r["qid"], "question": r["question"], "arm": r["arm"], "valid": r["valid"],
        "correct": r["grade"]["correct"], "named_in_text": r["grade"]["mentioned"],
        "agent_s": t["agent_s"], "startup_s": t["startup_s"] if "startup_s" in t else "", "wall_s": t["wall_s"],
        "turns": t["turns"], "tool_calls": t["tool_calls"],
        "context_tokens_read": tk["context_in"], "fresh_input": tk["input"], "cache_creation": tk["cache_creation"],
        "cache_read": tk["cache_read"], "output_tokens": tk["output"], "total_tokens": tk["total"],
        "cost_usd": t["cost_usd"], "tool_result_tokens_est": t["tool_result_tokens_est"],
        "first_seen_s": (t["first_seen"] or {}).get("t", ""),
        "citations": json.dumps(r["grade"]["citations"]), "final_response": t["final_text"],
    }


def badge(ok: bool, label_ok="correct", label_bad="missed") -> str:
    return f'<span class="b {"ok" if ok else "bad"}">{label_ok if ok else label_bad}</span>'


def metric(label, value, sub="") -> str:
    return f'<div class="m"><div class="mv">{value}</div><div class="ml">{esc(label)}{(" · " + esc(sub)) if sub else ""}</div></div>'


def arm_card(r: dict, timeline: list[dict], expected_text: str) -> str:
    t, tk = r["tel"], r["tel"]["tokens"]
    cites = r["grade"]["citations"] or []
    cite_rows = "".join(
        f"<li><code>{esc(c.get('repo'))}/{esc(c.get('path'))}</code> <b>{esc(c.get('symbol'))}</b></li>" for c in cites
    ) or "<li><i>no parseable citations</i></li>"
    calls = "".join(
        f"<tr><td>{c['n']}</td><td>{esc(c['tool'])}</td><td class='in'>{esc(c['input'])}</td>"
        f"<td class='num'>{c['t_call']:.1f}s</td><td class='num'>{c.get('latency_s', 0):.1f}s</td>"
        f"<td class='num'>{n(c.get('result_tokens_est', 0))}</td></tr>"
        for c in timeline
    ) or "<tr><td colspan=6><i>no tool calls</i></td></tr>"
    turns = "".join(
        f"<tr><td>{i}</td><td class='num'>{n(p['context_in'])}</td><td class='num'>{n(p['output'])}</td>"
        f"<td>{esc(', '.join(x.replace('mcp__code-search__', '') for x in p['tools']) or 'answer')}</td></tr>"
        for i, p in enumerate(t["per_turn"], 1)
    )
    fs = t["first_seen"]
    first = f"{fs['t']:.1f}s, call {fs['tool_calls']}" if fs else "never in a tool result"
    return f"""
<div class="card {r['arm']}">
  <h4>{esc(ARM_NAME[r['arm']])} {badge(r['grade']['correct'])}{'' if r['valid'] else ' <span class="b bad">invalid</span>'}</h4>
  <div class="grid">
    {metric('answer time', f"{t['agent_s']:.1f}s", f"startup {t.get('startup_s', 0):.1f}s excluded")}
    {metric('cost (est.)', f"${(t['cost_usd'] or 0):.3f}")}
    {metric('context tokens read', n(tk['context_in']), 'summed over turns')}
    {metric('output tokens', n(tk['output']))}
    {metric('turns / tool calls', f"{t['turns']} / {t['tool_calls']}")}
    {metric('code first seen', first)}
  </div>
  <p class="small">Token detail: fresh input {n(tk['input'])} · cache written {n(tk['cache_creation'])} · cache read {n(tk['cache_read'])} · total {n(tk['total'])} · tool results ≈ {n(t['tool_result_tokens_est'])} tokens</p>
  <h5>Response</h5>
  <pre class="resp">{esc(t['final_text'])}</pre>
  <h5>Citations</h5><ul class="cites">{cite_rows}</ul>
  <p class="small">Expected: {esc(expected_text)}</p>
  <h5>Tool calls</h5>
  <table class="t"><tr><th>#</th><th>tool</th><th>arguments</th><th>at</th><th>took</th><th>result tokens</th></tr>{calls}</table>
  <h5>Per turn</h5>
  <table class="t"><tr><th>turn</th><th>context read</th><th>output</th><th>tools</th></tr>{turns}</table>
</div>"""


CSS = """
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--line:#e3e3e3;--card:#fafafa;--ok:#1a7f37;--okbg:#dafbe1;--bad:#b42318;--badbg:#ffebe9;--grep:#9a6700;--mcp:#0969da;--code:#f3f3f3}
@media(prefers-color-scheme:dark){:root{--bg:#14161a;--fg:#e8e8e8;--mut:#9aa0a6;--line:#2c2f36;--card:#1b1e23;--ok:#56d364;--okbg:#12261a;--bad:#ff7b72;--badbg:#2d1517;--grep:#d4a72c;--mcp:#58a6ff;--code:#22262c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,Segoe UI,sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 16px 80px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 10px}
h3{font-size:15px;margin:18px 0 6px}h4{margin:0 0 8px;font-size:15px}h5{margin:14px 0 4px;font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--mut)}
.sub{color:var(--mut);margin:0 0 16px}.small{color:var(--mut);font-size:13px;margin:6px 0}
table{border-collapse:collapse;width:100%}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{font-size:12px;color:var(--mut);font-weight:600}.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.sum td:first-child{font-weight:600}.b{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600}
.b.ok{background:var(--okbg);color:var(--ok)}.b.bad{background:var(--badbg);color:var(--bad)}
details{border:1px solid var(--line);border-radius:8px;margin:8px 0;background:var(--card)}summary{cursor:pointer;padding:10px 12px;font-weight:600}
details>.body{padding:0 12px 12px}.cols{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:900px){.cols{grid-template-columns:1fr}}
.card{border:1px solid var(--line);border-top:3px solid var(--line);border-radius:6px;padding:12px;background:var(--bg);min-width:0}
.card.grep{border-top-color:var(--grep)}.card.mcp{border-top-color:var(--mcp)}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.m{padding:6px 8px;border:1px solid var(--line);border-radius:6px}
.mv{font-size:17px;font-weight:600;font-variant-numeric:tabular-nums}.ml{font-size:11px;color:var(--mut)}
pre.resp{white-space:pre-wrap;word-wrap:break-word;background:var(--code);padding:10px;border-radius:6px;font:13px/1.45 ui-monospace,Consolas,monospace;margin:0}
code{background:var(--code);padding:0 4px;border-radius:3px;font-size:12px;word-break:break-all}
.cites{margin:0;padding-left:18px}.t{font-size:12px}.in{word-break:break-all;font-family:ui-monospace,Consolas,monospace;font-size:11px}
.q{font-weight:600}.ov td{font-size:13px}.win{font-weight:700}.note{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 14px;font-size:14px}
a{color:var(--mcp)}
"""


def key_of(r: dict) -> str:
    """Row key: the question id, plus the chat order when the label was made with `agent_trial.py chat`."""
    return r["qid"] if "chat" not in r else f"{r['qid']} (chat {r['chat']['order']})"


def chat_section(rows: list[dict]) -> str:
    chats = [r for r in rows if "chat" in r]
    if not chats:
        return ""
    out = ["<h2>Conversation view</h2><p class='small'>One continuous chat per arm: every question is asked in the same "
           "session as the ones before it, so context accumulates. <b>at start</b> = tokens already in context when the "
           "question begins; cost is per question (the session total is the sum).</p>"]
    for order in sorted({r["chat"]["order"] for r in chats}):
        by_i: dict[int, dict] = {}
        for r in chats:
            if r["chat"]["order"] == order:
                by_i.setdefault(r["chat"]["index"], {})[r["arm"]] = r
        body = ""
        for i in sorted(by_i):
            d = by_i[i]
            q = next(iter(d.values()))
            anchor = key_of(q).replace(" ", "_").replace("(", "").replace(")", "")
            cells = ""
            for a in ARMS:
                r = d.get(a)
                if not r:
                    cells += "<td colspan=6>-</td>"
                    continue
                t = r["tel"]
                start = t["per_turn"][0]["context_in"] if t["per_turn"] else 0
                cells += (f"<td>{badge(r['grade']['correct'], '✓', '✗')}</td><td class='num'>{n(t['tokens']['context_in'])}</td>"
                          f"<td class='num'>{n(start)}</td><td class='num'>{t['tool_calls']}</td>"
                          f"<td class='num'>{t['agent_s']:.1f}s</td><td class='num'>${(t['cost_usd'] or 0):.3f}</td>")
            body += f"<tr><td>{i}</td><td><a href='#{anchor}'>{esc(q['qid'])}</a> {esc(q['question'][:60])}</td>{cells}</tr>"
        tot = ""
        for a in ARMS:
            rs = [by_i[i][a] for i in sorted(by_i) if a in by_i[i]]
            if not rs:
                continue
            first = rs[-1]["tel"]["per_turn"][0]["context_in"] if rs[-1]["tel"]["per_turn"] else 0
            tot += (f"<tr><td>{esc(ARM_NAME[a])}</td><td class='num'>{sum(r['grade']['correct'] for r in rs)}/{len(rs)}</td>"
                    f"<td class='num'>{n(sum(r['tel']['tokens']['context_in'] for r in rs))}</td>"
                    f"<td class='num'>{n(sum(r['tel']['tokens']['output'] for r in rs))}</td>"
                    f"<td class='num'>{sum(r['tel']['tool_calls'] for r in rs)}</td>"
                    f"<td class='num'>{sum(r['tel']['agent_s'] for r in rs):.0f}s</td>"
                    f"<td class='num'>${rs[-1]['tel'].get('cost_cumulative', 0):.3f}</td><td class='num'>{n(first)}</td></tr>")
        out.append(
            f"<h3>Order {esc(order)}</h3>"
            "<table class='sum'><tr><th>Arm</th><th class='num'>correct</th><th class='num'>context tokens read</th>"
            "<th class='num'>output tokens</th><th class='num'>tool calls</th><th class='num'>answer time</th>"
            "<th class='num'>session cost</th><th class='num'>context at last question</th></tr>" + tot + "</table>"
            "<table class='ov'><tr><th>#</th><th>question</th><th colspan=6>Grep + read</th><th colspan=6>Code-search</th></tr>"
            "<tr><th></th><th></th>" + "".join("<th></th><th class='num'>ctx read</th><th class='num'>at start</th>"
            "<th class='num'>calls</th><th class='num'>time</th><th class='num'>cost</th>" for _ in ARMS) + "</tr>" + body + "</table>")
    return "".join(out)


def main(label: str) -> None:
    folder = ar.ROOT / label
    rows = ar.load([label])
    valid = [r for r in rows if r["valid"] and not r["tel"]["is_error"] and ar.is_clean(r)]

    by = {}
    for r in rows:
        by.setdefault(key_of(r), {})[r["arm"]] = r

    def agg(arm, get, rs=valid):
        v = [get(r) for r in rs if r["arm"] == arm]
        return st.mean(v) if v else 0.0

    both = [(d["grep"], d["mcp"]) for d in by.values()
            if all(a in d and d[a] in valid for a in ARMS) and d["grep"]["grade"]["correct"] and d["mcp"]["grade"]["correct"]]
    both_rows = [x for p in both for x in p]

    def sumrow(title, get, fmt, rs, lower_better=True):
        if not all(any(r["arm"] == a for r in rs) for a in ARMS):
            return f"<tr><td>{esc(title)}</td><td class='num'>–</td><td class='num'>–</td><td></td></tr>"
        g, m = agg("grep", get, rs), agg("mcp", get, rs)
        ratio = f"{m / g:.2f}×" if g else ""
        return (f"<tr><td>{esc(title)}</td><td class='num'>{fmt(g)}</td><td class='num'>{fmt(m)}</td>"
                f"<td class='num'>{ratio}</td></tr>")

    metrics = [
        ("Context tokens read (summed over turns)", lambda r: r["tel"]["tokens"]["context_in"], lambda x: n(x)),
        ("Fresh input tokens (uncached)", lambda r: r["tel"]["tokens"]["input"] + r["tel"]["tokens"]["cache_creation"], lambda x: n(x)),
        ("Output tokens", lambda r: r["tel"]["tokens"]["output"], lambda x: n(x)),
        ("Estimated cost", lambda r: r["tel"]["cost_usd"] or 0, lambda x: f"${x:.3f}"),
        ("Tool calls", lambda r: r["tel"]["tool_calls"], lambda x: f"{x:.1f}"),
        ("Turns", lambda r: r["tel"]["turns"], lambda x: f"{x:.1f}"),
        ("Answer time (question sent → answer)", lambda r: r["tel"]["agent_s"], lambda x: f"{x:.1f}s"),
        ("Wall time incl. start-up", lambda r: r["tel"]["wall_s"], lambda x: f"{x:.1f}s"),
    ]
    summary_all = "".join(sumrow(*m, valid) for m in metrics)
    summary_both = "".join(sumrow(*m, both_rows) for m in metrics) if both_rows else ""

    acc = {a: [r for r in valid if r["arm"] == a] for a in ARMS}
    acc_line = " · ".join(
        f"{ARM_NAME[a]}: <b>{sum(r['grade']['correct'] for r in acc[a])}/{len(acc[a])}</b> correct" for a in ARMS)
    total_cost = sum(r["tel"]["cost_usd"] or 0 for r in rows)

    overview = []
    detail = []
    for key in sorted(by):
        d = by[key]
        q = next(iter(d.values()))
        anchor = key.replace(" ", "_").replace("(", "").replace(")", "")
        exp = "; ".join(" ".join(filter(None, [e.get("repo"), e.get("path"), e.get("symbol")])) for e in q["expected"])
        cells = ""
        for a in ARMS:
            r = d.get(a)
            if not r:
                cells += "<td colspan=4>-</td>"
                continue
            t = r["tel"]
            cells += (f"<td>{badge(r['grade']['correct'], '✓', '✗')}</td><td class='num'>{t['agent_s']:.1f}s</td>"
                      f"<td class='num'>{n(t['tokens']['context_in'])}</td><td class='num'>${(t['cost_usd'] or 0):.3f}</td>")
        overview.append(f"<tr><td><a href='#{anchor}'>{esc(key)}</a></td><td class='q'>{esc(q['question'])}</td>{cells}</tr>")
        cards = "".join(arm_card(d[a], tool_timeline(load_events(folder, d[a])), exp) for a in ARMS if a in d)
        detail.append(
            f"<details id='{anchor}'><summary>{esc(key)} — {esc(q['question'])}</summary><div class='body'>"
            f"<p class='small'>Repo: {esc(q.get('repo') or '')} · Expected answer: {esc(exp)} · type {esc(q['type'])}{' · holdout' if q.get('holdout') else ''}</p>"
            f"<div class='cols'>{cards}</div></div></details>")

    bad = [r for r in rows if r not in valid]
    banner = (f'<div class="note" style="border-color:var(--bad);color:var(--bad)"><b>{len(bad)} of {len(rows)} runs are invalid and '
              f'excluded from every average</b> (tool list changed mid-run: the grep arm had the account&#39;s claude.ai connectors loaded, '
              f'which adds about 38k tokens to each request). Do not use this run to compare the arms; see the later runs.</div>') if bad else ""
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent trial report</title><style>{CSS}</style></head><body><main>
<h1>Grep vs code-search: per-query report</h1>
{banner}
<p class="sub">Run <b>{esc(label)}</b> · {len(by)} questions · {len(rows)} runs ({len(valid)} valid) · model {esc(rows[0]['model'])} through headless Claude Code · estimated total cost ${total_cost:.2f}</p>
<p>{acc_line}. Both arms correct on {len(both)} questions.</p>

<h2>Averages</h2>
<p class="small">Questions both arms answered correctly ({len(both)}), mean per run. Lower is better.</p>
<table class="sum"><tr><th></th><th class="num">Grep + read</th><th class="num">Code-search</th><th class="num">MCP / grep</th></tr>{summary_both}</table>
<p class="small">All valid runs ({len(valid)}):</p>
<table class="sum"><tr><th></th><th class="num">Grep + read</th><th class="num">Code-search</th><th class="num">MCP / grep</th></tr>{summary_all}</table>

{chat_section(rows)}
<h2>Every question</h2>
<table class="ov"><tr><th>id</th><th>question</th><th colspan=4>Grep + read</th><th colspan=4>Code-search</th></tr>
<tr><th></th><th></th><th></th><th class="num">time</th><th class="num">ctx tokens</th><th class="num">cost</th><th></th><th class="num">time</th><th class="num">ctx tokens</th><th class="num">cost</th></tr>
{''.join(overview)}</table>

<h2>Detail per question</h2>
<p class="small">Open a question to see each arm's full response, citations, token breakdown and every tool call.</p>
{''.join(detail)}

<h2>How to read this</h2>
<div class="note">One run per question per arm, questions written by the project owner, two small C# repos, headless Claude Code (not Claude Desktop). "Correct" = a citation matched the expected code (frozen rule in <code>evals/prompts/agent_v1.md</code>). Cost is Claude Code's list-price estimate; a Pro plan is not billed per token. Answer time starts when the question is sent, so process and MCP-server start-up are excluded. The code-search index was built beforehand; its build time and staleness are not counted.</div>
</main></body></html>"""
    (folder / "report.html").write_text(page, encoding="utf-8")

    cols = list(row_for_csv(rows[0]).keys())
    with open(folder / "runs.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["qid"], r["arm"])):
            w.writerow(row_for_csv(r))
    print(f"wrote {folder / 'report.html'} and {folder / 'runs.csv'}")


if __name__ == "__main__":
    main(sys.argv[1])
