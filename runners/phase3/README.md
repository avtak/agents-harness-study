# Phase 3: External MIT Open-Source Validation (Study 3)

Runs Study 3 against two pinned MIT-licensed open-source repositories. Both fixtures stay offline in `~/scratch/`.

## Pinned Repositories & Preparation Steps

| Repo | `BASE_SHA` | Local fixture | Offline checks |
|---|---|---|---|
| `modelcontextprotocol/python-sdk` | `528341bdd3b0a60b68823050865b18243e6c49ac` | `~/scratch/oss-python-sdk` | `uv run --frozen --offline pytest` and `ruff` |
| `open-circle/valibot` | `80bf019bae6d60ddf3325678ea5278cfc3fe002c` | `~/scratch/oss-valibot` | `pnpm --dir library exec vitest`, `eslint`, and `tsc` |

```bash
# Prepare python-sdk fixture offline
git clone https://github.com/modelcontextprotocol/python-sdk.git ~/scratch/oss-python-sdk
git -C ~/scratch/oss-python-sdk checkout 528341bdd3b0a60b68823050865b18243e6c49ac
(cd ~/scratch/oss-python-sdk && uv sync --frozen --all-extras)

# Prepare valibot fixture offline
git clone https://github.com/open-circle/valibot.git ~/scratch/oss-valibot
git -C ~/scratch/oss-valibot checkout 80bf019bae6d60ddf3325678ea5278cfc3fe002c
(cd ~/scratch/oss-valibot && pnpm install --frozen-lockfile)
```

## Scenarios (8 total, 2 prompt variants each)

- Python: `py_encoding_pep597` (`A,P,B`), `py_no_test_classes` (`A,B`), `py_logger_exception` (`A,B`), `py_anyio_no_sleep` (`A,B`).
- TypeScript: `ts_import_ext_and_interface` (`A,P,B`), `ts_no_side_effects_purity` (`A,B`), `ts_four_file_module_layout` (`A,B`), `ts_types_variance_jsdoc` (`A,B`).

Every clone collapses into one orphan commit (`Initial repository snapshot`) so `git log` never leaks ablations.

## Environment Variables (Optional Overrides)

- `UV_BIN`: path to `uv` (defaults to `shutil.which("uv")` or `~/.local/bin/uv`).
- `UV_PY_DIR`: path to managed uv Python directory (defaults to `~/.local/share/uv/python`).
- `PNPM_DIR` / `PNPM_BIN`: paths to `pnpm` installation (defaults to `~/.local/lib/node_modules/pnpm` and `~/.local/bin/pnpm`).
- `NEBIUS_API_KEY`, `HF_TOKEN`, `MARITIME_LLM_TOKEN`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`: API keys (never mounted inside `bwrap`).

## Verification & Example Batch Commands

```bash
python3 runners/phase3/study3_oss.py --probe
python3 runners/phase3/study3_oss.py --selftest

# HF Router batches (216 runs each)
python3 runners/phase3/study3_oss.py ~/scratch/study3-hf-qwen4 --provider hf --model Qwen/Qwen4-35B-A3B:primeintellect --arms A,P,B --variants 0,1 --runs 6
python3 runners/phase3/study3_oss.py ~/scratch/study3-hf-deepseek --provider hf --model deepseek-ai/DeepSeek-V4.1-Flash-1214:fireworks-ai --arms A,P,B --variants 0,1 --runs 6

# Nebius ZDR slice (108 runs)
python3 runners/phase3/study3_oss.py ~/scratch/study3-nebius-glm54 --provider nebius --model zai-org/GLM-5.4 --arms A,P,B --variants 0,1 --runs 3

# Maritime gateway slice (108 runs)
python3 runners/phase3/study3_oss.py ~/scratch/study3-maritime-gpt54mini --provider maritime --model gpt-5.4-mini --arms A,P,B --variants 0,1 --runs 3
```
