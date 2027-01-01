# Phase 2: `synthetic-divan` and Open-Weight / Cross-Family Runners

Zero-PII benchmark runners for Study 2 (`synthetic-divan`), Experiment 2A + C1, Upgrade 2 (`minimal_loop.py`), Upgrade 3 (`run_bloat.py`), and Experiment 2B trace auditing (`run_audit_exp2b.py`).

## Files

| File | Purpose |
|---|---|
| `build_synthetic.py` | Builds and verifies the standalone zero-PII `synthetic-divan` Git repo (optional `BANNED_PII_FILE` plaintext check; no embedded tokens or hashes) |
| `synthetic_scenarios.py` | Ablations, setup hooks, and deterministic graders for all 12 synthetic scenarios |
| `nebius_relay.py` | Localhost Anthropic-to-OpenAI relay supporting HF Router, Nebius ZDR, Meta, Gemini, and Maritime gateways |
| `run_phase2.py` | `bwrap` runner executing Claude Code CLI against `synthetic-divan` via the localhost relay |
| `minimal_loop.py` | Minimal native tool-calling loop inside `bwrap` (Upgrade 2 harness check) |
| `bloat_distractors.py` | 40 non-colliding `AGENTS.md` bullets and lint checks (Upgrade 3) |
| `run_bloat.py` | Interleaved `D0`, `D20`, `D40` rule-bloat runner (Upgrade 3 + C3a) |
| `run_audit_exp2b.py` | Cross-model trace auditing benchmark (`--mode clean|unredacted|buggy_strip`, `--max-tokens`, `--dry-run-manifest`) |

## Environment Variables

- `CLAUDE_BIN`: path to Claude Code CLI binary (falls back to `shutil.which("claude")`, then `~/.local/bin/claude`).
- `HF_TOKEN`, `NEBIUS_API_KEY`, `MARITIME_LLM_TOKEN`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`: API keys (kept strictly outside `bwrap`).
- `BANNED_PII_FILE`: optional newline-separated file of local plaintext tokens to check in `build_synthetic.py --verify`.

## Offline Verification & Bundle Replay

```bash
python3 runners/phase2/build_synthetic.py --out ~/scratch/synthetic-divan --verify
python3 runners/phase2/nebius_relay.py --selftest
python3 runners/phase2/synthetic_scenarios.py --selftest
python3 runners/phase2/run_phase2.py --probe
python3 runners/phase2/run_audit_exp2b.py --selftest
python3 runners/phase2/run_audit_exp2b.py --manifest data/exp2b/exp2b_manifest.jsonl --dry-run-manifest --mode clean
```

## Example Benchmark Commands

```bash
# Exp 2A (HF Router; repeat for deepseek-ai/DeepSeek-V4.1-Flash-1214:fireworks-ai and zai-org/GLM-5.3-Flash:fireworks-ai)
python3 runners/phase2/run_phase2.py ~/scratch/exp2a-qwen4 \
  --provider hf --model Qwen/Qwen4-35B-A3B:primeintellect --arms A,P,B --variants 0,1,2 --runs 5

# Upgrade 2 (minimal loop) and Upgrade 3 (rule bloat)
python3 runners/phase2/minimal_loop.py ~/scratch/upgrade2-qwen4 --provider hf --model Qwen/Qwen4-35B-A3B:primeintellect --variants 0,1,2 --runs 3
python3 runners/phase2/run_bloat.py ~/scratch/upgrade3-qwen4 --provider hf --model Qwen/Qwen4-35B-A3B:primeintellect --doses 0,20,40 --runs 3

# Exp 2B four evaluated configurations against bundled data/
python3 runners/phase2/run_audit_exp2b.py ~/scratch/exp2b-v1  --provider hf --mode unredacted  --max-tokens 1200 --manifest data/exp2b/exp2b_manifest.jsonl
python3 runners/phase2/run_audit_exp2b.py ~/scratch/exp2b-v2  --provider hf --mode buggy_strip --max-tokens 4096 --manifest data/exp2b/exp2b_manifest.jsonl
python3 runners/phase2/run_audit_exp2b.py ~/scratch/exp2b-v3u --provider hf --mode unredacted  --max-tokens 4096 --manifest data/exp2b/exp2b_manifest.jsonl
python3 runners/phase2/run_audit_exp2b.py ~/scratch/exp2b-v3c --provider hf --mode clean       --max-tokens 4096 --manifest data/exp2b/exp2b_manifest.jsonl
```
