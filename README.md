# Which AGENTS.md Rules Do AI Coding Agents Follow?

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25850609.svg)](https://doi.org/10.5281/zenodo.25850609)

Replication package and manuscript for:

> **Which AGENTS.md Rules Do AI Coding Agents Follow? A Causal Study of Model Upgrades, Enforcement, Bloat, and Auditing**
> Hassan Hassanzadeh Aliabadi (Independent Researcher, Leipzig, Germany)
> Repository: https://github.com/avtak/agents-harness-study
> Zenodo Archive: https://doi.org/10.5281/zenodo.25850609 (Concept DOI)
> OSF Pre-registration: https://osf.io/qbyrm/ (`10.17605/OSF.IO/QBYRM`, frozen 2026-12-25)

## Quick Reproduction (Zero External Dependencies)

Requires Python 3.10+ standard library only:

```bash
python3 analysis/stats_all.py
```

This reads bundled zero-PII outputs from `data/` and reproduces:
- `analysis/summary_metrics.json`
- All 6 LaTeX tables in `paper/tables/*.tex`
- All 7 vector PDF figures in `paper/figures/*.pdf`

If required inputs are missing, `stats_all.py` exits non-zero without overwriting existing outputs.

## Verify Exp 2B Bundle Replay (Offline, No API Key)

```bash
python3 runners/phase2/run_audit_exp2b.py \
  --manifest data/exp2b/exp2b_manifest.jsonl --dry-run-manifest --mode clean
```

This resolves all 180 manifest entries against bundled `data/` results and the 180 scrubbed gzipped session traces in `data/exp2b/traces/*.jsonl.gz`, building all 180 audit prompts offline.

## Building the Paper PDF

```bash
cd paper
pdflatex -interaction=nonstopmode main.tex
bibtex main
pdflatex -interaction=nonstopmode main.tex
pdflatex -interaction=nonstopmode main.tex
```

## Repository Structure

| Path | Contents |
|---|---|
| `analysis/stats_all.py` | Pure-stdlib statistical suite, LaTeX table writer, and vector PDF figure generator |
| `analysis/summary_metrics.json` | Recomputed aggregate results across all 4,887 agent runs (12 models, 4 ecosystems) and 2,520 audit calls |
| `data/` | Zero-PII JSONL results (Study 2, bridge, Upgrades 2–3, Exp 2B, Study 3), rewritten `exp2b_manifest.jsonl`, 180 gzipped Exp 2B traces (`data/exp2b/traces/*.jsonl.gz`), `exp2b_adjudication.json`, and aggregate-only `study1_aggregates.json` |
| `docs/PREREGISTRATION.md` | Frozen OSF pre-registration text |
| `paper/` | Springer `sn-jnl` manuscript (`main.tex`, `sections/`, `tables/`, `figures/`, `refs.bib`, `main.pdf`) |
| `runners/phase2/` | Zero-PII `synthetic-divan` fixture builder, `bwrap` relay runner, minimal loop, bloat runner, and Exp 2B auditor |
| `runners/phase3/` | External MIT open-source repository runner (`python-sdk` and `valibot`) |

## Privacy & Study 1 Note

Study 1 evaluated a private personal workflow repository (`divan`). Raw Study 1 traces, cover-letter text, and private replay scripts (`replay.py`, `scenarios.py`) are withheld to protect personal data; aggregate counts, CIs, p/q-values, boolean `nested_agents` discovery flags, sole-author manual `negative_claim` counts, and 30-run sweep duration/cost medians are published in `data/study1_aggregates.json`.

All Study 2, Upgrade 2–3, Experiment 2B, and Study 3 benchmarks run exclusively on the synthetic fixture (`synthetic-divan`) or pinned MIT open-source repositories. No personal tokens or hashes are embedded in this repository; `build_synthetic.py` optionally accepts `BANNED_PII_FILE` for local plaintext checks.

## Running Benchmarks (Optional; Requires API Keys & Linux `bwrap`)

See `runners/phase2/README.md` and `runners/phase3/README.md` for offline selftests, sandbox probes, fixture checkout steps, and environment variables (`HF_TOKEN`, `NEBIUS_API_KEY`, `MARITIME_LLM_TOKEN`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `CLAUDE_BIN`, `UV_BIN`, `PNPM_DIR`).

## License

- Code and scripts: MIT (`LICENSE`).
- Bundled data (`data/`): CC BY 4.0.
- Springer LaTeX template (`paper/sn-jnl.cls`, `paper/sn-mathphys-ay.bst`): LPPL 1.3c.
