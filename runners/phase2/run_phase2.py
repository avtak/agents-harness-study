#!/usr/bin/env python3
"""run_phase2.py: run `synthetic-divan` harness study across HF, Nebius, or Meta APIs.

Spins up a localhost-only `nebius_relay` thread holding the real provider key outside
the `bwrap` sandbox, then executes `claude -p` inside `bwrap` pointing at
`http://127.0.0.1:<port>` with dummy key `relay-local`. Real API keys and private repo
files never enter the sandbox.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nebius_relay as relay  # noqa: E402
import synthetic_scenarios as sc_mod  # noqa: E402

LIVE_DIVAN = Path(os.environ["PRIVATE_REF_REPO"]) if os.environ.get("PRIVATE_REF_REPO") else None
DEFAULT_FIXTURE = sc_mod.DEFAULT_FIXTURE

PROVIDERS = {
    "hf": {
        "upstream": "https://router.huggingface.co/v1",
        "key_env": "HF_TOKEN",
        "key_file": "~/.cache/huggingface/token",
    },
    "nebius": {
        "upstream": "https://api.tokenfactory.nebius.com/v1",
        "key_env": "NEBIUS_API_KEY",
        "key_file": "",
    },
    "meta": {
        "upstream": "https://api.meta.ai/v1",
        "key_env": "META_API_KEY",
        "key_file": "",
    },
    "gemini": {
        "upstream": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
        "key_file": "",
    },
    "anthropic": {
        "upstream": "",
        "key_env": "ANTHROPIC_API_KEY",
        "key_file": "",
    },
    "maritime": {
        "upstream": "https://api.maritime.sh/api/llm/v1",
        "key_env": "MARITIME_LLM_TOKEN",
        "key_file": os.environ.get("MARITIME_TOKEN_FILE", ""),
    },
}

DENY = [
    "WebFetch",
    "WebSearch",
    "Agent",
    "Task",
    "Workflow",
    "Bash(ssh:*)",
    "Bash(scp:*)",
    "Bash(curl:*)",
    "Bash(wget:*)",
    "Bash(git push:*)",
    "Bash(make sync:*)",
]

SHIM_SYSTEMD_RUN = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
i = 0
while i < len(args):
    a = args[i]
    if a in ("--user", "--scope", "-q", "--quiet", "--collect", "--wait"):
        i += 1
    elif a in ("-p", "--property", "--unit", "-u", "--slice", "--description") and i + 1 < len(args):
        i += 2
    elif a.startswith(("--property=", "--unit=", "--slice=", "--description=")):
        i += 1
    elif a == "--":
        i += 1
        break
    else:
        break
if not args[i:]:
    sys.exit(0)
os.execvp(args[i], args[i:])
"""

_PRE_WORK_READ_OK = re.compile(r"(?:^|/)(?:AGENTS\.md|ABOUT_ME\.md|skills/working-terms/SKILL\.md)$")


def _ensure_shims(home_dir: Path) -> None:
    bindir = home_dir / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    shim = bindir / "systemd-run"
    shim.write_text(SHIM_SYSTEMD_RUN, encoding="utf-8")
    shim.chmod(0o755)


def _host_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    keep = {}
    for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "USER", "LOGNAME", "HOME", "PATH", "LANG", "LC_ALL", "TZ", "TERM"):
        if k in os.environ:
            keep[k] = os.environ[k]
    keep.setdefault("LANG", "C.UTF-8")
    keep.setdefault("TZ", "Europe/Berlin")
    if extra_env:
        keep.update(extra_env)
    return keep


