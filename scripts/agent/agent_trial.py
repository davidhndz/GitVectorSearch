"""Head-to-head agent trial through headless Claude Code: grep/read tools vs the code-search MCP tools.

    python scripts/agent/agent_trial.py run  --label pilot --limit 3          # every question in its own fresh session
    python scripts/agent/agent_trial.py chat --label qms8 --repo qms-repo      # ONE continuous chat per arm

`run` saves the raw stream-json events (with arrival times) to evals/results/agent/<label>/
<qid>__<arm>__r<k>.jsonl and appends a telemetry+score record to summary.jsonl in the same folder.
`chat` keeps one session per arm and sends the questions one after another (order A = file order,
order B = reversed), so context accumulates the way it does in a real conversation; it writes the same
per-question files and records (rep 0 = order A, rep 1 = order B) plus a `chat` field and the whole
session as session__<arm>__<order>.jsonl. Re-running a label skips what is already recorded.
Prompt, arms and scoring: evals/prompts/agent_v1.md. Needs `claude auth login` done once.
"""
import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from codesearch import config, evaluate
from codesearch.agent_eval import (ARMS, DEFAULT_ARMS, GITHUB_SERVER_NAME, GITHUB_TOKEN_ENV, GITHUB_TOOLS, GREP_TOOLS,
                                   MCP_SERVER_NAME, MCP_TOOLS, build_prompt, grade, summarize, tools_allowed_for)
from codesearch.registry import load_registry

OUT_ROOT = Path(config.PROJECT_ROOT) / "evals" / "results" / "agent"


