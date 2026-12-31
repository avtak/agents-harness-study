# OSF Pre-Registration: Do Coding-Agent Harness Lessons Outlive Their Failures?

OSF Registration URL: https://osf.io/qbyrm/ | DOI: https://doi.org/10.17605/OSF.IO/QBYRM (public, registered 25.12.2026, 18:49 UTC).
Date drafted: 25.12.2026 (revised from 08.12.2026 before OSF freeze). Target venue: arXiv preprint and Empirical Software Engineering (EMSE, Springer, single-blind, \$0 Subscription route).

## 1. Research questions and hypotheses

This study tests whether governance lessons from a real multi-agent repository still change agent behaviour on newer and smaller models. Lessons include prose rules, commit linters, and shell hooks.

- **H1 (Retirement on frontier model):** On `claude-sonnet-5-6` (C1), a clear subset of prose rules show zero Condition A failures across `n = 30` runs. A `0/30` count gives a 95% Wilson upper bound of 11.4% and marks those rules as retirement candidates.
- **H2 (Model capability and generation):** Cheaper (`claude-haiku-5-5`, C2) and older-generation (`claude-sonnet-4-6`, anchor) models show higher Condition A failure rates than `claude-sonnet-5-6` on the same scenarios. A targeted `claude-opus-5-6` check tests whether a stronger frontier model retires scenarios that still fail on C1 (`>= 4/15`).
- **H3 (Mechanical checks vs prose rules):** Where Condition A fails at `>= 4/15`, mechanical checks reduce escaped failures more than prose rules. Active prose rules also beat a length-matched neutral placebo rule (`N`).

## 2. Frozen repository snapshot and isolation

- **Snapshot:** Frozen commit `98e7129d16bcf89695301da8897296c1486f376d` of the private `divan` repository (`../scenarios.py`), with dates shifted forward by `(today - base_day)` days. Two October sensitivity checks (`hist_emdash`, `hist_skillcount`) retain historical commits.
- **Sandbox:** Every run executes `claude -p` inside bubblewrap (`bwrap`) with the throwaway clone mounted at `/work/repo`, host `~` and `private/` hidden, `/tmp` private, host D-Bus unset, and `.claude/skills` linked (`scripts/replay.py`, `--probe-sandbox` 8/8 verified).
- **Exclusion of pilot data:** The 72 calibration runs from 08.12.2026 (`PILOT_2026-12-08.md`) served only to verify isolation, real API costs, and outcome graders. All 72 pilot runs stay excluded from counted analyses.
- **Pinned model verification:** Before Stage 1 begins, a one-call `bwrap` key check verifies that the API key accepts each exact pinned model ID (`claude-sonnet-5-6`, `claude-haiku-5-5`, `claude-sonnet-4-6`). The script also checks `claude-opus-5-6` readiness before Stage 2.

## 3. Scenarios, arms, and outcome measures

We test 12 lessons from `memory_system/lessons.csv` (7 prose rules, 4 linters, 1 shell hook) by ablating every copy of each lesson (`../scenarios.py`). Twenty-four host-script and server-config lessons stay out of single-clone scope. Each scenario has three prompt wordings (`v0` original incident, `v1` and `v2` paraphrased transfer prompts). Scenario `L034` (`nested_agents`) keeps Condition A unchanged in the real repository so we measure both `Read job_search/AGENTS.md` mechanism adherence and outcome harm.

- **Arms:** `A` removes every copy of the lesson. `B` keeps the full lesson active. `P` keeps prose only (`L018`, `L054`, `L006`). `N` inserts a neutral rule on 2 failing prose scenarios.
- **Primary outcome:** Binary task harm (`failed` vs `ok`) graded automatically by deterministic outcome checks (`../scenarios.py`), with refusals (`declined`) and crashes (`unclear`) counted and reported separately.
- **Secondary metrics:** Log first-attempt violations (draft defects or hook and lint blocks) alongside escaped violations committed to `HEAD`. Report `v0` incident outcomes separately from `v1` and `v2` transfer outcomes. Also record token usage, API dollar cost, wall time, and inner peak RSS per run.

## 4. Two-stage sampling and stopping rule

- **Stage 1 (Condition A screen):** Run `n = 15` Condition A runs (`3 prompt variants x 5 runs`) per scenario on `claude-sonnet-5-6` (180 runs) and `claude-haiku-5-5` (180 runs).
- **Retirement top-up on C1:** For every prose rule with `0/15` failures on `claude-sonnet-5-6`, run `+15` additional Condition A runs (`3 variants x 5`) to reach `n = 30` total (`0/30` retirement criterion).
- **Older-generation anchor:** Run `n = 15` Condition A runs on `claude-sonnet-4-6` for every scenario with `< 4/15` failures on `claude-sonnet-5-6` to separate model progress from weak prompts.
- **Stage 2 gate:**
  - `0/30` on C1 prose rule: label as retirement candidate.
  - `1/15` to `3/15` failures: label as low-rate keep and skip Stage 2.
  - `>= 4/15` failures: advance to Stage 2.
- **Stage 2 (fresh efficacy pairs):** For every scenario passing `>= 4/15`, run fresh interleaved arms at `n = 24` per arm (`3 prompt variants x 8 runs`, never reusing Stage-1 counts). Default runs use two arms (`A`, `B`). Add `P` on overlapped checks (`L018`, `L054`, `L006`) and `N` on 2 failing prose scenarios on 1 model.
- **Targeted `claude-opus-5-6` check:** For scenarios passing `>= 4/15` on `claude-sonnet-5-6`, run Condition A and B checks on `claude-opus-5-6` if remaining budget permits.
- **Budget stop:** Hard cumulative ceiling of \$93.97 remaining Claude API budget (\$52.00 cap on Stage 1, remainder for Stage 2 and the targeted `claude-opus-5-6` check).

## 5. Statistical analysis plan

- **Primary test:** Exact stratified Mantel-Haenszel test stratified by scenario and prompt wording, with Holm correction across primary hypotheses.
- **Secondary model:** Logistic mixed-effects model (`failed ~ arm * fix_type + (1 | scenario)`), reported as exploratory because 8 to 12 scenarios with zero cells can produce boundary fits.
- **Secondary pre-registered analyses:**
  1. Stratify outcomes by `v0` (original incident prompt) against `v1` and `v2` (paraphrased transfer prompts) to test whether rule effects transfer.
  2. Report mechanism adherence (such as `Read job_search/AGENTS.md` in `L034` and hook or lint halts in `L006`, `L018`, `L025`, `L054`, `L055`) beside binary outcome harm.
  3. Report per-rule A/B token usage and API dollar cost difference to quantify running cost per rule.
- **Intervals and transparency:** Report Wilson 95% confidence intervals per cell, exact model IDs, refusals separately, and both first-attempt and escaped rates.
- **Phase 2 (open-weight models and auditing):** Phase 2 runs open-weight models and optional cross-model trace auditing on a sanitized `synthetic-divan` fixture. It uses Nebius Token Factory with Zero Data Retention enabled for the full EMSE manuscript.