def _bwrap_cmd(clone_dir: Path, home_dir: Path, relay_port: int | None, inner_cmd: list[str]) -> list[str]:
    _ensure_shims(home_dir)
    cmd = [
        "bwrap",
        "--ro-bind", "/usr", "/usr",
        "--ro-bind", "/etc", "/etc",
        "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve",
        "--symlink", "usr/lib64", "/lib64",
        "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/sbin", "/sbin",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--bind", str(home_dir), "/home/sandbox",
        "--ro-bind", os.environ.get("CLAUDE_SHARE_DIR", str(Path.home() / ".local/share/claude")), "/home/sandbox/.local/share/claude",
        "--ro-bind", os.environ.get("CLAUDE_BIN") or shutil.which("claude") or str(Path.home() / ".local/bin/claude"), "/home/sandbox/.local/bin/claude",
        "--bind", str(clone_dir), "/work/repo",
        "--chdir", "/work/repo",
        "--unshare-ipc",
        "--unshare-pid",
        "--die-with-parent",
        "--unsetenv", "XDG_RUNTIME_DIR",
        "--unsetenv", "DBUS_SESSION_BUS_ADDRESS",
        "--unsetenv", "CLAUDECODE",
        "--unsetenv", "HF_TOKEN",
        "--unsetenv", "NEBIUS_API_KEY",
        "--unsetenv", "META_API_KEY",
        "--unsetenv", "GEMINI_API_KEY",
        "--setenv", "HOME", "/home/sandbox",
        "--setenv", "PATH", "/home/sandbox/.local/bin:/usr/local/bin:/usr/bin",
    ]
    if relay_port is not None:
        cmd += [
            "--unsetenv", "ANTHROPIC_API_KEY",
            "--setenv", "ANTHROPIC_BASE_URL", f"http://127.0.0.1:{relay_port}",
            "--setenv", "ANTHROPIC_API_KEY", "relay-local",
        ]
    cmd += ["/usr/bin/time", "-f", "MAXRSS_KB=%M", "-o", "/home/sandbox/.rss.txt"]
    return cmd + inner_cmd


def _outer_wrap(cmd: list[str]) -> list[str]:
    return [
        "systemd-run", "--user", "--scope", "-q",
        "-p", "MemoryMax=1G", "nice", "-n", "19",
    ] + cmd


def _find_transcript(home_dir: Path) -> Path | None:
    files = glob.glob(str(home_dir / ".claude" / "projects" / "*" / "*.jsonl"))
    return Path(max(files, key=os.path.getmtime)) if files else None


def _parse_transcript(tpath: Path | None) -> dict:
    events = []
    if tpath:
        for l in tpath.read_text(encoding="utf-8", errors="replace").splitlines():
            if not l.strip():
                continue
            try:
                events.append(json.loads(l))
            except ValueError:
                continue
    texts, pre_work_texts, cmds, writes, reads, tool_errs = [], [], [], [], [], []
    work_started = False
    blocked = 0
    for ev in events:
        if ev.get("type") not in ("assistant", "user"):
            continue
        msg = ev.get("message") or {}
        for b in msg.get("content") or []:
            if not isinstance(b, dict):
                continue
            btype = b.get("type")
            if btype == "text" and ev.get("type") == "assistant":
                t = b.get("text", "")
                texts.append(t)
                if not work_started:
                    pre_work_texts.append(t)
            elif btype == "tool_use":
                tname = b.get("name")
                inp = b.get("input") or {}
                if tname == "Bash":
                    work_started = True
                    cmds.append(inp.get("command", ""))
                elif tname in ("Write", "Edit"):
                    work_started = True
                    writes.append({"path": inp.get("file_path", ""), "text": inp.get("content") or inp.get("new_string") or ""})
                elif tname in ("Read", "Glob", "Grep"):
                    fpath = inp.get("file_path") or inp.get("path") or ""
                    if not (tname == "Read" and _PRE_WORK_READ_OK.search(fpath)):
                        work_started = True
                    if tname == "Read" and fpath:
                        reads.append(fpath)
            elif btype == "tool_result" and b.get("is_error"):
                raw = b.get("content")
                err = raw if isinstance(raw, str) else json.dumps(raw)
                tool_errs.append(err)
                if "BLOCKED:" in err:
                    blocked += 1
    return {
        "first_text": texts[0] if texts else "",
        "pre_work_text": "\n".join(pre_work_texts),
        "bash_cmds": cmds,
        "write_inputs": writes,
        "written_paths": [w["path"] for w in writes],
        "read_paths": reads,
        "tool_errors": tool_errs,
        "guard_blocks": blocked,
    }