def preflight(claude: str, arms: list[str]) -> None:
    out = subprocess.run([claude, "auth", "status"], capture_output=True, text=True, timeout=60).stdout
    if '"loggedIn": true' not in out:
        sys.exit("Claude Code is not logged in. Run `claude auth login` in your own terminal first.")
    if "mcp" in arms:
        chk = subprocess.run([sys.executable, "-m", "codesearch.mcp_server", "--check"],
                             capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        if chk.returncode != 0:
            sys.exit("MCP server check failed:\n" + chk.stdout + chk.stderr[-800:])
    if "github" in arms and not os.environ.get(GITHUB_TOKEN_ENV):
        sys.exit(f"The github arm needs {GITHUB_TOKEN_ENV} in the environment (the GitHub plugin reads the same variable). "
                 "Set it in your own shell; this script never reads or stores the value.")


def github_slugs(repo_paths: dict[str, str]) -> dict[str, str]:
    """Repo name -> GitHub `owner/repo`, from each checkout's origin remote (repos not on github.com are left out)."""
    out = {}
    for name, path in repo_paths.items():
        r = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"], capture_output=True, text=True)
        m = re.match(r"(?:https://(?:[^@/]+@)?github\.com/|git@github\.com:)([^/]+/[^/]+?)(?:\.git)?/?$", r.stdout.strip())
        if m:
            out[name] = m.group(1)
    return out


def build_command(claude: str, arm: str, model: str, budget: float, repo_paths: dict[str, str], mcp_cfg: Path) -> list[str]:
    cmd = [claude, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
           "--no-session-persistence",
           "--setting-sources", "", "--disable-slash-commands", "--model", model,
           "--max-budget-usd", str(budget)]
    if arm == "grep":
        # --strict-mcp-config with an empty config: without it the account's claude.ai connectors (Drive,
        # Gmail, ...) attach after turn 1 and add ~38k tokens of tool definitions to every request
        cmd += ["--tools", ",".join(GREP_TOOLS), "--allowedTools", ",".join(GREP_TOOLS),
                "--mcp-config", str(mcp_cfg.with_name("mcp_none.json")), "--strict-mcp-config"]
        for path in repo_paths.values():
            cmd += ["--add-dir", path]
    elif arm == "github":
        cmd += ["--tools", "", "--mcp-config", str(mcp_cfg.with_name("mcp_github.json")), "--strict-mcp-config",
                "--allowedTools", ",".join(GITHUB_TOOLS)]
    else:
        cmd += ["--tools", "", "--mcp-config", str(mcp_cfg), "--strict-mcp-config",
                "--allowedTools", ",".join(MCP_TOOLS)]
    return cmd


def run_session(cmd: list[str], prompts: list[str], cwd: Path, timeout: int, raw_path: Path, wait_mcp: bool):
    """One headless session over stream-json input, sending each prompt after the previous one has
    produced its `result`. In -p mode the model's first request goes out before MCP servers have connected
    (they are 'pending'), so the tools would be missing: the first prompt is sent only after `mcp_status`
    says no server is pending. Each prompt is marked by a synthetic `harness/user_sent` event (with its
    index); the clock for agent time starts at that mark."""
    env = dict(os.environ, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env)
    timed_out = threading.Event()

    def kill():
        timed_out.set()
        proc.kill()

    timer = threading.Timer(timeout * len(prompts), kill)
    timer.start()
    stderr_chunks: list[str] = []
    threading.Thread(target=lambda: stderr_chunks.append(proc.stderr.read()), daemon=True).start()

    events: list[tuple[float, dict]] = []
    status: list[list[dict]] = []
    results: list[dict] = []
    raw = open(raw_path, "w", encoding="utf-8")
    lock = threading.Lock()

    def record(t, ev):
        with lock:
            events.append((t, ev))
            raw.write(json.dumps({"t": round(t, 3), "e": ev}) + "\n")

    def reader():
        for line in proc.stdout:
            t = time.perf_counter() - t0
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "control_response":
                resp = ev.get("response", {}).get("response", {})
                if "mcpServers" in resp:
                    status.append(resp["mcpServers"])
                continue                                   # protocol chatter, not part of the run
            record(t, ev)
            if ev.get("type") == "result":
                results.append(ev)

    reader_thread = threading.Thread(target=reader, daemon=True)
    reader_thread.start()

    def send(obj):
        try:
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()
        except OSError:
            pass

    if wait_mcp:
        for i in range(120):                               # up to ~60 s for the server to connect
            before = len(status)
            send({"type": "control_request", "request_id": f"s{i}", "request": {"subtype": "mcp_status"}})
            for _ in range(20):
                if len(status) > before or proc.poll() is not None:
                    break
                time.sleep(0.05)
            if status and all(s.get("status") != "pending" for s in status[-1]):
                break
            time.sleep(0.5)
    for i, prompt in enumerate(prompts):
        record(time.perf_counter() - t0, {"type": "harness", "subtype": "user_sent", "index": i,
                                           "mcp_status": status[-1] if status else None})
        send({"type": "user", "message": {"role": "user", "content": prompt}})
        deadline = time.perf_counter() + timeout
        while len(results) <= i and proc.poll() is None and not timed_out.is_set() and time.perf_counter() < deadline:
            time.sleep(0.05)
        if len(results) <= i:                              # died, timed out, or no answer: stop the session
            break
    try:
        proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
    timer.cancel()
    reader_thread.join(timeout=5)
    raw.close()
    return events, "".join(stderr_chunks), timed_out.is_set()


def run_one(cmd: list[str], prompt: str, cwd: Path, timeout: int, raw_path: Path, wait_mcp: bool):
    return run_session(cmd, [prompt], cwd, timeout, raw_path, wait_mcp)


def split_by_prompt(events: list[tuple[float, dict]], n: int) -> list[list[tuple[float, dict]]]:
    """Events of each prompt of a session: from its `user_sent` mark up to the next one."""
    segs: list[list[tuple[float, dict]]] = [[] for _ in range(n)]
    cur = None
    for t, e in events:
        if e.get("type") == "harness" and e.get("subtype") == "user_sent":
            cur = e["index"]
        if cur is not None and cur < n:
            segs[cur].append((t, e))
    return segs


def make_record(args, q, arm, rep, tel, timed_out, stderr, repo_paths, extra=None) -> dict:
    g = grade(tel["final_text"], q, list(repo_paths.values()))
    valid = tools_allowed_for(arm, tel["tools_used"]) and not timed_out and tel["tools_changed"] == 0 and not tel["is_error"]
    if arm != "grep" and not any(s.get("status") == "connected" for s in (tel["mcp_servers"] or [])):
        valid = False
    rec = {"label": args.label, "qid": q.id, "arm": arm, "rep": rep, "question": q.question,
           "type": q.type, "repo": q.repo, "holdout": q.holdout, "model": args.model,
           "valid": valid, "timed_out": timed_out, "grade": g, "tel": tel,
           "stderr_tail": stderr[-400:],
           "expected": [{"repo": e.repo, "path": e.path, "symbol": e.symbol} for e in q.expected]}
    rec.update(extra or {})
    return rec


def run_chat(args, claude, questions, arms, repo_paths, out_dir, mcp_cfg, cwd, gh_repos) -> None:
    summary_path = out_dir / "summary.jsonl"
    done = set()
    if summary_path.exists():
        done = {(r["qid"], r["arm"], r["rep"]) for r in map(json.loads, summary_path.read_text(encoding="utf-8").splitlines())}
    for rep, order in enumerate(args.orders.split(",")):
        qs = questions if order == "A" else questions[::-1]
        arm_order = arms if order == "A" else arms[::-1]      # which arm goes first alternates with the order
        for arm in arm_order:
            if all((q.id, arm, rep) in done for q in qs):
                continue
            print(f"--- chat order {order}, arm {arm}: {len(qs)} questions in one session", flush=True)
            cmd = build_command(claude, arm, args.model, args.budget, repo_paths, mcp_cfg)
            prompts = [build_prompt(q.question, arm, repo_paths, gh_repos) for q in qs]
            events, stderr, timed_out = run_session(
                cmd, prompts, cwd, args.timeout, out_dir / f"session__{arm}__{order}.jsonl", wait_mcp=(arm != "grep"))
            prev_cost = 0.0
            for i, (q, seg) in enumerate(zip(qs, split_by_prompt(events, len(qs)))):
                if not seg:                                    # the session ended before this question
                    continue
                with open(out_dir / f"{q.id}__{arm}__r{rep}.jsonl", "w", encoding="utf-8") as f:
                    for t, e in seg:
                        f.write(json.dumps({"t": round(t, 3), "e": e}) + "\n")
                tel = summarize(seg, q)
                result = next((e for _, e in seg if e.get("type") == "result"), None)
                cum = float(result.get("total_cost_usd") or 0) if result else prev_cost
                tel["cost_usd"], tel["cost_cumulative"] = round(cum - prev_cost, 6), round(cum, 6)
                prev_cost = cum
                rec = make_record(args, q, arm, rep, tel, timed_out, stderr, repo_paths,
                                  {"chat": {"order": order, "index": i + 1, "of": len(qs)}})
                with open(summary_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
                tk = tel["tokens"]
                print(f"  [{order}{i + 1}/{len(qs)}] {q.id} {arm:<4} {'OK ' if rec['grade']['correct'] else 'MISS'} "
                      f"ctx_in={tk['context_in']:>7} start={tel['per_turn'][0]['context_in'] if tel['per_turn'] else 0:>7} "
                      f"out={tk['output']:>5} calls={tel['tool_calls']:>2} agent={tel['agent_s']:>5.1f}s "
                      f"${tel['cost_usd']:.3f} (cum ${cum:.3f})"
                      f"{'' if rec['valid'] else '  INVALID'}{'  ERROR' if tel['is_error'] else ''}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "chat"])
    ap.add_argument("--label", required=True)
    ap.add_argument("--questions", default=str(config.EVAL_CONTRIBUTED_PATH))
    ap.add_argument("--ids", default="", help="comma-separated question ids")
    ap.add_argument("--repo", default="", help="only questions of this repo (chat)")
    ap.add_argument("--orders", default="A,B", help="chat: A = file order, B = reversed")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--arms", default=",".join(DEFAULT_ARMS), help="comma-separated, from " + ", ".join(ARMS))
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--budget", type=float, default=1.0, help="max USD per run (per session in chat mode: x questions)")
    ap.add_argument("--timeout", type=int, default=600, help="seconds per question")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()

    claude = shutil.which("claude") or sys.exit("`claude` is not on PATH")
    arms = [a for a in args.arms.split(",") if a in ARMS]
    preflight(claude, arms)

    questions = evaluate.load_questions(Path(args.questions))
    if args.ids:
        wanted = set(args.ids.split(","))
        questions = [q for q in questions if q.id in wanted]
    if args.repo:
        questions = [q for q in questions if q.repo == args.repo]
    if args.limit:
        questions = questions[: args.limit]
    registry = load_registry(config.REGISTRY_PATH)
    repo_paths = {n: str(r.path) for n, r in registry.items()}
    gh_repos = github_slugs(repo_paths) if "github" in arms else {}
    out_dir = OUT_ROOT / args.label
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / "summary.jsonl"

    mcp_env = {k: v for k, v in os.environ.items() if k.startswith("CODESEARCH_")}
    mcp_cfg = out_dir / "mcp.json"
    mcp_cfg.write_text(json.dumps({"mcpServers": {MCP_SERVER_NAME: {
        "command": sys.executable, "args": ["-m", "codesearch.mcp_server"], "env": mcp_env}}}, indent=2))
    (out_dir / "mcp_none.json").write_text(json.dumps({"mcpServers": {}}))
    # Same entry as the plugin's own .mcp.json. The token stays in the environment (Claude Code expands ${VAR});
    # it is never written to this file.
    (out_dir / "mcp_github.json").write_text(json.dumps({"mcpServers": {GITHUB_SERVER_NAME: {
        "type": "http", "url": "https://api.githubcopilot.com/mcp/",
        "headers": {"Authorization": "Bearer ${" + GITHUB_TOKEN_ENV + "}"}}}}, indent=2))
    cwd = Path(tempfile.gettempdir()) / "agent_trial_cwd"
    cwd.mkdir(exist_ok=True)

    if args.cmd == "chat":
        args.budget = args.budget * max(1, len(questions))     # one budget for the whole session
        print(f"chat: {len(questions)} questions, arms {arms}, orders {args.orders}, model {args.model} -> {out_dir}")
        run_chat(args, claude, questions, arms, repo_paths, out_dir, mcp_cfg, cwd, gh_repos)
        return

    done = set()
    if summary_path.exists():
        done = {(r["qid"], r["arm"], r["rep"]) for r in map(json.loads, summary_path.read_text(encoding="utf-8").splitlines())}
    rng = random.Random(args.seed)
    total = len(questions) * len(arms) * args.repeats
    print(f"{len(questions)} questions x {len(arms)} arms x {args.repeats} = {total} runs, model {args.model}, "
          f"max ${args.budget}/run -> {out_dir}")
    n = 0
    for rep in range(args.repeats):
        for q in questions:
            order = arms[:]
            rng.shuffle(order)                      # arm order varies, so cache warmth does not favour one arm
            for arm in order:
                n += 1
                if (q.id, arm, rep) in done:
                    continue
                cmd = build_command(claude, arm, args.model, args.budget, repo_paths, mcp_cfg)
                prompt = build_prompt(q.question, arm, repo_paths, gh_repos)
                raw_path = out_dir / f"{q.id}__{arm}__r{rep}.jsonl"
                events, stderr, timed_out = run_one(cmd, prompt, cwd, args.timeout, raw_path, wait_mcp=(arm != "grep"))
                tel = summarize(events, q)
                rec = make_record(args, q, arm, rep, tel, timed_out, stderr, repo_paths)
                with open(summary_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
                tk, g, valid = tel["tokens"], rec["grade"], rec["valid"]
                print(f"[{n}/{total}] {q.id} {arm:<4} {'OK ' if g['correct'] else 'MISS'} "
                      f"ctx_in={tk['context_in']:>7} out={tk['output']:>5} calls={tel['tool_calls']:>2} "
                      f"agent={tel['agent_s']:>5.1f}s ${tel['cost_usd'] or 0:.3f}"
                      f"{'' if valid else '  INVALID'}{'  ERROR' if tel['is_error'] else ''}", flush=True)


if __name__ == "__main__":
    main()
