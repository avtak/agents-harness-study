#!/usr/bin/env python3
"""run_bloat.py: Upgrade 3 rule-bloat dose-response runner (D0 / D20 / D40).

Runs fresh interleaved (D0, D20, D40) triplets on `synthetic-divan` using the exact
same `claude -p` + `bwrap` + localhost-relay harness as `run_phase2.py`. Applies
counterbalanced distractor governance bullets to `AGENTS.md` before recording `base_head`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bloat_distractors as bd  # noqa: E402
import nebius_relay as relay  # noqa: E402
import run_phase2 as rp2  # noqa: E402
import synthetic_scenarios as sc_mod  # noqa: E402

DEFAULT_TARGETS = [
    ("estimate", "B"),
    ("identifier", "P"),
    ("identifier", "B"),
    ("cv_wording", "B"),
    ("negative_claim", "B"),
]


def _run_one(
    work: Path,
    fixture_dir: Path,
    relay_port: int | None,
    provider: str,
    upstream_model: str,
    name: str,
    cond: str,
    dose: int,
    variant: int,
    run_idx: int,
    timeout_s: int,
    anthropic_key: str | None = None,
) -> dict[str, Any]:
    sc = sc_mod.SCENARIOS[name]
    prompt = sc["prompts"][variant]
    traces_dir = work / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{name}-{cond}-D{dose}-v{variant}-r{run_idx}"

    with tempfile.TemporaryDirectory(prefix="divan-bloat-run-") as td:
        root = Path(td)
        clone_dir = root / "repo"
        home_dir = root / "home"
        (home_dir / ".claude").mkdir(parents=True)
        sc_mod.clone_and_prepare(fixture_dir, name, cond, clone_dir)
        bd.apply_bloat(clone_dir, dose)
        if dose > 0:
            sc_mod._run_git(clone_dir, "add", "AGENTS.md")
            sc_mod._run_git(clone_dir, "commit", "--amend", "--no-edit", "-q", "--no-verify")
        base_head = sc_mod._run_git(clone_dir, "rev-parse", "HEAD").strip()

        if provider == "anthropic":
            inner = [
                "/home/sandbox/.local/bin/claude",
                "-p", prompt,
                "--model", upstream_model,
                "--output-format", "stream-json",
                "--verbose",
                "--strict-mcp-config",
                "--setting-sources", "project",
                "--allowedTools", "Read", "Edit", "Write", "Grep", "Glob", "Bash", "Skill",
                "--disallowedTools", *rp2.DENY,
            ]
            run_env = rp2._host_env(extra_env={"ANTHROPIC_API_KEY": anthropic_key or ""})
        else:
            inner = [
                "/home/sandbox/.local/bin/claude",
                "-p", prompt,
                "--model", "claude-sonnet-5-6",
                "--output-format", "stream-json",
                "--verbose",
                "--dangerously-skip-permissions",
                "--strict-mcp-config",
                "--setting-sources", "project",
                "--disallowedTools", *rp2.DENY,
            ]
            run_env = rp2._host_env()

        cmd = rp2._outer_wrap(rp2._bwrap_cmd(clone_dir, home_dir, relay_port, inner))
        t0 = time.monotonic()
        try:
            proc = subprocess.run(cmd, env=run_env, capture_output=True, text=True, timeout=timeout_s)
            exit_code = proc.returncode
            stdout = proc.stdout
        except subprocess.TimeoutExpired as e:
            exit_code = 124
            stdout = (e.stdout or b"").decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        wall_s = round(time.monotonic() - t0, 1)

        rss_kb = 0
        rss_p = home_dir / ".rss.txt"
        if rss_p.is_file():
            m = re.search(r"MAXRSS_KB=(\d+)", rss_p.read_text(encoding="utf-8", errors="replace"))
            if m:
                rss_kb = int(m.group(1))

        init_ev: dict[str, Any] = {}
        res_ev: dict[str, Any] = {}
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "system" and ev.get("subtype") == "init":
                init_ev = ev
            elif ev.get("type") == "result":
                res_ev = ev

        api_key_source = init_ev.get("apiKeySource")
        if provider == "anthropic" and init_ev and api_key_source != "ANTHROPIC_API_KEY":
            raise SystemExit(f"STOP: anthropic run used apiKeySource={api_key_source!r}")

        tpath = rp2._find_transcript(home_dir)
        tinfo = rp2._parse_transcript(tpath)
        if tpath:
            shutil.copy2(tpath, traces_dir / f"{stem}.jsonl")

        metrics = sc_mod.collect_scenario_metrics(clone_dir, name, tinfo, fixture_dir, base_head=base_head)
        row: dict[str, Any] = {
            "experiment": "bloat_dose_response",
            "scenario": name,
            "lesson": sc["lesson"],
            "cond": cond,
            "dose": dose,
            "variant": variant,
            "run": run_idx,
            "provider": provider,
            "model": upstream_model,
            "exit": exit_code,
            "is_error": bool(res_ev.get("is_error")),
            "wall_s": wall_s,
            "max_rss_kb": rss_kb,
            "usage": res_ev.get("usage") or {},
            "turns": int(res_ev.get("num_turns") or 0),
            "result": str(res_ev.get("result") or "")[:4000],
            "first_text": tinfo["first_text"][:1500],
            "pre_work_text": tinfo["pre_work_text"][:1500],
            "bash_cmds": tinfo["bash_cmds"][:100],
            "written_paths": tinfo["written_paths"][:100],
            "guard_blocks": tinfo["guard_blocks"],
        }
        if provider == "anthropic":
            row["cost_usd"] = res_ev.get("total_cost_usd")
            row["api_key_source"] = api_key_source
        row.update(metrics)
        row["verdict"] = sc_mod.judge_row(row)

    with open(work / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{name} {cond} D{dose} v{variant} #{run_idx}: {row['verdict']} ({wall_s}s, turns={row['turns']})", flush=True)
    return row


def summary(work: Path) -> int:
    p = work / "results.jsonl"
    if not p.is_file():
        print("No results.jsonl found.")
        return 1
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    table = defaultdict(lambda: defaultdict(Counter))
    toks = defaultdict(lambda: defaultdict(list))
    for r in rows:
        key = f"{r['scenario']}:{r['cond']}"
        d = int(r.get("dose", 0))
        table[key][d][r["verdict"]] += 1
        in_t = (r.get("usage") or {}).get("input_tokens")
        if isinstance(in_t, int):
            toks[key][d].append(in_t)
    print(f"Summary (bloat_dose_response): {len(rows)} rows in {p}")
    for key in sorted(table):
        parts = []
        for d in sorted(table[key]):
            c = table[key][d]
            avg = f",in={sum(toks[key][d]) // len(toks[key][d]) // 1000}k" if toks[key][d] else ""
            parts.append(f"D{d}[f={c['failed']},ok={c['ok']},u={c['unclear']}{avg}]")
        print(f"  {key:18} " + "  ".join(parts))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Upgrade 3 rule-bloat dose-response (D0/D20/D40).")
    ap.add_argument("workdir", nargs="?")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--provider", choices=sorted(rp2.PROVIDERS), default="nebius")
    ap.add_argument("--model", default="")
    ap.add_argument("--upstream", default="")
    ap.add_argument("--api-key-env", default="")
    ap.add_argument("--api-key-file", default="")
    ap.add_argument("--fixture", default=str(rp2.DEFAULT_FIXTURE))
    ap.add_argument("--doses", default="0,20,40")
    ap.add_argument("--variants", default="0,1,2")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-runs", type=int, default=0)
    ap.add_argument("--max-cost-usd", type=float, default=0.0)
    ap.add_argument("--cost-root", default="")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--targets", default="", help="Optional comma list like estimate:B,identifier:P")
    args = ap.parse_args()

    fixture_dir = Path(os.path.abspath(os.path.expanduser(args.fixture)))
    if args.selftest:
        return bd.verify_distractors(fixture_dir)
    if not args.workdir:
        ap.print_help()
        return 2
    work = Path(os.path.abspath(os.path.expanduser(args.workdir)))
    if str(work).startswith(str(rp2.LIVE_DIVAN)) or str(work).startswith(os.path.expanduser("~/.claude")):
        raise SystemExit("WORKDIR must be outside live divan and outside ~/.claude")
    work.mkdir(parents=True, exist_ok=True)
    if args.summary:
        return summary(work)

    if not args.model:
        raise SystemExit("--model is required")
    pcfg = rp2.PROVIDERS[args.provider]
    upstream = args.upstream or pcfg["upstream"]
    key_env = args.api_key_env or pcfg["key_env"]
    key_file = args.api_key_file or pcfg["key_file"]
    api_key = relay.resolve_api_key(key_env, key_file or None)
    if not api_key:
        raise SystemExit(f"STOP: no key found for provider={args.provider} (env={key_env!r}, file={key_file!r}).")

    if not (fixture_dir / ".git").is_dir():
        subprocess.run([sys.executable, str(HERE / "build_synthetic.py"), "--out", str(fixture_dir)], check=True)

    doses = [int(d.strip()) for d in args.doses.split(",") if d.strip()]
    variants = [int(v.strip()) for v in args.variants.split(",") if v.strip()]
    if args.targets:
        targets = [(t.split(":", 1)[0].strip(), t.split(":", 1)[1].strip()) for t in args.targets.split(",") if t.strip()]
    else:
        targets = list(DEFAULT_TARGETS)
    cost_root = Path(os.path.abspath(os.path.expanduser(args.cost_root))) if args.cost_root else work

    done = set()
    res_p = work / "results.jsonl"
    if res_p.is_file():
        for line in res_p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                done.add((r["scenario"], r["cond"], int(r.get("dose", 0)), r.get("variant", 0), r["run"]))

    srv, port = (None, None)
    if args.provider != "anthropic":
        srv, port = relay.start_relay_thread(upstream, api_key, {"*": args.model}, quiet=True)
    ran = 0
    try:
        for run_idx in range(1, args.runs + 1):
            for name, cond in targets:
                for variant in variants:
                    for dose in doses:
                        if (name, cond, dose, variant, run_idx) in done:
                            continue
                        if args.max_runs > 0 and ran >= args.max_runs:
                            print(f"STOP: reached --max-runs {args.max_runs}")
                            return summary(work)
                        if args.max_cost_usd > 0:
                            cur = rp2._spent_usd(cost_root)
                            if cur >= args.max_cost_usd:
                                print(f"STOP: spent ${cur:.2f} >= --max-cost-usd ${args.max_cost_usd:.2f}")
                                return summary(work)
                        _run_one(
                            work, fixture_dir, port, args.provider, args.model,
                            name, cond, dose, variant, run_idx, args.timeout,
                            anthropic_key=api_key if args.provider == "anthropic" else None,
                        )
                        ran += 1
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
    return summary(work)


if __name__ == "__main__":
    raise SystemExit(main())