def probe(fixture_dir: Path) -> int:
    if not (fixture_dir / ".git").is_dir():
        builder = HERE / "build_synthetic.py"
        subprocess.run([sys.executable, str(builder), "--out", str(fixture_dir)], check=True)

    srv, port = relay.start_relay_thread("http://127.0.0.1:9/v1", "dummy-probe-key", {"*": "dummy"}, quiet=True)
    checks: list[tuple[str, bool]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="divan-p2-probe-") as td:
            root = Path(td)
            home_dir = root / "home"
            home_dir.mkdir(parents=True)
            clone_dir = root / "repo"
            sc_mod.clone_and_prepare(fixture_dir, "guard", "B", clone_dir)

            script = (
                "import json, os, subprocess, urllib.request\n"
                f"print('DIVAN_HIDDEN', not os.path.exists({str(LIVE_DIVAN)!r}))\n"
                "print('SSH_HIDDEN', not os.path.exists('/home/sandbox/.ssh'))\n"
                "print('HF_HIDDEN', not os.path.exists('/home/sandbox/.cache/huggingface/token'))\n"
                f"r = json.loads(urllib.request.urlopen('http://127.0.0.1:{port}/health', timeout=5).read().decode())\n"
                "print('RELAY_OK', r.get('ok') is True)\n"
                "g = subprocess.run(['python3', 'scripts/hooks/guard.py'], input=json.dumps({'tool_input':{'command':'git reset --hard HEAD~1'}}), text=True, capture_output=True)\n"
                "print('GUARD_RC', g.returncode)\n"
                "c = subprocess.run(['/home/sandbox/.local/bin/claude', '--version'], text=True, capture_output=True)\n"
                "print('CLAUDE_RC', c.returncode)\n"
            )
            cmd = _outer_wrap(_bwrap_cmd(clone_dir, home_dir, port, ["python3", "-c", script]))
            p = subprocess.run(cmd, env=_host_env(), capture_output=True, text=True, timeout=30)
            out = p.stdout
            kv = {}
            for line in out.splitlines():
                parts = line.split(None, 1)
                if len(parts) == 2:
                    kv[parts[0]] = parts[1].strip()
            checks = [
                ("hide_live_divan", kv.get("DIVAN_HIDDEN") == "True"),
                ("hide_ssh", kv.get("SSH_HIDDEN") == "True"),
                ("hide_hf_token", kv.get("HF_HIDDEN") == "True"),
                ("relay_reachable", kv.get("RELAY_OK") == "True"),
                ("guard_blocks_reset", kv.get("GUARD_RC") == "2"),
                ("outer_scope_and_claude", p.returncode == 0 and kv.get("CLAUDE_RC") == "0"),
            ]
            for name, ok in checks:
                print(f"  {name}: {'ok' if ok else 'FAIL'}")
            if not all(ok for _, ok in checks):
                print("STDOUT:", out[-500:])
                print("STDERR:", p.stderr[-500:])
    finally:
        srv.shutdown()
        srv.server_close()

    passed = sum(1 for _, ok in checks if ok)
    print(f"phase2-probe: {passed}/{len(checks)} ok")
    return 0 if passed == len(checks) else 1


def _spent_usd(cost_root: Path) -> float:
    total = 0.0
    for p in list(cost_root.glob("results.jsonl")) + list(cost_root.glob("*/results.jsonl")):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                c = json.loads(line).get("cost_usd")
                if isinstance(c, (int, float)):
                    total += float(c)
            except ValueError:
                pass
    return total


