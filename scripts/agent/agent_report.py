"""Head-to-head report for an agent trial.

    python scripts/agent/agent_report.py LABEL [LABEL ...] [--questions]

Reads evals/results/agent/<label>/summary.jsonl (written by agent_trial.py). Prints accuracy, then the
token / time / cost / tool-call comparison for (a) every valid run and (b) only the questions BOTH arms
answered correctly (the fair comparison for cost), with paired differences and 95% intervals.
"""
import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

from codesearch import config
from codesearch.evaluate import bootstrap_ci

ROOT = Path(config.PROJECT_ROOT) / "evals" / "results" / "agent"
ARMS = ("grep", "mcp")
METRICS = [          # (label, getter)
    ("context tokens read", lambda r: r["tel"]["tokens"]["context_in"]),
    ("  turn-1 context (fixed)", lambda r: r["tel"]["per_turn"][0]["context_in"] if r["tel"]["per_turn"] else 0),
    ("  growth after turn 1", lambda r: (r["tel"]["per_turn"][-1]["context_in"] - r["tel"]["per_turn"][0]["context_in"]) if r["tel"]["per_turn"] else 0),
    ("fresh input (no cache)", lambda r: r["tel"]["tokens"]["input"] + r["tel"]["tokens"]["cache_creation"]),
    ("output tokens", lambda r: r["tel"]["tokens"]["output"]),
    ("total tokens", lambda r: r["tel"]["tokens"]["total"]),
    ("cost USD (est.)", lambda r: r["tel"]["cost_usd"] or 0.0),
    ("tool calls", lambda r: r["tel"]["tool_calls"]),
    ("tool result tokens (est.)", lambda r: r["tel"]["tool_result_tokens_est"]),
    ("turns", lambda r: r["tel"]["turns"]),
    ("agent time s", lambda r: r["tel"]["agent_s"]),
    ("wall time s", lambda r: r["tel"]["wall_s"]),
]


def is_clean(r):
    """False for runs whose tool list changed mid-run. Runs made before that was recorded are judged by
    its signature: in the grep arm the request grew by more than 25k tokens after turn 1 (the account's
    claude.ai connectors attaching late; label human1 has this leak, later labels guard against it)."""
    t = r["tel"]
    if "tools_changed" in t:
        return t["tools_changed"] == 0
    pt = t["per_turn"]
    return not (r["arm"] == "grep" and len(pt) > 1 and pt[1]["context_in"] - pt[0]["context_in"] > 25000)


def granular_hit(r):
    """Post-hoc, looser than the frozen rule: citing a METHOD of the expected class also counts."""
    if r["grade"]["correct"]:
        return True
    for c in r["grade"]["citations"] or []:
        for e in r["expected"]:
            sym, esym = (c.get("symbol") or "").lower(), (e.get("symbol") or "").lower()
            if esym and not e.get("path") and sym.startswith(esym + ".") and (not e.get("repo") or e["repo"] == c.get("repo")):
                return True
    return False