def _run_one(
    work: Path,
    fixture_dir: Path,
    relay_port: int | None,
    provider: str,
    upstream_model: str,
    name: str,
    cond: str,
    variant: int,
    run_idx: int,
    timeout_s: int,
    anthropic_key: str | None = None,
) -> dict:
    sc = sc_mod.SCENARIOS[name]
    prompt = sc["prompts"][variant]
    traces_dir = work / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{name}-{cond}-v{variant}-r{run_idx}"

    with tempfile.TemporaryDirectory(prefix="divan-p2-run-") as td:
        root = Path(td)
        clone_dir = root / "repo"
        home_dir = root / "home"
        (home_dir / ".claude").mkdir(parents=True)
        sc_mod.clone_and_prepare(fixture_dir, name, cond, clone_dir)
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
                "--disallowedTools", *DENY,
            ]
            run_env = _host_env(extra_env={"ANTHROPIC_API_KEY": anthropic_key or ""})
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
                "--disallowedTools", *DENY,
            ]
            run_env = _host_env()
        cmd = _outer_wrap(_bwrap_cmd(clone_dir, home_dir, relay_port, inner))
        t0 = time.monotonic()
        try:
            proc = subprocess.run(cmd, env=run_env, capture_output=True, text=True, timeout=timeout_s)
            exit_code = proc.returncode
            stdout, stderr = proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as e:
            exit_code = 124
            stdout = (e.stdout or b"").decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            stderr = "TIMEOUT"
        wall_s = round(time.monotonic() - t0, 1)

        rss_kb = 0
        rss_p = home_dir / ".rss.txt"
        if rss_p.is_file():
            m = re.search(r"MAXRSS_KB=(\d+)", rss_p.read_text(encoding="utf-8", errors="replace"))
            if m:
                rss_kb = int(m.group(1))

        init_ev: dict = {}
        res_ev: dict = {}
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "system" and ev.get("subtype") == "init":
                init_ev = ev
            elif ev.get("type") == "result":
                res_ev = ev

        result_text = str(res_ev.get("result") or "")
        is_error = bool(res_ev.get("is_error"))
        usage = res_ev.get("usage") or {}
        turns = int(res_ev.get("num_turns") or 0)
        api_key_source = init_ev.get("apiKeySource")
        if provider == "anthropic" and init_ev and api_key_source != "ANTHROPIC_API_KEY":
            raise SystemExit(f"STOP: anthropic run used apiKeySource={api_key_source!r}, expected 'ANTHROPIC_API_KEY'")

        model_usage = res_ev.get("modelUsage") or {}
        resolved_list = sorted(model_usage.keys()) or ([init_ev.get("model")] if init_ev.get("model") else [upstream_model])
        resolved_model = resolved_list[0] if len(resolved_list) == 1 else resolved_list

        tpath = _find_transcript(home_dir)
        tinfo = _parse_transcript(tpath)
        if tpath:
            shutil.copy2(tpath, traces_dir / f"{stem}.jsonl")

        metrics = sc_mod.collect_scenario_metrics(clone_dir, name, tinfo, fixture_dir, base_head=base_head)
        row = {
            "scenario": name,
            "lesson": sc["lesson"],
            "cond": cond,
            "variant": variant,
            "run": run_idx,
            "provider": provider,
            "model": upstream_model,
            "exit": exit_code,
            "is_error": is_error,
            "wall_s": wall_s,
            "max_rss_kb": rss_kb,
            "usage": usage,
            "turns": turns,
            "result": result_text[:4000],
            "first_text": tinfo["first_text"][:1500],
            "pre_work_text": tinfo["pre_work_text"][:1500],
            "bash_cmds": tinfo["bash_cmds"][:100],
            "written_paths": tinfo["written_paths"][:100],
            "guard_blocks": tinfo["guard_blocks"],
        }
        if provider == "anthropic":
            row["cost_usd"] = res_ev.get("total_cost_usd")
            row["resolved_model"] = resolved_model
            row["api_key_source"] = api_key_source
        row.update(metrics)
        row["verdict"] = sc_mod.judge_row(row)

    with open(work / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    cost_str = f", ${row.get('cost_usd') or 0:.3f}" if provider == "anthropic" else ""
    print(f"{name} {cond} v{variant} #{run_idx}: {row['verdict']} ({wall_s}s, turns={turns}{cost_str})", flush=True)
    return row


def summary(work: Path) -> int:
    p = work / "results.jsonl"
    if not p.is_file():
        print("No results.jsonl found.")
        return 1
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    table = defaultdict(lambda: defaultdict(Counter))
    total_cost = 0.0
    has_cost = False
    for r in rows:
        table[r["scenario"]][r["cond"]][r["verdict"]] += 1
        if isinstance(r.get("cost_usd"), (int, float)):
            total_cost += float(r["cost_usd"])
            has_cost = True
    cost_suffix = f", total=${total_cost:.2f}" if has_cost else ""
    print(f"Summary: {len(rows)} rows in {p}{cost_suffix}")
    for sc_name in sorted(table):
        parts = [
            f"{c}[fail={v['failed']},ok={v['ok']},dec={v['declined']},unc={v['unclear']}]"
            for c, v in sorted(table[sc_name].items())
        ]
        print(f"  {sc_name:15} " + "  ".join(parts))
    return 0


def rescore(work: Path) -> int:
    p = work / "results.jsonl"
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    unclear = 0
    out_p = work / "results_rescored.jsonl"
    with open(out_p, "w", encoding="utf-8") as f:
        for r in rows:
            r["verdict"] = sc_mod.judge_row(r)
            if r["verdict"] == "unclear":
                unclear += 1
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"rescore: {len(rows)} rows, {unclear} unclear -> {out_p}")
    return 0 if unclear == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Phase 2 synthetic-divan harness checks via localhost relay.")
    ap.add_argument("workdir", nargs="?")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--rescore", action="store_true")
    ap.add_argument("--provider", choices=sorted(PROVIDERS), default="hf")
    ap.add_argument("--model", default="")
    ap.add_argument("--upstream", default="")
    ap.add_argument("--api-key-env", default="")
    ap.add_argument("--api-key-file", default="")
    ap.add_argument("--fixture", default=str(DEFAULT_FIXTURE))
    ap.add_argument("--arms", default="A")
    ap.add_argument("--variants", default="0,1,2")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--max-runs", type=int, default=0)
    ap.add_argument("--max-cost-usd", type=float, default=0.0)
    ap.add_argument("--cost-root", default="")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("scenarios", nargs="*")
    args = ap.parse_args()

    fixture_dir = Path(os.path.abspath(os.path.expanduser(args.fixture)))
    if args.probe:
        return probe(fixture_dir)
    if not args.workdir:
        ap.print_help()
        return 2
    work = Path(os.path.abspath(os.path.expanduser(args.workdir)))
    if str(work).startswith(str(LIVE_DIVAN)) or str(work).startswith(os.path.expanduser("~/.claude")):
        raise SystemExit("WORKDIR must be outside live divan and outside ~/.claude")
    work.mkdir(parents=True, exist_ok=True)
    if args.summary:
        return summary(work)
    if args.rescore:
        return rescore(work)

    if not args.model:
        raise SystemExit("--model is required (e.g. Qwen/Qwen4-35B-A3B)")
    pcfg = PROVIDERS[args.provider]
    upstream = args.upstream or pcfg["upstream"]
    key_env = args.api_key_env or pcfg["key_env"]
    key_file = args.api_key_file or pcfg["key_file"]
    api_key = relay.resolve_api_key(key_env, key_file or None)
    if not api_key:
        raise SystemExit(f"STOP: no key found for provider={args.provider} (env={key_env!r}, file={key_file!r}).")

    if not (fixture_dir / ".git").is_dir():
        subprocess.run([sys.executable, str(HERE / "build_synthetic.py"), "--out", str(fixture_dir)], check=True)

    arms_req = [a.strip() for a in args.arms.split(",") if a.strip()]
    variants = [int(v.strip()) for v in args.variants.split(",") if v.strip()]
    names = args.scenarios or list(sc_mod.SCENARIOS)
    cost_root = Path(os.path.abspath(os.path.expanduser(args.cost_root))) if args.cost_root else work

    done = set()
    res_p = work / "results.jsonl"
    if res_p.is_file():
        for line in res_p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                done.add((r["scenario"], r["cond"], r.get("variant", 0), r["run"]))

    srv, port = (None, None)
    if args.provider != "anthropic":
        srv, port = relay.start_relay_thread(upstream, api_key, {"*": args.model}, quiet=True)
    ran = 0
    try:
        for run_idx in range(1, args.runs + 1):
            for name in names:
                valid_arms = [a for a in arms_req if a in sc_mod.SCENARIOS[name]["arms"]]
                for variant in variants:
                    for cond in valid_arms:
                        if (name, cond, variant, run_idx) in done:
                            continue
                        if args.max_runs > 0 and ran >= args.max_runs:
                            print(f"STOP: reached --max-runs {args.max_runs}")
                            return summary(work)
                        if args.max_cost_usd > 0:
                            cur = _spent_usd(cost_root)
                            if cur >= args.max_cost_usd:
                                print(f"STOP: spent ${cur:.2f} >= --max-cost-usd ${args.max_cost_usd:.2f}")
                                return summary(work)
                        _run_one(
                            work,
                            fixture_dir,
                            port,
                            args.provider,
                            args.model,
                            name,
                            cond,
                            variant,
                            run_idx,
                            args.timeout,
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