def load(labels):
    rows = []
    for label in labels:
        f = ROOT / label / "summary.jsonl"
        rows += [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    return rows


def fmt(x):
    return f"{x:,.0f}" if abs(x) >= 100 else f"{x:,.2f}"


def per_arm_table(rows, title):
    print(f"\n{title}")
    print(f"{'metric':<28}" + "".join(f"{a + ' mean':>14}{a + ' median':>14}" for a in ARMS) + f"{'mcp/grep':>10}")
    for name, get in METRICS:
        vals = {a: [get(r) for r in rows if r["arm"] == a] for a in ARMS}
        if not all(vals.values()):
            continue
        means = {a: st.mean(v) for a, v in vals.items()}
        meds = {a: st.median(v) for a, v in vals.items()}
        ratio = means["mcp"] / means["grep"] if means["grep"] else float("nan")
        print(f"{name:<28}" + "".join(f"{fmt(means[a]):>14}{fmt(meds[a]):>14}" for a in ARMS) + f"{ratio:>10.2f}")


def paired(rows):
    """Per (question, repeat): mcp minus grep, only where both runs are valid and correct."""
    by = defaultdict(dict)
    for r in rows:
        by[(r["qid"], r["rep"])][r["arm"]] = r
    pairs = [(d["grep"], d["mcp"]) for d in by.values() if len(d) == 2]
    return pairs


def main(labels, show_questions):
    rows = [r for r in load(labels)]
    ok = lambda r: r["valid"] and not r["tel"]["is_error"] and is_clean(r)
    valid = [r for r in rows if ok(r)]
    print(f"runs {len(rows)}, valid {len(valid)}, invalid {len(rows) - len(valid)}")
    for r in rows:
        if not ok(r):
            why = ("timeout" if r["timed_out"] else "error" if r["tel"]["is_error"] else
                   "tool list changed mid-run (connector leak)" if not is_clean(r) else "tool leak / MCP not connected")
            print(f"  INVALID {r['qid']} {r['arm']}: {why} tools={r['tel']['tools_used']}")

    print("\nAccuracy (valid runs; strict = a citation matched the expected code)")
    for a in ARMS:
        rs = [r for r in valid if r["arm"] == a]
        if rs:
            c = sum(r["grade"]["correct"] for r in rs)
            m = sum(r["grade"]["mentioned"] for r in rs)
            gh = sum(granular_hit(r) for r in rs)
            print(f"  {a:<5} correct {c}/{len(rs)} ({c / len(rs):.0%})   post-hoc incl. a method of the expected class {gh}/{len(rs)}   "
                  f"named the answer in the text {m}/{len(rs)}")

    per_arm_table(valid, "ALL valid runs")
    pairs = [(g, m) for g, m in paired(valid) if g["grade"]["correct"] and m["grade"]["correct"]]
    print(f"\nQuestions both arms answered correctly: {len(pairs)}")
    if pairs:
        per_arm_table([x for p in pairs for x in p], "BOTH-CORRECT questions only (the fair cost comparison)")
        print(f"\nPaired difference mcp - grep on both-correct questions (negative = mcp cheaper/faster), 95% CI")
        for name, get in METRICS:
            d = [get(m) - get(g) for g, m in pairs]
            lo, hi = bootstrap_ci(d) if len(d) > 1 else (d[0], d[0])
            wins = sum(1 for x in d if x < 0)
            print(f"  {name:<28}{fmt(st.mean(d)):>12}  [{fmt(lo)}, {fmt(hi)}]  mcp lower in {wins}/{len(d)}")

    first = [(r["arm"], r["tel"]["first_seen"]) for r in valid if r["tel"]["first_seen"]]
    if first:
        print("\nFirst time the expected code appeared in a tool result (seconds, tool calls)")
        for a in ARMS:
            xs = [f for arm, f in first if arm == a]
            if xs:
                print(f"  {a:<5} {len(xs)} runs  median {st.median(x['t'] for x in xs):.1f}s, "
                      f"{st.median(x['tool_calls'] for x in xs):.0f} calls")

    print("\nTools used (calls per run, mean)")
    for a in ARMS:
        rs = [r for r in valid if r["arm"] == a]
        counts = defaultdict(int)
        for r in rs:
            for k, v in r["tel"]["tool_counts"].items():
                counts[k] += v
        if rs:
            print(f"  {a:<5} " + ", ".join(f"{k.replace('mcp__code-search__', '')} {v / len(rs):.1f}" for k, v in sorted(counts.items())))

    if show_questions:
        print("\nPer question")
        by = defaultdict(dict)
        for r in rows:
            by[r["qid"]][r["arm"]] = r
        for qid, d in sorted(by.items()):
            line = f"{qid} "
            for a in ARMS:
                r = d.get(a)
                if r:
                    tk = r["tel"]["tokens"]
                    line += (f"| {a} {'OK ' if r['grade']['correct'] else 'MISS'} ctx={tk['context_in']:>7,} out={tk['output']:>5,} "
                             f"calls={r['tel']['tool_calls']:>2} {r['tel']['agent_s']:>5.1f}s ")
            print(line)


def chat_summary(rows):
    """For labels made with `agent_trial.py chat`: one session per arm and order, questions in sequence."""
    chats = [r for r in rows if "chat" in r]
    if not chats:
        return
    print("\n=== CHAT VIEW (one continuous session per arm; context accumulates) ===")
    for order in sorted({r["chat"]["order"] for r in chats}):
        print(f"\nOrder {order}")
        print(f"{'':<14}" + "".join(f"{a:^52}" for a in ARMS))
        print(f"{'#  question':<14}" + "".join(f"{'ok   ctx read  at-start  calls  time   cum $':^52}" for _ in ARMS))
        by = defaultdict(dict)
        for r in chats:
            if r["chat"]["order"] == order:
                by[r["chat"]["index"]][r["arm"]] = r
        for i in sorted(by):
            line = f"{i:>2} {next(iter(by[i].values()))['qid']:<10}"
            for a in ARMS:
                r = by[i].get(a)
                if not r:
                    line += " " * 52
                    continue
                t = r["tel"]
                start = t["per_turn"][0]["context_in"] if t["per_turn"] else 0
                line += (f"{'OK ' if r['grade']['correct'] else 'MISS':<5}{t['tokens']['context_in']:>9,}{start:>10,}"
                         f"{t['tool_calls']:>7}{t['agent_s']:>6.1f}s{t.get('cost_cumulative', 0):>8.3f}      ")
            print(line)
        print("  totals:")
        for a in ARMS:
            rs = [by[i][a] for i in sorted(by) if a in by[i]]
            if not rs:
                continue
            ok = sum(r["grade"]["correct"] for r in rs)
            last = rs[-1]["tel"]
            print(f"    {a:<5} correct {ok}/{len(rs)}  context tokens read {sum(r['tel']['tokens']['context_in'] for r in rs):>9,}  "
                  f"output {sum(r['tel']['tokens']['output'] for r in rs):>6,}  tool calls {sum(r['tel']['tool_calls'] for r in rs):>3}  "
                  f"answer time {sum(r['tel']['agent_s'] for r in rs):>6.1f}s  cost ${last.get('cost_cumulative', 0):.3f}  "
                  f"context at last question start {last['per_turn'][0]['context_in'] if last['per_turn'] else 0:,}")


if __name__ == "__main__":
    labels = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(labels, "--questions" in sys.argv)
    chat_summary(load(labels))
