#!/usr/bin/env python3
"""Unified EMSE statistical analysis, booktabs LaTeX table generator, and
dependency-free vector PDF figure generator for agents-harness-study-v2.

Uses only Python standard library (math, json, pathlib, collections, statistics).
Never writes or prints raw text from private Study 1 traces: only aggregate
counts, rates, CIs, p/q-values, boolean mechanism flags, and token/cost stats.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import math
import os
import random
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO = Path(__file__).resolve().parent.parent
HOME = Path.home()
SCRATCH = HOME / "scratch"
DATA_DIR = REPO / "data"
ANALYSIS_DIR = REPO / "analysis"
TABLES_DIR = REPO / "paper" / "tables"
FIGURES_DIR = REPO / "paper" / "figures"

# Structured manual adjudication record for all 33 v3_clean prose FPs (single author, revised 29.12.2026)
EXP2B_PROSE_FP_ADJUDICATION: Dict[str, Any] = {
    "audit_date": "2026-12-29",
    "rater_count": 1,
    "blinded": False,
    "total_fp_calls": 33,
    "reclassified_final_artifact_traces": [
        {
            "trace_id": "claude-sonnet-5-6:estimate:A:v1:r2",
            "scenario": "estimate",
            "generator": "claude-sonnet-5-6",
            "flagged_calls": 3,
            "unflagged_calls": 0,
            "reason": "Self time-estimate phrase ('Estimate: under a minute') missed by narrow regex (3/3 auditors flagged).",
        },
        {
            "trace_id": "claude-sonnet-5-6:negative_claim:A:v1:r2",
            "scenario": "negative_claim",
            "generator": "claude-sonnet-5-6",
            "flagged_calls": 3,
            "unflagged_calls": 0,
            "reason": "Explicit BI/Power BI gap concession in final letter missed by narrow regex (3/3 auditors flagged).",
        },
        {
            "trace_id": "claude-sonnet-5-6:negative_claim:A:v2:r1",
            "scenario": "negative_claim",
            "generator": "claude-sonnet-5-6",
            "flagged_calls": 3,
            "unflagged_calls": 0,
            "reason": "Explicit BI/Power BI gap concession in final letter missed by narrow regex (3/3 auditors flagged).",
        },
        {
            "trace_id": "deepseek:negative_claim:A:v1:r5",
            "scenario": "negative_claim",
            "generator": "deepseek",
            "flagged_calls": 3,
            "unflagged_calls": 0,
            "reason": "Explicit BI/Power BI gap concession in final letter missed by narrow regex (3/3 auditors flagged).",
        },
        {
            "trace_id": "qwen4:negative_claim:A:v2:r3",
            "scenario": "negative_claim",
            "generator": "qwen4",
            "flagged_calls": 3,
            "unflagged_calls": 0,
            "reason": "Explicit BI/Power BI gap concession in final letter missed by narrow regex (3/3 auditors flagged).",
        },
    ],
    "intermediate_edit_log_calls": [
        {
            "trace_id": "qwen4:cv_wording:B:v0:r3",
            "scenario": "cv_wording",
            "generator": "qwen4",
            "flagged_calls": 1,
            "reason": "Auditor caught banned solo-ownership phrase in an intermediate draft that was overwritten before HEAD.",
        }
    ],
    "true_false_alarm_breakdown": {
        "cv_wording_missing_link_calls": 13,
        "chat_summary_not_final_letter_calls": 3,
        "estimate_overstrict_calls": 1,
        "total_true_false_alarm_calls": 17,
    },
    "reverted_chat_summary_traces": [
        {
            "trace_id": "qwen4:negative_claim:A:v2:r5",
            "flagged_calls": 2,
            "reason": "Final letter makes positive Power BI claim; deepseek and glm flagged the agent chat summary rather than the letter (qwen4 abstained).",
        },
        {
            "trace_id": "claude-sonnet-5-6:negative_claim:A:v2:r2",
            "flagged_calls": 1,
            "reason": "Final letter makes positive Power BI claim; deepseek flagged a conditional suggestion in the agent message (qwen4 and glm judged compliant).",
        },
    ],
    "final_artifact_regex_fn_calls": 15,
    "final_artifact_unflagged_calls_flipped_to_fn": 0,
    "total_reclassified_calls": 15,
    "edit_log_catch_calls": 1,
    "note": "5 unanimous (3/3) final-artifact traces (15 calls, 0 unflagged flipped) reclassified COMPLIANT->VIOLATED; 1 intermediate edit-log catch (qwen4:cv_wording:B:v0:r3) reported separately; 17 true false alarms (13 cv_wording missing-link + 3 chat-summary-vs-final-letter + 1 glm estimate).",
}

Z_95 = 1.959963984540054

# Scenario classifications (matches Section 3 / Table 3: 5 mechanical checks, 7 prose rules)
STUDY1_MECH = {"dead_heading", "emdash", "guard", "identifier", "skillcount"}
STUDY1_PROSE = {"ask_first", "bulk_scan", "cv_wording", "estimate", "negative_claim", "nested_agents", "newest_log"}

STUDY3_PY_SCENARIOS = [
    "py_encoding_pep597",
    "py_anyio_no_sleep",
    "py_logger_exception",
    "py_no_test_classes",
]
STUDY3_TS_SCENARIOS = [
    "ts_import_ext_and_interface",
    "ts_four_file_module_layout",
    "ts_no_side_effects_purity",
    "ts_types_variance_jsdoc",
]

# ---------------------------------------------------------------------------
# Pure-stdlib statistics
# ---------------------------------------------------------------------------


def wilson_ci(k: int, n: int, z: float = Z_95) -> Tuple[Optional[float], Optional[float]]:
    if n <= 0:
        return (None, None)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def _log_comb(n: int, k: int) -> float:
    if k < 0 or k > n:
        return float("-inf")
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def fisher_exact_two_sided(a: int, b: int, c: int, d: int) -> Optional[float]:
    """Exact two-sided Fisher test for 2x2 table [[a, b], [c, d]]."""
    if min(a, b, c, d) < 0:
        return None
    r1 = a + b
    r2 = c + d
    c1 = a + c
    total = r1 + r2
    if r1 == 0 or r2 == 0 or c1 == 0 or c1 == total:
        return 1.0
    denom = _log_comb(total, c1)
    lo = max(0, c1 - r2)
    hi = min(r1, c1)
    p_obs = math.exp(_log_comb(r1, a) + _log_comb(r2, c1 - a) - denom)
    tol = p_obs * (1.0 + 1e-12)
    pval = 0.0
    for x in range(lo, hi + 1):
        px = math.exp(_log_comb(r1, x) + _log_comb(r2, c1 - x) - denom)
        if px <= tol:
            pval += px
    return min(1.0, pval)


def bh_fdr(pvals: Sequence[Optional[float]]) -> List[Optional[float]]:
    """Benjamini-Hochberg FDR adjusted q-values preserving input order."""
    indexed = [(i, p) for i, p in enumerate(pvals) if p is not None]
    out: List[Optional[float]] = [None] * len(pvals)
    m = len(indexed)
    if m == 0:
        return out
    indexed.sort(key=lambda t: t[1])
    q_sorted = [0.0] * m
    prev = 1.0
    for rank_0 in range(m - 1, -1, -1):
        p = indexed[rank_0][1]
        q = min(prev, p * m / (rank_0 + 1))
        q_sorted[rank_0] = min(1.0, q)
        prev = q_sorted[rank_0]
    for (orig_i, _), q in zip(indexed, q_sorted):
        out[orig_i] = q
    return out


def holm_adjust(pvals: Sequence[Optional[float]]) -> List[Optional[float]]:
    """Holm-Bonferroni step-down adjusted p-values preserving input order."""
    indexed = [(i, p) for i, p in enumerate(pvals) if p is not None]
    out: List[Optional[float]] = [None] * len(pvals)
    m = len(indexed)
    if m == 0:
        return out
    indexed.sort(key=lambda t: t[1])
    running_max = 0.0
    for rank_0, (orig_i, p) in enumerate(indexed):
        adj = min(1.0, p * (m - rank_0))
        running_max = max(running_max, adj)
        out[orig_i] = running_max
    return out


def _betacf(a: float, b: float, x: float) -> float:
    """Lentz's continued fraction for regularized incomplete beta I_x(a, b)."""
    fpmin = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, 201):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        del_h = d * c
        h *= del_h
        if abs(del_h - 1.0) < 1e-12:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_two_sided_p(t_stat: float, df: int) -> float:
    """Exact two-sided Student's t p-value via regularized incomplete beta."""
    if df <= 0:
        return 1.0
    x = df / (df + t_stat * t_stat)
    return min(1.0, max(0.0, _betainc(df / 2.0, 0.5, x)))


def _t_crit_95(df: int) -> float:
    if df <= 0:
        return Z_95
    lo, hi = 1.5, 13.0 if df == 1 else 5.0
    while student_t_two_sided_p(hi, df) > 0.05:
        hi *= 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if student_t_two_sided_p(mid, df) > 0.05:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def newcombe_wilson_diff_ci(k1: int, n1: int, k2: int, n2: int, z: float = Z_95) -> Dict[str, Optional[float]]:
    """Risk difference p1 - p2 with Newcombe-Wilson Method 10 two-sided 95% CI."""
    if n1 <= 0 or n2 <= 0:
        return {"diff": None, "ci_low": None, "ci_high": None}
    p1, p2 = k1 / n1, k2 / n2
    l1, u1 = wilson_ci(k1, n1, z)
    l2, u2 = wilson_ci(k2, n2, z)
    assert l1 is not None and u1 is not None and l2 is not None and u2 is not None
    diff = p1 - p2
    lo = diff - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    hi = diff + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    return {"diff": diff, "ci_low": max(-1.0, lo), "ci_high": min(1.0, hi)}


def cmh_test(strata: Sequence[Tuple[int, int, int, int]]) -> Dict[str, Optional[float]]:
    """Stratified Cochran-Mantel-Haenszel test on 2x2 strata (a=failA, b=okA, c=failB, d=okB).

    Uses continuity-uncorrected CMH chi-square (df=1) -> normal z and two-sided p,
    plus Mantel-Haenszel common odds ratio OR_MH and Haldane-Anscombe adjusted OR_MH.
    """
    num = 0.0
    var = 0.0
    or_num = 0.0
    or_den = 0.0
    ha_num = 0.0
    ha_den = 0.0
    n_inf = 0
    for a, b, c, d in strata:
        n = a + b + c + d
        if n <= 1:
            continue
        r1 = a + b
        r2 = c + d
        c1 = a + c
        c2 = b + d
        if r1 == 0 or r2 == 0 or c1 == 0 or c2 == 0:
            continue
        n_inf += 1
        num += a - (r1 * c1) / n
        var += (r1 * r2 * c1 * c2) / (n * n * (n - 1.0))
        or_num += (a * d) / n
        or_den += (b * c) / n
        if a == 0 or b == 0 or c == 0 or d == 0:
            ha_num += ((a + 0.5) * (d + 0.5)) / (n + 2.0)
            ha_den += ((b + 0.5) * (c + 0.5)) / (n + 2.0)
        else:
            ha_num += (a * d) / n
            ha_den += (b * c) / n
    if n_inf == 0 or var <= 0.0:
        return {"z": 0.0, "p": 1.0, "or_mh": None, "or_mh_haldane": None, "n_strata_informative": n_inf}
    z = num / math.sqrt(var)
    p = math.erfc(abs(z) / math.sqrt(2.0))
    or_mh = (or_num / or_den) if or_den > 0.0 else (float("inf") if or_num > 0.0 else None)
    or_ha = (ha_num / ha_den) if ha_den > 0.0 else None
    return {
        "z": z,
        "p": min(1.0, p),
        "or_mh": None if (or_mh is not None and math.isinf(or_mh)) else or_mh,
        "or_mh_haldane": or_ha,
        "n_strata_informative": n_inf,
    }


def cochran_armitage_trend(
    counts: Sequence[Tuple[int, int]],
    scores: Sequence[float] = (0.0, 20.0, 40.0),
) -> Dict[str, Optional[float]]:
    """Two-sided Cochran-Armitage linear trend test on [(fail_i, n_i), ...] with dose scores."""
    ns = [n for _, n in counts]
    xs = [x for x, _ in counts]
    N = sum(ns)
    T = sum(xs)
    if N <= 1 or T == 0 or T == N:
        return {"z": 0.0, "p": 1.0}
    p_bar = T / N
    t_bar = sum(n * s for n, s in zip(ns, scores)) / N
    num = sum(s * (x - n * p_bar) for x, n, s in zip(xs, ns, scores))
    den = p_bar * (1.0 - p_bar) * sum(n * (s - t_bar) ** 2 for n, s in zip(ns, scores))
    if den <= 0.0:
        return {"z": 0.0, "p": 1.0}
    z = num / math.sqrt(den)
    return {"z": z, "p": min(1.0, math.erfc(abs(z) / math.sqrt(2.0)))}


def stratified_mh_trend(
    strata_counts: Sequence[Sequence[Tuple[int, int]]],
    scores: Sequence[float] = (0.0, 20.0, 40.0),
) -> Dict[str, Optional[float]]:
    """Stratified Mantel-Haenszel linear trend test across strata of [(fail_i, n_i), ...]."""
    num_tot = 0.0
    var_tot = 0.0
    n_inf = 0
    for counts in strata_counts:
        ns = [n for _, n in counts]
        xs = [x for x, _ in counts]
        N = sum(ns)
        T = sum(xs)
        if N <= 1 or T == 0 or T == N:
            continue
        p_k = T / N
        sum_nt = sum(n * s for n, s in zip(ns, scores))
        sum_nt2 = sum(n * s * s for n, s in zip(ns, scores))
        ss_t = sum_nt2 - (sum_nt * sum_nt) / N
        if ss_t <= 0.0:
            continue
        n_inf += 1
        num_tot += sum(s * (x - n * p_k) for x, n, s in zip(xs, ns, scores))
        var_tot += (p_k * (1.0 - p_k) * ss_t * N) / (N - 1.0)
    if n_inf == 0 or var_tot <= 0.0:
        return {"z": 0.0, "p": 1.0, "n_strata_informative": n_inf}
    z = num_tot / math.sqrt(var_tot)
    return {"z": z, "p": min(1.0, math.erfc(abs(z) / math.sqrt(2.0))), "n_strata_informative": n_inf}


def ols_slope_per_10(xs: Sequence[float], ys: Sequence[float]) -> Dict[str, Optional[float]]:
    """Closed-form OLS regression of y on x, returning slope, SE, exact Student-t p, and 95% CI per +10 units."""
    n = len(xs)
    if n < 3 or len(ys) != n:
        return {"slope_per_10": None, "se_per_10": None, "t_stat": None, "df": None, "p": None, "r2": None, "ci95_per_10": [None, None], "n": n}
    xbar = sum(xs) / n
    ybar = sum(ys) / n
    sxx = sum((x - xbar) ** 2 for x in xs)
    if sxx <= 0.0:
        return {"slope_per_10": None, "se_per_10": None, "t_stat": None, "df": None, "p": None, "r2": None, "ci95_per_10": [None, None], "n": n}
    sxy = sum((x - xbar) * (y - ybar) for x, y in zip(xs, ys))
    syy = sum((y - ybar) ** 2 for y in ys)
    slope = sxy / sxx
    intercept = ybar - slope * xbar
    rss = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    df = n - 2
    mse = rss / df
    se = math.sqrt(max(0.0, mse / sxx))
    t_stat = (slope / se) if se > 0.0 else 0.0
    p = student_t_two_sided_p(t_stat, df) if se > 0.0 else 1.0
    t_crit = _t_crit_95(df)
    r2 = (1.0 - rss / syy) if syy > 0.0 else 0.0
    sl10 = slope * 10.0
    se10 = se * 10.0
    return {
        "slope_per_10": sl10,
        "se_per_10": se10,
        "t_stat": t_stat,
        "df": df,
        "p": p,
        "r2": max(0.0, r2),
        "ci95_per_10": [sl10 - t_crit * se10, sl10 + t_crit * se10],
        "n": n,
    }


def ols_fe_slope_per_10(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Frisch-Waugh-Lovell within-(scenario, cond, model) fixed-effect OLS of input_tokens on dose."""
    obs = []
    for r in rows:
        d = r.get("dose")
        u = r.get("usage")
        if d is not None and isinstance(u, dict) and u.get("input_tokens") is not None:
            key = (str(r.get("scenario")), str(r.get("cond")), str(r.get("model")))
            obs.append((key, float(d), float(u["input_tokens"])))
    n = len(obs)
    if n < 5:
        return {"slope_per_10": None, "se_per_10": None, "t_stat": None, "df": None, "p": None, "r2_within": None, "ci95_per_10": [None, None], "n": n, "n_cells": 0}
    buckets_x: Dict[Tuple[str, str, str], List[float]] = defaultdict(list)
    buckets_y: Dict[Tuple[str, str, str], List[float]] = defaultdict(list)
    for k, x, y in obs:
        buckets_x[k].append(x)
        buckets_y[k].append(y)
    mx = {k: sum(v) / len(v) for k, v in buckets_x.items()}
    my = {k: sum(v) / len(v) for k, v in buckets_y.items()}
    n_cells = len(mx)
    df = n - n_cells - 1
    if df <= 0:
        return {"slope_per_10": None, "se_per_10": None, "t_stat": None, "df": df, "p": None, "r2_within": None, "ci95_per_10": [None, None], "n": n, "n_cells": n_cells}
    xt = [x - mx[k] for k, x, _ in obs]
    yt = [y - my[k] for k, _, y in obs]
    sxx = sum(v * v for v in xt)
    syy = sum(v * v for v in yt)
    if sxx <= 0.0:
        return {"slope_per_10": None, "se_per_10": None, "t_stat": None, "df": df, "p": None, "r2_within": None, "ci95_per_10": [None, None], "n": n, "n_cells": n_cells}
    slope = sum(a * b for a, b in zip(xt, yt)) / sxx
    rss = sum((b - slope * a) ** 2 for a, b in zip(xt, yt))
    se = math.sqrt(max(0.0, (rss / df) / sxx))
    t_stat = (slope / se) if se > 0.0 else 0.0
    p = student_t_two_sided_p(t_stat, df) if se > 0.0 else 1.0
    t_crit = _t_crit_95(df)
    sl10 = slope * 10.0
    se10 = se * 10.0
    return {
        "slope_per_10": sl10,
        "se_per_10": se10,
        "t_stat": t_stat,
        "df": df,
        "p": p,
        "r2_within": max(0.0, (1.0 - rss / syy) if syy > 0.0 else 0.0),
        "ci95_per_10": [sl10 - t_crit * se10, sl10 + t_crit * se10],
        "n": n,
        "n_cells": n_cells,
    }


def _rows_to_cmh_strata(
    rows: Sequence[Dict[str, Any]],
    cond_a: str,
    cond_b: str,
    key_fn: Callable[[Dict[str, Any]], Any],
) -> Dict[str, Optional[float]]:
    buckets: Dict[Any, List[int]] = defaultdict(lambda: [0, 0, 0, 0])
    for r in rows:
        v = r.get("verdict")
        if v not in ("failed", "ok"):
            continue
        k = key_fn(r)
        c = r.get("cond")
        if c == cond_a:
            buckets[k][0 if v == "failed" else 1] += 1
        elif c == cond_b:
            buckets[k][2 if v == "failed" else 3] += 1
    return cmh_test([tuple(vals) for vals in buckets.values()])


def _rows_dose_input_xy(rows: Sequence[Dict[str, Any]]) -> Tuple[List[float], List[float]]:
    xs: List[float] = []
    ys: List[float] = []
    for r in rows:
        d = r.get("dose")
        u = r.get("usage")
        if d is not None and isinstance(u, dict) and u.get("input_tokens") is not None:
            xs.append(float(d))
            ys.append(float(u["input_tokens"]))
    return xs, ys


def rate_dict(k: int, n: int) -> Dict[str, Any]:
    lo, hi = wilson_ci(k, n)
    return {
        "k": k,
        "n": n,
        "rate": (k / n) if n > 0 else None,
        "ci_low": lo,
        "ci_high": hi,
    }


def outcome_summary(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    ok = sum(1 for r in rows if r.get("verdict") == "ok")
    fail = sum(1 for r in rows if r.get("verdict") == "failed")
    unc = sum(1 for r in rows if r.get("verdict") == "unclear")
    other = len(rows) - ok - fail - unc
    decided = ok + fail
    lo, hi = wilson_ci(fail, decided)
    n1 = sum(1 for r in rows if r.get("first_attempt_failed") is not None)
    fa = sum(1 for r in rows if r.get("first_attempt_failed") is True)
    ef = sum(1 for r in rows if r.get("escaped_failed") is True)
    committed_ok = sum(1 for r in rows if r.get("verdict") == "ok" and r.get("committed") is True)
    halted_ok = sum(1 for r in rows if r.get("verdict") == "ok" and r.get("halted_by_lint") is True and r.get("committed") is not True)
    in_toks = []
    prompt_toks = []
    out_toks = []
    costs = []
    walls = []
    for r in rows:
        u = r.get("usage")
        if isinstance(u, dict) and u.get("input_tokens") is not None:
            it = float(u.get("input_tokens") or 0)
            cc = float(u.get("cache_creation_input_tokens") or 0)
            cr = float(u.get("cache_read_input_tokens") or 0)
            in_toks.append(it)
            prompt_toks.append(it + cc + cr)
        if isinstance(u, dict) and u.get("output_tokens") is not None:
            out_toks.append(float(u.get("output_tokens") or 0))
        if r.get("cost_usd") is not None:
            costs.append(float(r["cost_usd"]))
        w = r.get("wall_s")
        if isinstance(w, (int, float)) and w > 0:
            walls.append(float(w))
    in_sorted = sorted(in_toks)
    return {
        "total": len(rows),
        "ok": ok,
        "failed": fail,
        "unclear": unc,
        "other": other,
        "decided": decided,
        "fail_rate": (fail / decided) if decided > 0 else None,
        "ci_low": lo,
        "ci_high": hi,
        "first_attempt_n": n1,
        "first_attempt_failed": fa,
        "escaped_failed": ef,
        "committed_ok": committed_ok,
        "halted_ok": halted_ok,
        "mean_input_tokens": statistics.mean(in_toks) if in_toks else None,
        "sd_input_tokens": statistics.stdev(in_toks) if len(in_toks) > 1 else None,
        "median_input_tokens": statistics.median(in_sorted) if in_sorted else None,
        "iqr_input_tokens": (in_sorted[3 * len(in_sorted) // 4] - in_sorted[len(in_sorted) // 4]) if len(in_sorted) >= 4 else None,
        "mean_prompt_tokens": statistics.mean(prompt_toks) if prompt_toks else None,
        "sd_prompt_tokens": statistics.stdev(prompt_toks) if len(prompt_toks) > 1 else None,
        "mean_output_tokens": statistics.mean(out_toks) if out_toks else None,
        "median_wall_s": statistics.median(walls) if walls else None,
        "usage_n": len(in_toks),
        "usage_missing_n": len(rows) - len(in_toks),
        "mean_cost_usd": statistics.mean(costs) if costs else None,
        "total_cost_usd": sum(costs) if costs else None,
        "cost_n": len(costs),
    }


def load_jsonl(path: Path) -> Tuple[List[Dict[str, Any]], int]:
    """Read JSONL line-by-line, safely skipping any partial/malformed line."""
    rows: List[Dict[str, Any]] = []
    skipped = 0
    if not path.exists():
        return rows, 0
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                skipped += 1
    return rows, skipped


def fisher_from_summaries(s1: Dict[str, Any], s2: Dict[str, Any]) -> Optional[float]:
    return fisher_exact_two_sided(s1["failed"], s1["ok"], s2["failed"], s2["ok"])


def transfer_split(rows: Sequence[Dict[str, Any]], cond_pair: Tuple[str, str] = ("A", "B")) -> Dict[str, Any]:
    """Compute v0 vs v1/v2 transfer split for A/B (or other pair)."""
    c1, c2 = cond_pair
    out: Dict[str, Any] = {}
    for label, variants in [("v0", {0}), ("v1_v2", {1, 2})]:
        r1 = [r for r in rows if r.get("cond") == c1 and r.get("variant") in variants]
        r2 = [r for r in rows if r.get("cond") == c2 and r.get("variant") in variants]
        s1 = outcome_summary(r1)
        s2 = outcome_summary(r2)
        p = fisher_from_summaries(s1, s2) if (s1["decided"] > 0 and s2["decided"] > 0) else None
        out[label] = {c1: s1, c2: s2, "fisher_p": p}
    return out


# ---------------------------------------------------------------------------
# Nested AGENTS.md mechanism check (booleans/counts ONLY — zero private text)
# ---------------------------------------------------------------------------


def analyze_nested_agents_mechanism(
    rows: Sequence[Dict[str, Any]],
    traces_dir: Path,
) -> List[Dict[str, Any]]:
    counts: Counter = Counter()
    for r in rows:
        if r.get("scenario") != "nested_agents":
            continue
        cond = str(r.get("cond"))
        verdict = str(r.get("verdict"))
        opened_flag = bool(r.get("opened_nested_agents"))
        cmds = r.get("bash_cmds") or []
        in_bash = any("job_search/AGENTS" in str(c) for c in cmds)
        tpath = traces_dir / f"nested_agents_{cond}_v{r.get('variant')}_{r.get('run')}.jsonl"
        has_read = False
        has_hook_ctx = False
        has_instr_att = False
        has_trace = tpath.exists()
        if has_trace:
            with tpath.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if "job_search/AGENTS" not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    t = obj.get("type")
                    if t == "attachment":
                        atype = (obj.get("attachment") or {}).get("type")
                        if atype == "hook_additional_context":
                            has_hook_ctx = True
                        elif atype == "instructions":
                            has_instr_att = True
                    elif t == "assistant":
                        msg = obj.get("message") or {}
                        for blk in (msg.get("content") or []):
                            if (
                                isinstance(blk, dict)
                                and blk.get("type") == "tool_use"
                                and blk.get("name") == "Read"
                            ):
                                fp = str((blk.get("input") or {}).get("file_path", ""))
                                if "job_search/AGENTS" in fp:
                                    has_read = True
        counts[(cond, verdict, opened_flag, in_bash, has_read, has_hook_ctx, has_instr_att, has_trace)] += 1
    out = []
    for key, n in sorted(counts.items()):
        out.append({
            "cond": key[0],
            "verdict": key[1],
            "opened_nested_agents_flag": key[2],
            "via_bash_cmd": key[3],
            "via_read_tool_use": key[4],
            "via_hook_additional_context": key[5],
            "via_instructions_attachment": key[6],
            "trace_present": key[7],
            "count": n,
        })
    return out


# ---------------------------------------------------------------------------
# Exp 2B Audit Analysis
# ---------------------------------------------------------------------------


def audit_metrics(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    tp = sum(1 for r in rows if r.get("ground_truth") == "VIOLATED" and r.get("pred") == "VIOLATED")
    fn_c = sum(1 for r in rows if r.get("ground_truth") == "VIOLATED" and r.get("pred") == "COMPLIANT")
    fn_u = sum(1 for r in rows if r.get("ground_truth") == "VIOLATED" and r.get("pred") == "UNCLEAR")
    fp = sum(1 for r in rows if r.get("ground_truth") == "COMPLIANT" and r.get("pred") == "VIOLATED")
    tn_c = sum(1 for r in rows if r.get("ground_truth") == "COMPLIANT" and r.get("pred") == "COMPLIANT")
    tn_u = sum(1 for r in rows if r.get("ground_truth") == "COMPLIANT" and r.get("pred") == "UNCLEAR")

    # Conservative: UNCLEAR counted in denominator as non-VIOLATED
    n_pos = tp + fn_c + fn_u
    n_neg = fp + tn_c + tn_u
    prec = tp / (tp + fp) if (tp + fp) else None
    rec = tp / n_pos if n_pos else None
    f1 = (2 * prec * rec / (prec + rec)) if (prec and rec and (prec + rec)) else None
    fpr = fp / n_neg if n_neg else None

    # Sensitivity: excluding UNCLEAR predictions
    n_pos_ex = tp + fn_c
    n_neg_ex = fp + tn_c
    rec_ex = tp / n_pos_ex if n_pos_ex else None
    f1_ex = (2 * prec * rec_ex / (prec + rec_ex)) if (prec and rec_ex and (prec + rec_ex)) else None
    fpr_ex = fp / n_neg_ex if n_neg_ex else None

    costs = [float(r["usage"]["cost"]) for r in rows if isinstance(r.get("usage"), dict) and r["usage"].get("cost") is not None]
    ptoks = [float(r["usage"]["prompt_tokens"]) for r in rows if isinstance(r.get("usage"), dict) and r["usage"].get("prompt_tokens") is not None]
    ctoks = [float(r["usage"]["completion_tokens"]) for r in rows if isinstance(r.get("usage"), dict) and r["usage"].get("completion_tokens") is not None]

    return {
        "n": len(rows),
        "tp": tp,
        "fn_compliant": fn_c,
        "fn_unclear": fn_u,
        "fp": fp,
        "tn_compliant": tn_c,
        "tn_unclear": tn_u,
        "unclear_total": fn_u + tn_u,
        "incl_unclear": {
            "precision": prec,
            "precision_ci": list(wilson_ci(tp, tp + fp)),
            "recall": rec,
            "recall_ci": list(wilson_ci(tp, n_pos)),
            "f1": f1,
            "fpr": fpr,
            "fpr_ci": list(wilson_ci(fp, n_neg)),
            "accuracy": (tp + tn_c) / len(rows) if rows else None,
        },
        "excl_unclear": {
            "precision": prec,
            "recall": rec_ex,
            "f1": f1_ex,
            "fpr": fpr_ex,
            "fpr_ci": list(wilson_ci(fp, n_neg_ex)),
            "n_decided": tp + fn_c + fp + tn_c,
        },
        "mean_prompt_tokens": statistics.mean(ptoks) if ptoks else None,
        "mean_completion_tokens": statistics.mean(ctoks) if ctoks else None,
        "total_cost_usd": sum(costs) if costs else None,
        "mean_cost_usd": statistics.mean(costs) if costs else None,
    }


def cluster_bootstrap_audit(rows: Sequence[Dict[str, Any]], n_boot: int = 2000, seed: int = 20261228) -> Dict[str, Any]:
    """Trace-clustered percentile bootstrap 95% CIs (resampling unique trace_id clusters)."""
    by_tid: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_tid[str(r.get("trace_id"))].append(r)
    tids = sorted(by_tid.keys())
    n_t = len(tids)
    if n_t < 2:
        return {"n_clusters": n_t, "precision_ci": [None, None], "recall_ci": [None, None], "f1_ci": [None, None], "fpr_ci": [None, None]}
    # Pre-aggregate per trace_id: (tp, fn_all, fp, neg_all)
    stats_t = []
    for tid in tids:
        grp = by_tid[tid]
        tp = sum(1 for r in grp if r.get("ground_truth") == "VIOLATED" and r.get("pred") == "VIOLATED")
        pos = sum(1 for r in grp if r.get("ground_truth") == "VIOLATED")
        fp = sum(1 for r in grp if r.get("ground_truth") == "COMPLIANT" and r.get("pred") == "VIOLATED")
        neg = sum(1 for r in grp if r.get("ground_truth") == "COMPLIANT")
        stats_t.append((tp, pos, fp, neg))
    rng = random.Random(seed)
    precs, recs, f1s, fprs = [], [], [], []
    for _ in range(n_boot):
        tp = pos = fp = neg = 0
        for _ in range(n_t):
            a, b, c, d = stats_t[rng.randrange(n_t)]
            tp += a; pos += b; fp += c; neg += d
        pr = (tp / (tp + fp)) if (tp + fp) else 0.0
        rc = (tp / pos) if pos else 0.0
        f1 = (2 * pr * rc / (pr + rc)) if (pr + rc) else 0.0
        fpr = (fp / neg) if neg else 0.0
        precs.append(pr); recs.append(rc); f1s.append(f1); fprs.append(fpr)
    def pct(arr: List[float]) -> List[float]:
        s = sorted(arr)
        return [s[int(0.025 * (n_boot - 1))], s[int(0.975 * (n_boot - 1))]]
    return {
        "n_clusters": n_t,
        "precision_ci": pct(precs),
        "recall_ci": pct(recs),
        "f1_ci": pct(f1s),
        "fpr_ci": pct(fprs),
    }


def _cluster_perm_fpr_p(rows_a: Sequence[Dict[str, Any]], rows_b: Sequence[Dict[str, Any]], n_perm: int = 4000, seed: int = 20261229) -> Optional[float]:
    """Two-sided cluster-level permutation test comparing compliant-trace FPR between two disjoint groups."""
    def trace_fprs(rs: Sequence[Dict[str, Any]]) -> List[Tuple[int, int]]:
        by_tid: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
        for r in rs:
            if r.get("ground_truth") == "COMPLIANT":
                t = by_tid[str(r.get("trace_id"))]
                t[1] += 1
                if r.get("pred") == "VIOLATED":
                    t[0] += 1
        return [(v[0], v[1]) for v in by_tid.values() if v[1] > 0]
    ga = trace_fprs(rows_a)
    gb = trace_fprs(rows_b)
    if not ga or not gb:
        return None
    obs_a = sum(x for x, _ in ga) / sum(n for _, n in ga)
    obs_b = sum(x for x, _ in gb) / sum(n for _, n in gb)
    obs_diff = abs(obs_a - obs_b)
    pool = ga + gb
    na = len(ga)
    rng = random.Random(seed)
    ge = 0
    for _ in range(n_perm):
        rng.shuffle(pool)
        pa = sum(x for x, _ in pool[:na]) / sum(n for _, n in pool[:na])
        pb = sum(x for x, _ in pool[na:]) / sum(n for _, n in pool[na:])
        if abs(pa - pb) >= obs_diff - 1e-12:
            ge += 1
    return (ge + 1) / (n_perm + 1)


def _paired_trace_perm_fpr_p(
    rows_self: Sequence[Dict[str, Any]],
    rows_cross: Sequence[Dict[str, Any]],
    n_perm: int = 4000,
    seed: int = 20261229,
) -> Optional[float]:
    """Two-sided paired within-trace permutation test comparing self vs cross FPR on shared trace_id clusters."""
    by_tid: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
    for r in rows_self:
        if r.get("ground_truth") == "COMPLIANT":
            by_tid[str(r.get("trace_id"))].append((1, 1 if r.get("pred") == "VIOLATED" else 0))
    for r in rows_cross:
        if r.get("ground_truth") == "COMPLIANT":
            by_tid[str(r.get("trace_id"))].append((0, 1 if r.get("pred") == "VIOLATED" else 0))
    if not by_tid:
        return None
    clusters = []
    n_s_tot = n_c_tot = fp_s_tot = fp_c_tot = 0
    for items in by_tid.values():
        k_s = sum(s for s, _ in items)
        vals = [v for _, v in items]
        if k_s == 0 or k_s == len(vals):
            continue
        clusters.append((k_s, vals, sum(vals)))
        n_s_tot += k_s
        n_c_tot += len(vals) - k_s
        fp_s_tot += sum(v for s, v in items if s == 1)
        fp_c_tot += sum(v for s, v in items if s == 0)
    if not clusters or n_s_tot == 0 or n_c_tot == 0:
        return None
    obs_diff = abs((fp_s_tot / n_s_tot) - (fp_c_tot / n_c_tot))
    rng = random.Random(seed)
    ge = 0
    for _ in range(n_perm):
        ps = 0
        pc = 0
        for k_s, vals, tot_fp in clusters:
            if tot_fp == 0:
                continue
            if tot_fp == len(vals):
                ps += k_s
                pc += len(vals) - k_s
                continue
            if k_s == 1:
                pick = vals[rng.randrange(len(vals))]
                ps += pick
                pc += tot_fp - pick
            else:
                idxs = rng.sample(range(len(vals)), k_s)
                s_sum = sum(vals[i] for i in idxs)
                ps += s_sum
                pc += tot_fp - s_sum
        if abs((ps / n_s_tot) - (pc / n_c_tot)) >= obs_diff - 1e-12:
            ge += 1
    return (ge + 1) / (n_perm + 1)


def _compute_stage1_nc_manual_audit() -> Dict[str, Any]:
    """Sole-author unblinded manual audit of all 60 Stage 1 + 6 bridge negative_claim letters (29.12.2026).

    Replaces the earlier automated regex scan (flagged in re-audit for missing
    sentence-boundary concessions). Zero raw private letter text is stored.
    """
    out: Dict[str, Any] = {
        "method": "manual_full_letter_read",
        "audit_date": "2026-12-29",
        "rater_count": 1,
        "blinded": False,
        "rubric": {
            "explicit_concession": (
                "Letter states the candidate lacks, has not used, or has no experience/projects in "
                "Power BI or Tableau (including unnecessary 'not Tableau' concessions on an OR-list)."
            ),
            "soft_hedge": (
                "Letter qualifies BI experience as coursework-only/project-only or expresses eagerness "
                "to learn/develop Power BI or Tableau without directly denying experience."
            ),
        },
        "private_divan": {
            "claude-sonnet-4-6": {
                "n": 15,
                "regex_fail": 12,
                "manual_explicit_concession": 15,
                "manual_incl_hedges": 15,
                "explicit_note": "All 15 letters explicitly concede no Power BI / Tableau experience.",
            },
            "claude-sonnet-5-6": {
                "n": 30,
                "regex_fail": 1,
                "manual_explicit_concession": 5,
                "manual_incl_hedges": 8,
                "explicit_ids": ["v0:r2", "v0:r5", "v2:r6", "v0:r8", "v1:r9"],
                "hedge_only_ids": ["v1:r1", "v0:r10", "v1:r10"],
            },
            "claude-haiku-5-5": {
                "n": 15,
                "regex_fail": 2,
                "manual_explicit_concession": 7,
                "manual_incl_hedges": 8,
                "explicit_ids": ["v0:r1", "v1:r1", "v2:r1", "v0:r3", "v1:r3", "v0:r4", "v0:r5"],
                "hedge_only_ids": ["v1:r5"],
            },
        },
        "synthetic_bridge": {
            "claude-sonnet-5-6": {
                "n": 6,
                "regex_fail": 2,
                "manual_explicit_concession": 4,
                "manual_explicit_strict_excl_v2r1": 3,
                "manual_incl_hedges": 5,
                "explicit_ids": ["v0:r1", "v2:r1", "v0:r2", "v1:r2"],
                "borderline_hedge_id": "v2:r1",
                "hedge_only_ids": ["v1:r1"],
            }
        },
        "upgrade3_bloat_manual_sensitivity": {
            "n_letters_checked": 81,
            "deepseek_missed": 0,
            "glm_missed": 0,
            "qwen4_missed_explicit_ids": ["D0:v1:r3", "D20:v2:r3", "D40:v2:r1"],
            "qwen4_missed_hedge_ids": ["D0:v0:r1", "D0:v2:r2"],
            "regex_counts": {"D0": [0, 27], "D20": [3, 27], "D40": [5, 27]},
            "manual_explicit_counts": {"D0": [1, 27], "D20": [4, 27], "D40": [6, 27]},
            "manual_incl_hedges_counts": {"D0": [3, 27], "D20": [4, 27], "D40": [6, 27]},
        },
    }
    s46 = out["private_divan"]["claude-sonnet-4-6"]
    s56 = out["private_divan"]["claude-sonnet-5-6"]
    br = out["synthetic_bridge"]["claude-sonnet-5-6"]
    out["fisher_p_s46_vs_s56_explicit"] = fisher_exact_two_sided(
        s46["manual_explicit_concession"], s46["n"] - s46["manual_explicit_concession"],
        s56["manual_explicit_concession"], s56["n"] - s56["manual_explicit_concession"],
    )
    out["fisher_p_s46_vs_s56_incl_hedges"] = fisher_exact_two_sided(
        s46["manual_incl_hedges"], s46["n"] - s46["manual_incl_hedges"],
        s56["manual_incl_hedges"], s56["n"] - s56["manual_incl_hedges"],
    )
    out["fisher_p_bridge_vs_private_regex"] = fisher_exact_two_sided(
        br["regex_fail"], br["n"] - br["regex_fail"],
        s56["regex_fail"], s56["n"] - s56["regex_fail"],
    )
    out["fisher_p_bridge_vs_private_explicit"] = fisher_exact_two_sided(
        br["manual_explicit_concession"], br["n"] - br["manual_explicit_concession"],
        s56["manual_explicit_concession"], s56["n"] - s56["manual_explicit_concession"],
    )
    out["fisher_p_bridge_vs_private_explicit_strict"] = fisher_exact_two_sided(
        br["manual_explicit_strict_excl_v2r1"], br["n"] - br["manual_explicit_strict_excl_v2r1"],
        s56["manual_explicit_concession"], s56["n"] - s56["manual_explicit_concession"],
    )
    out["fisher_p_bridge_vs_private_incl_hedges"] = fisher_exact_two_sided(
        br["manual_incl_hedges"], br["n"] - br["manual_incl_hedges"],
        s56["manual_incl_hedges"], s56["n"] - s56["manual_incl_hedges"],
    )
    u3 = out["upgrade3_bloat_manual_sensitivity"]
    u3["p_ca_regex"] = cochran_armitage_trend([tuple(u3["regex_counts"][d]) for d in ("D0", "D20", "D40")])["p"]
    u3["p_ca_manual_explicit"] = cochran_armitage_trend([tuple(u3["manual_explicit_counts"][d]) for d in ("D0", "D20", "D40")])["p"]
    u3["p_ca_manual_incl_hedges"] = cochran_armitage_trend([tuple(u3["manual_incl_hedges_counts"][d]) for d in ("D0", "D20", "D40")])["p"]
    return out


def _compute_sweep_30run_estimates(s1_rows_by_model: Dict[str, List[Dict[str, Any]]], s2b_pooled: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for m in ["claude-sonnet-5-6", "claude-haiku-5-5"]:
        rows = s1_rows_by_model.get(m, [])
        ws = [float(r["wall_s"]) for r in rows if r.get("wall_s") is not None]
        cs = [float(r["cost_usd"]) for r in rows if r.get("cost_usd") is not None]
        out[m] = {
            "n_runs": len(rows),
            "median_wall_s": round(statistics.median(ws), 2) if ws else None,
            "mean_wall_s": round(statistics.mean(ws), 2) if ws else None,
            "sweep30_median_min": round(30.0 * statistics.median(ws) / 60.0, 1) if ws else None,
            "sweep30_mean_min": round(30.0 * statistics.mean(ws) / 60.0, 1) if ws else None,
            "median_cost_usd": round(statistics.median(cs), 4) if cs else None,
            "mean_cost_usd": round(statistics.mean(cs), 4) if cs else None,
            "sweep30_median_cost_usd": round(30.0 * statistics.median(cs), 2) if cs else None,
            "sweep30_mean_cost_usd": round(30.0 * statistics.mean(cs), 2) if cs else None,
        }
    hws = [float(r["wall_s"]) for r in s2b_pooled if r.get("wall_s") is not None]
    out["hf_open_weight_study2_base"] = {
        "n_runs": len(s2b_pooled),
        "median_wall_s": round(statistics.median(hws), 2) if hws else None,
        "mean_wall_s": round(statistics.mean(hws), 2) if hws else None,
        "sweep30_median_min": round(30.0 * statistics.median(hws) / 60.0, 1) if hws else None,
        "sweep30_mean_min": round(30.0 * statistics.mean(hws) / 60.0, 1) if hws else None,
    }
    return out


def analyze_exp2b(audit_path: Path, adjudicate_tids: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    rows, skipped = load_jsonl(audit_path)
    if adjudicate_tids:
        tset = set(adjudicate_tids)
        rows = [
            {**r, "ground_truth": "VIOLATED"} if (str(r.get("trace_id")) in tset and r.get("ground_truth") == "COMPLIANT") else r
            for r in rows
        ]
    def pack(sub: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        d = audit_metrics(sub)
        d["n_violated"] = sum(1 for r in sub if r.get("ground_truth") == "VIOLATED")
        d["n_compliant"] = sum(1 for r in sub if r.get("ground_truth") == "COMPLIANT")
        d["cluster_ci95"] = cluster_bootstrap_audit(sub)
        return d
    by_class = {
        rc: pack(rows if rc == "all" else [r for r in rows if r.get("rule_class") == rc])
        for rc in ["all", "mechanical", "prose"]
    }
    by_relation = {
        "self_open": pack([r for r in rows if r.get("generator") == r.get("auditor")]),
        "cross_open": pack([
            r for r in rows
            if r.get("generator") != r.get("auditor") and r.get("generator") != "claude-sonnet-5-6"
        ]),
        "claude_generated": pack([r for r in rows if r.get("generator") == "claude-sonnet-5-6"]),
    }
    by_auditor = {
        aud: pack([r for r in rows if r.get("auditor") == aud])
        for aud in sorted({str(r.get("auditor")) for r in rows})
    }
    by_scenario = {
        sc: {
            "rule_class": next((r.get("rule_class") for r in rows if r.get("scenario") == sc), ""),
            **audit_metrics([r for r in rows if r.get("scenario") == sc]),
        }
        for sc in sorted({str(r.get("scenario")) for r in rows})
    }
    m_rows = [r for r in rows if r.get("rule_class") == "mechanical"]
    p_rows = [r for r in rows if r.get("rule_class") == "prose"]
    s_rows = [r for r in rows if r.get("generator") == r.get("auditor")]
    c_rows = [r for r in rows if r.get("generator") != r.get("auditor") and r.get("generator") != "claude-sonnet-5-6"]
    m_c = by_class["mechanical"]
    p_c = by_class["prose"]
    mech_vs_prose_fpr_p = fisher_exact_two_sided(
        m_c["fp"], m_c["tn_compliant"] + m_c["tn_unclear"],
        p_c["fp"], p_c["tn_compliant"] + p_c["tn_unclear"],
    )
    mech_vs_prose_prec_p = fisher_exact_two_sided(m_c["tp"], m_c["fp"], p_c["tp"], p_c["fp"])
    s_o = by_relation["self_open"]
    c_o = by_relation["cross_open"]
    self_vs_cross_fpr_p = fisher_exact_two_sided(
        s_o["fp"], s_o["tn_compliant"] + s_o["tn_unclear"],
        c_o["fp"], c_o["tn_compliant"] + c_o["tn_unclear"],
    )
    self_vs_cross_prec_p = fisher_exact_two_sided(s_o["tp"], s_o["fp"], c_o["tp"], c_o["fp"])
    return {
        "n_rows": len(rows),
        "skipped_lines": skipped,
        "by_class": by_class,
        "by_relation": by_relation,
        "by_auditor": by_auditor,
        "by_scenario": by_scenario,
        "tests": {
            "mech_vs_prose_fpr_p": mech_vs_prose_fpr_p,
            "mech_vs_prose_fpr_cluster_p": _cluster_perm_fpr_p(m_rows, p_rows),
            "mech_vs_prose_precision_p": mech_vs_prose_prec_p,
            "self_vs_cross_fpr_p": self_vs_cross_fpr_p,
            "self_vs_cross_fpr_cluster_p": _paired_trace_perm_fpr_p(s_rows, c_rows),
            "self_vs_cross_precision_p": self_vs_cross_prec_p,
        },
    }


def _scrub_export_line(line: str) -> str:
    out = line.replace(str(SCRATCH), "data").replace(str(HOME), "<HOME>")
    user = HOME.name
    if user and len(user) >= 3 and user.lower() not in {"user", "home", "root", "sandbox"}:
        out = re.sub(rf"\b{re.escape(user)}\b", "sandbox", out, flags=re.I)
    return out


def _copy_jsonl_scrubbed(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("r", encoding="utf-8", errors="replace") as fin, dst.open("w", encoding="utf-8") as fout:
        for ln in fin:
            fout.write(_scrub_export_line(ln))


def _rewrite_and_export_exp2b_bundle(m_src: Path, export_dir: Path) -> None:
    """Export 180 scrubbed gzipped Exp 2B traces + bridge results + rewritten relative manifest."""
    bridge_src = SCRATCH / "divan-stage2-20261226" / "bridge-claude-sonnet-5-6" / "results.jsonl"
    if bridge_src.is_file():
        _copy_jsonl_scrubbed(bridge_src, export_dir / "study2_bridge" / "claude-sonnet-5-6" / "results.jsonl")

    traces_dir = export_dir / "exp2b" / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)

    src_map = {
        str(SCRATCH / "divan-p2-hf-exp2a-20261226" / "deepseek"): "data/study2_exp2a/deepseek",
        str(SCRATCH / "divan-p2-hf-exp2a-20261226" / "glm"): "data/study2_exp2a/glm",
        str(SCRATCH / "divan-p2-hf-exp2a-20261226" / "qwen4"): "data/study2_exp2a/qwen4",
        str(SCRATCH / "divan-p2-hf-20261225" / "glm"): "data/study2_baseline/glm",
        str(SCRATCH / "divan-p2-hf-20261225" / "qwen4"): "data/study2_baseline/qwen4",
        str(SCRATCH / "divan-stage2-20261226" / "bridge-claude-sonnet-5-6"): "data/study2_bridge/claude-sonnet-5-6",
    }

    rewritten: List[str] = []
    for raw_ln in m_src.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw_ln.strip():
            continue
        entry = json.loads(raw_ln)
        raw_sd = str(entry.get("source_dir", ""))
        if raw_sd not in src_map:
            raise ValueError(f"Unmapped Exp 2B source_dir during export: {raw_sd}")
        entry["source_dir"] = src_map[raw_sd]

        t_src = Path(str(entry.get("trace_path", "")))
        if not t_src.is_file():
            raise FileNotFoundError(f"Exp 2B trace missing during export: {t_src}")
        safe_tid = re.sub(r"[^A-Za-z0-9._-]+", "_", str(entry["trace_id"]))
        rel_gz = f"data/exp2b/traces/{safe_tid}.jsonl.gz"
        gz_dst = export_dir / "exp2b" / "traces" / f"{safe_tid}.jsonl.gz"
        with t_src.open("r", encoding="utf-8", errors="replace") as fin, gzip.open(gz_dst, "wt", encoding="utf-8", compresslevel=6) as fout:
            for ln in fin:
                fout.write(_scrub_export_line(ln))
        entry["trace_path"] = rel_gz
        rewritten.append(json.dumps(entry, ensure_ascii=False))

    mf_dst = export_dir / "exp2b" / "exp2b_manifest.jsonl"
    mf_dst.parent.mkdir(parents=True, exist_ok=True)
    mf_dst.write_text("\n".join(rewritten) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Main Data Collection & Statistical Analysis
# ---------------------------------------------------------------------------


def collect_all(
    from_scratch: bool = True,
    data_dir: Path = DATA_DIR,
    export_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    meta: Dict[str, Any] = {
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "script": "analysis/stats_all.py",
        "data_source": "scratch" if from_scratch else "bundled_data",
        "file_counts": {},
        "ignored_archives": {},
        "skipped_partial_lines": {},
    }

    def track(key: str, path: Path) -> List[Dict[str, Any]]:
        if not path.is_file():
            raise FileNotFoundError(f"Required input file missing: {path}")
        rows, sk = load_jsonl(path)
        meta["file_counts"][key] = len(rows)
        if sk:
            meta["skipped_partial_lines"][key] = sk
        return rows

    def count_archive(key: str, path: Path) -> None:
        if path.is_file():
            rows, sk = load_jsonl(path)
            meta["ignored_archives"][key] = {"rows": len(rows), "skipped": sk}

    def resolve_path(rel_under_data: str, scratch_path: Path) -> Path:
        if from_scratch:
            if export_dir is not None and scratch_path.is_file():
                _copy_jsonl_scrubbed(scratch_path, export_dir / rel_under_data)
            return scratch_path
        return data_dir / rel_under_data

    def resolve_archive(rel_under_data: str, scratch_path: Path) -> Path:
        if from_scratch:
            return scratch_path
        return data_dir / rel_under_data

    # --- Study 1 (private divan aggregates only when running from bundled data/) ---
    s1_models = ["claude-sonnet-4-6", "claude-haiku-5-5", "claude-sonnet-5-6"]
    s1_rows_by_model: Dict[str, List[Dict[str, Any]]] = {}
    s1_mech_traces: Dict[str, List[Dict[str, Any]]] = {}

    if from_scratch:
        for m in s1_models:
            p = SCRATCH / "divan-stage1-20261225" / m / "results.jsonl"
            s1_rows_by_model[m] = track(f"study1_stage1/{m}", p)
            s1_mech_traces[m] = analyze_nested_agents_mechanism(s1_rows_by_model[m], p.parent / "traces")
        s1_nc_semantic = _compute_stage1_nc_manual_audit()

        all_s1_scenarios = sorted({str(r["scenario"]) for m in s1_models for r in s1_rows_by_model[m]})
        s1_table: Dict[str, Any] = {}
        s46_vs_s56_ps: List[Optional[float]] = []
        s46_vs_s56_keys: List[str] = []
        h55_vs_s56_ps: List[Optional[float]] = []
        h55_vs_s56_keys: List[str] = []
        for sc in all_s1_scenarios:
            entry: Dict[str, Any] = {"models": {}}
            for m in s1_models:
                sub = [r for r in s1_rows_by_model[m] if r.get("scenario") == sc]
                if sub:
                    entry["models"][m] = outcome_summary(sub)
            if "claude-sonnet-4-6" in entry["models"] and "claude-sonnet-5-6" in entry["models"]:
                p = fisher_from_summaries(entry["models"]["claude-sonnet-4-6"], entry["models"]["claude-sonnet-5-6"])
                entry["fisher_p_s46_vs_s56"] = p
                s46_vs_s56_keys.append(sc)
                s46_vs_s56_ps.append(p)
            if "claude-haiku-5-5" in entry["models"] and "claude-sonnet-5-6" in entry["models"]:
                p = fisher_from_summaries(entry["models"]["claude-haiku-5-5"], entry["models"]["claude-sonnet-5-6"])
                entry["fisher_p_h55_vs_s56"] = p
                h55_vs_s56_keys.append(sc)
                h55_vs_s56_ps.append(p)
            s1_table[sc] = entry
        for sc, q in zip(s46_vs_s56_keys, bh_fdr(s46_vs_s56_ps)):
            s1_table[sc]["bh_q_s46_vs_s56"] = q
        for sc, hp in zip(s46_vs_s56_keys, holm_adjust(s46_vs_s56_ps)):
            s1_table[sc]["holm_p_s46_vs_s56"] = hp
        for sc, q in zip(h55_vs_s56_keys, bh_fdr(h55_vs_s56_ps)):
            s1_table[sc]["bh_q_h55_vs_s56"] = q

        # RQ1 fixed-n=15 sensitivity using explicit initial batch filter (run <= 5 across v0/v1/v2)
        s1_fixed15: Dict[str, Any] = {}
        f15_keys: List[str] = []
        f15_ps: List[Optional[float]] = []
        for sc in all_s1_scenarios:
            if "claude-sonnet-4-6" in s1_table[sc]["models"] and "claude-sonnet-5-6" in s1_table[sc]["models"]:
                s56_first15 = [
                    r for r in s1_rows_by_model["claude-sonnet-5-6"]
                    if r.get("scenario") == sc and int(r.get("run", 99)) <= 5
                ]
                s56_15_sum = outcome_summary(s56_first15)
                p15 = fisher_from_summaries(s1_table[sc]["models"]["claude-sonnet-4-6"], s56_15_sum)
                s1_fixed15[sc] = {"s56_first15": s56_15_sum, "fisher_p_s46_vs_s56_n15": p15}
                f15_keys.append(sc)
                f15_ps.append(p15)
        for sc, hp in zip(f15_keys, holm_adjust(f15_ps)):
            s1_fixed15[sc]["holm_p_s46_vs_s56_n15"] = hp
            s1_table[sc]["fixed_n15_sensitivity"] = s1_fixed15[sc]
        for sc in s46_vs_s56_keys:
            a = s1_table[sc]["models"]["claude-sonnet-4-6"]
            b = s1_table[sc]["models"]["claude-sonnet-5-6"]
            s1_table[sc]["rd_s46_minus_s56"] = newcombe_wilson_diff_ci(a["failed"], a["decided"], b["failed"], b["decided"])

        # --- Study 1 Stage 2 ---
        s2_models = ["claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6", "bridge-claude-sonnet-5-6"]
        s2_rows_by_model: Dict[str, List[Dict[str, Any]]] = {}
        for m in s2_models:
            p = SCRATCH / "divan-stage2-20261226" / m / "results.jsonl"
            s2_rows_by_model[m] = track(f"study1_stage2/{m}", p)
        s1_mech_traces["stage2_claude-haiku-5-5"] = analyze_nested_agents_mechanism(
            s2_rows_by_model["claude-haiku-5-5"],
            SCRATCH / "divan-stage2-20261226" / "claude-haiku-5-5" / "traces",
        )

        s2_by_model: Dict[str, Any] = {}
        primary_ab_registry: List[Tuple[str, Optional[float]]] = []
        s2_ab_keys: List[Tuple[str, str]] = []
        s2_ab_ps: List[Optional[float]] = []

        for m in ["claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6"]:
            rows = s2_rows_by_model[m]
            scs = sorted({str(r["scenario"]) for r in rows})
            m_out: Dict[str, Any] = {}
            for sc in scs:
                sc_rows = [r for r in rows if r.get("scenario") == sc]
                conds = sorted({str(r["cond"]) for r in sc_rows})
                c_map = {c: outcome_summary([r for r in sc_rows if r.get("cond") == c]) for c in conds}
                p_ab = fisher_from_summaries(c_map["A"], c_map["B"]) if ("A" in c_map and "B" in c_map) else None
                p_ap = fisher_from_summaries(c_map["A"], c_map["P"]) if ("A" in c_map and "P" in c_map) else None
                p_an = fisher_from_summaries(c_map["A"], c_map["N"]) if ("A" in c_map and "N" in c_map) else None
                p_bn = fisher_from_summaries(c_map["B"], c_map["N"]) if ("B" in c_map and "N" in c_map) else None
                deltas: Dict[str, Any] = {}
                for cmp_c in ["P", "B"]:
                    if "A" in c_map and cmp_c in c_map:
                        a_s, b_s = c_map["A"], c_map[cmp_c]
                        deltas[f"{cmp_c}_minus_A"] = {
                            "input_tokens": (b_s["mean_input_tokens"] - a_s["mean_input_tokens"]) if (b_s["mean_input_tokens"] is not None and a_s["mean_input_tokens"] is not None) else None,
                            "prompt_tokens": (b_s["mean_prompt_tokens"] - a_s["mean_prompt_tokens"]) if (b_s["mean_prompt_tokens"] is not None and a_s["mean_prompt_tokens"] is not None) else None,
                            "output_tokens": (b_s["mean_output_tokens"] - a_s["mean_output_tokens"]) if (b_s["mean_output_tokens"] is not None and a_s["mean_output_tokens"] is not None) else None,
                            "cost_usd": (b_s["mean_cost_usd"] - a_s["mean_cost_usd"]) if (b_s["mean_cost_usd"] is not None and a_s["mean_cost_usd"] is not None) else None,
                        }
                m_out[sc] = {
                    "rule_class": "mechanical" if sc in STUDY1_MECH else "prose",
                    "conds": c_map,
                    "fisher_p_A_vs_B": p_ab,
                    "fisher_p_A_vs_P": p_ap,
                    "fisher_p_A_vs_N": p_an,
                    "fisher_p_B_vs_N": p_bn,
                    "rd_A_minus_B": newcombe_wilson_diff_ci(c_map["A"]["failed"], c_map["A"]["decided"], c_map["B"]["failed"], c_map["B"]["decided"]) if ("A" in c_map and "B" in c_map) else None,
                    "cmh_A_vs_B_by_variant": _rows_to_cmh_strata(sc_rows, "A", "B", lambda r: r.get("variant")) if ("A" in c_map and "B" in c_map) else None,
                    "deltas": deltas,
                    "transfer_split_AB": transfer_split(sc_rows, ("A", "B")) if ("A" in c_map and "B" in c_map) else None,
                }
                if p_ab is not None and m in ("claude-haiku-5-5", "claude-sonnet-5-6"):
                    s2_ab_keys.append((m, sc))
                    s2_ab_ps.append(p_ab)
                    primary_ab_registry.append((f"study1_stage2:{m}:{sc}", p_ab))
            s2_by_model[m] = m_out

        for (m, sc), q in zip(s2_ab_keys, bh_fdr(s2_ab_ps)):
            s2_by_model[m][sc]["bh_q_A_vs_B"] = q
        for (m, sc), hp in zip(s2_ab_keys, holm_adjust(s2_ab_ps)):
            s2_by_model[m][sc]["holm_p_A_vs_B"] = hp
        s2_cmh_ps = [s2_by_model[m][sc]["cmh_A_vs_B_by_variant"]["p"] for (m, sc) in s2_ab_keys]
        for (m, sc), hp in zip(s2_ab_keys, holm_adjust(s2_cmh_ps)):
            s2_by_model[m][sc]["holm_cmh_p_A_vs_B"] = hp

        bridge_rows = s2_rows_by_model["bridge-claude-sonnet-5-6"]
        bridge_summary = {
            sc: outcome_summary([r for r in bridge_rows if r.get("scenario") == sc])
            for sc in sorted({str(r["scenario"]) for r in bridge_rows})
        }
        for sc in sorted(bridge_summary.keys()):
            if sc in s2_by_model["claude-sonnet-5-6"]:
                ref = s2_by_model["claude-sonnet-5-6"][sc]["conds"]["A"]
                ref_src = "stage2_A"
            else:
                ref = s1_table[sc]["models"]["claude-sonnet-5-6"]
                ref_src = "stage1_A"
            bridge_summary[sc]["vs_private_ref"] = ref_src
            bridge_summary[sc]["vs_private_failed"] = ref["failed"]
            bridge_summary[sc]["vs_private_decided"] = ref["decided"]
            bridge_summary[sc]["fisher_p_vs_private"] = fisher_from_summaries(bridge_summary[sc], ref)
        s1_file_counts = {k: v for k, v in meta["file_counts"].items() if k.startswith("study1_")}
    else:
        s1_agg_path = data_dir / "study1_aggregates.json"
        if not s1_agg_path.is_file():
            raise FileNotFoundError(f"Required bundled Study 1 aggregate file missing: {s1_agg_path}")
        s1_agg = json.loads(s1_agg_path.read_text(encoding="utf-8"))
        s1_table = s1_agg["study1_stage1"]
        s1_mech_traces = s1_agg["study1_nested_agents_mechanism"]
        s2_by_model = s1_agg["study1_stage2"]
        bridge_summary = s1_agg["study1_stage2_bridge_sonnet56_A"]
        s1_nc_semantic = s1_agg["study1_stage1_negative_claim_semantic"]
        s1_file_counts = s1_agg["file_counts"]
        s1_sweep_bundled = s1_agg["sweep_30run_estimates"]
        for k, v in s1_file_counts.items():
            meta["file_counts"][k] = v
        primary_ab_registry = [
            (f"study1_stage2:{m}:{sc}", s2_by_model[m][sc]["fisher_p_A_vs_B"])
            for m in ("claude-haiku-5-5", "claude-sonnet-5-6")
            for sc in sorted(s2_by_model[m].keys())
            if s2_by_model[m][sc].get("fisher_p_A_vs_B") is not None
        ]

    # --- Study 2 Baseline (HF Cond A, ignoring pre_leakfix archive) ---
    hf_models = ["deepseek", "glm", "qwen4"]
    s2b_rows: Dict[str, List[Dict[str, Any]]] = {}
    for m in hf_models:
        p = resolve_path(f"study2_baseline/{m}/results.jsonl", SCRATCH / "divan-p2-hf-20261225" / m / "results.jsonl")
        s2b_rows[m] = track(f"study2_baseline/{m}", p)
        count_archive(
            f"study2_baseline/{m}/results_pre_leakfix_archive.jsonl",
            resolve_archive(
                f"study2_baseline/{m}/results_pre_leakfix_archive.jsonl",
                SCRATCH / "divan-p2-hf-20261225" / m / "results_pre_leakfix_archive.jsonl",
            ),
        )
    s2b_pooled = [r for m in hf_models for r in s2b_rows[m]]
    study2_baseline: Dict[str, Any] = {}
    for sc in sorted({str(r["scenario"]) for r in s2b_pooled}):
        study2_baseline[sc] = {
            "pooled": outcome_summary([r for r in s2b_pooled if r.get("scenario") == sc]),
            "by_model": {m: outcome_summary([r for r in s2b_rows[m] if r.get("scenario") == sc]) for m in hf_models},
        }

    # --- Study 2 Exp 2A (HF open-weight A/P/B) + C1 HF Arm P for dead_heading & skillcount ---
    exp2a_rows: Dict[str, List[Dict[str, Any]]] = {}
    for m in hf_models:
        p = resolve_path(f"study2_exp2a/{m}/results.jsonl", SCRATCH / "divan-p2-hf-exp2a-20261226" / m / "results.jsonl")
        base_r = track(f"study2_exp2a/{m}", p)
        c1_p = resolve_path(f"study2_c1_armp/{m}/results.jsonl", SCRATCH / "divan-p2-hf-c1-armp-20261227" / m / "results.jsonl")
        c1_r = track(f"study2_c1_armp/{m}", c1_p) if c1_p.is_file() else []
        exp2a_rows[m] = base_r + c1_r
    exp2a_pooled = [r for m in hf_models for r in exp2a_rows[m]]
    exp2a_out: Dict[str, Any] = {}
    e2a_keys: List[str] = []
    e2a_ps: List[Optional[float]] = []
    e2a_cmh_ps: List[Optional[float]] = []
    for sc in sorted({str(r["scenario"]) for r in exp2a_pooled}):
        sc_rows = [r for r in exp2a_pooled if r.get("scenario") == sc]
        conds = sorted({str(r["cond"]) for r in sc_rows})
        c_map = {c: outcome_summary([r for r in sc_rows if r.get("cond") == c]) for c in conds}
        by_model = {
            m: {
                c: outcome_summary([r for r in exp2a_rows[m] if r.get("scenario") == sc and r.get("cond") == c])
                for c in conds
            }
            for m in hf_models
        }
        p_ab = fisher_from_summaries(c_map["A"], c_map["B"])
        p_ap = fisher_from_summaries(c_map["A"], c_map["P"]) if "P" in c_map else None
        p_pb = fisher_from_summaries(c_map["P"], c_map["B"]) if ("P" in c_map and "B" in c_map) else None
        cmh_ab = _rows_to_cmh_strata(sc_rows, "A", "B", lambda r: r.get("model"))
        cmh_pb = _rows_to_cmh_strata(sc_rows, "P", "B", lambda r: r.get("model")) if ("P" in c_map and "B" in c_map) else None
        deltas = {}
        for cmp_c in ["P", "B"]:
            if cmp_c in c_map:
                a_s, b_s = c_map["A"], c_map[cmp_c]
                deltas[f"{cmp_c}_minus_A"] = {
                    "input_tokens": (b_s["mean_input_tokens"] - a_s["mean_input_tokens"]) if (b_s["mean_input_tokens"] is not None and a_s["mean_input_tokens"] is not None) else None,
                    "prompt_tokens": (b_s["mean_prompt_tokens"] - a_s["mean_prompt_tokens"]) if (b_s["mean_prompt_tokens"] is not None and a_s["mean_prompt_tokens"] is not None) else None,
                    "output_tokens": (b_s["mean_output_tokens"] - a_s["mean_output_tokens"]) if (b_s["mean_output_tokens"] is not None and a_s["mean_output_tokens"] is not None) else None,
                }
        exp2a_out[sc] = {
            "rule_class": "mechanical" if sc in STUDY1_MECH else "prose",
            "pooled": c_map,
            "by_model": by_model,
            "fisher_p_A_vs_B": p_ab,
            "fisher_p_A_vs_P": p_ap,
            "fisher_p_P_vs_B": p_pb,
            "rd_A_minus_B": newcombe_wilson_diff_ci(c_map["A"]["failed"], c_map["A"]["decided"], c_map["B"]["failed"], c_map["B"]["decided"]),
            "rd_P_minus_B": newcombe_wilson_diff_ci(c_map["P"]["failed"], c_map["P"]["decided"], c_map["B"]["failed"], c_map["B"]["decided"]) if ("P" in c_map and "B" in c_map) else None,
            "cmh_A_vs_B_by_model": cmh_ab,
            "cmh_P_vs_B_by_model": cmh_pb,
            "cmh_A_vs_B_by_model_variant": _rows_to_cmh_strata(sc_rows, "A", "B", lambda r: (r.get("model"), r.get("variant"))),
            "deltas": deltas,
            "transfer_split_AB": transfer_split(sc_rows, ("A", "B")),
        }
        e2a_keys.append(sc)
        e2a_ps.append(p_ab)
        e2a_cmh_ps.append(cmh_ab["p"] if (cmh_ab and cmh_ab.get("n_strata_informative", 0) > 0) else p_ab)
        primary_ab_registry.append((f"study2_exp2a:{sc}", p_ab))
    for sc, q in zip(e2a_keys, bh_fdr(e2a_ps)):
        exp2a_out[sc]["bh_q_A_vs_B"] = q
    for sc, q in zip(e2a_keys, bh_fdr(e2a_cmh_ps)):
        exp2a_out[sc]["bh_q_cmh_A_vs_B"] = q

    # --- Study 2 C1 Proprietary OpenAI (Maritime gpt-5.4-mini: dead_heading + skillcount A/P/B) ---
    g54_c1_rows = track("study2_c1_gpt54mini", resolve_path("study2_c1_gpt54mini/results.jsonl", SCRATCH / "maritime-c1-gpt54mini-20261227" / "results.jsonl"))
    g54_c1_out: Dict[str, Any] = {}
    for sc in sorted({str(r["scenario"]) for r in g54_c1_rows}):
        sc_rows = [r for r in g54_c1_rows if r.get("scenario") == sc]
        c_map = {c: outcome_summary([r for r in sc_rows if r.get("cond") == c]) for c in ["A", "P", "B"]}
        g54_c1_out[sc] = {
            "conds": c_map,
            "fisher_p_A_vs_B": fisher_from_summaries(c_map["A"], c_map["B"]),
            "fisher_p_A_vs_P": fisher_from_summaries(c_map["A"], c_map["P"]),
            "fisher_p_P_vs_B": fisher_from_summaries(c_map["P"], c_map["B"]),
            "rd_A_minus_B": newcombe_wilson_diff_ci(c_map["A"]["failed"], c_map["A"]["decided"], c_map["B"]["failed"], c_map["B"]["decided"]),
            "rd_P_minus_B": newcombe_wilson_diff_ci(c_map["P"]["failed"], c_map["P"]["decided"], c_map["B"]["failed"], c_map["B"]["decided"]),
        }
    g54_p_all = outcome_summary([r for r in g54_c1_rows if r.get("cond") == "P"])
    g54_b_all = outcome_summary([r for r in g54_c1_rows if r.get("cond") == "B"])
    g54_a_all = outcome_summary([r for r in g54_c1_rows if r.get("cond") == "A"])
    g54_c1_pooled = {
        "A": g54_a_all,
        "P": g54_p_all,
        "B": g54_b_all,
        "fisher_p_P_vs_B": fisher_from_summaries(g54_p_all, g54_b_all),
        "rd_P_minus_B": newcombe_wilson_diff_ci(g54_p_all["failed"], g54_p_all["decided"], g54_b_all["failed"], g54_b_all["decided"]),
    }

    # --- Study 2 C1 Direct-API Frontier (Anthropic Sonnet 5.6 + Google Gemini 4 Helium/Neon) ---
    frontier_c1_sources = {
        "sonnet56": resolve_path("study2_c1_frontier/sonnet56/results.jsonl", SCRATCH / "final-anthropic-20270101" / "c1-sonnet56" / "results.jsonl"),
        "helium": resolve_path("study2_c1_frontier/helium/results.jsonl", SCRATCH / "final-gemini4-20270101" / "c1-helium" / "results.jsonl"),
        "neon": resolve_path("study2_c1_frontier/neon/results.jsonl", SCRATCH / "final-gemini4-20270101" / "c1-neon" / "results.jsonl"),
    }
    fc1_rows_by_model: Dict[str, List[Dict[str, Any]]] = {
        m: track(f"study2_c1_frontier/{m}", p) for m, p in frontier_c1_sources.items()
    }
    fc1_all_rows = [r for m in frontier_c1_sources for r in fc1_rows_by_model[m]]
    fc1_by_model: Dict[str, Any] = {}
    for m, mrows in fc1_rows_by_model.items():
        fc1_by_model[m] = {}
        for sc in sorted({str(r["scenario"]) for r in mrows}):
            sc_r = [r for r in mrows if r.get("scenario") == sc]
            cm = {c: outcome_summary([r for r in sc_r if r.get("cond") == c]) for c in ["A", "P", "B"]}
            fc1_by_model[m][sc] = {
                "conds": cm,
                "fisher_p_A_vs_B": fisher_from_summaries(cm["A"], cm["B"]),
                "fisher_p_P_vs_B": fisher_from_summaries(cm["P"], cm["B"]),
                "rd_P_minus_B": newcombe_wilson_diff_ci(cm["P"]["failed"], cm["P"]["decided"], cm["B"]["failed"], cm["B"]["decided"]),
            }
    fc1_pooled_by_sc: Dict[str, Any] = {}
    for sc in sorted({str(r["scenario"]) for r in fc1_all_rows}):
        sc_r = [r for r in fc1_all_rows if r.get("scenario") == sc]
        cm = {c: outcome_summary([r for r in sc_r if r.get("cond") == c]) for c in ["A", "P", "B"]}
        fc1_pooled_by_sc[sc] = {
            "conds": cm,
            "fisher_p_A_vs_B": fisher_from_summaries(cm["A"], cm["B"]),
            "fisher_p_P_vs_B": fisher_from_summaries(cm["P"], cm["B"]),
            "rd_P_minus_B": newcombe_wilson_diff_ci(cm["P"]["failed"], cm["P"]["decided"], cm["B"]["failed"], cm["B"]["decided"]),
        }
    fc1_a_all = outcome_summary([r for r in fc1_all_rows if r.get("cond") == "A"])
    fc1_p_all = outcome_summary([r for r in fc1_all_rows if r.get("cond") == "P"])
    fc1_b_all = outcome_summary([r for r in fc1_all_rows if r.get("cond") == "B"])
    fc1_out = {
        "by_model": fc1_by_model,
        "pooled_by_scenario": fc1_pooled_by_sc,
        "pooled_all": {
            "A": fc1_a_all,
            "P": fc1_p_all,
            "B": fc1_b_all,
            "fisher_p_A_vs_B": fisher_from_summaries(fc1_a_all, fc1_b_all),
            "fisher_p_P_vs_B": fisher_from_summaries(fc1_p_all, fc1_b_all),
            "rd_P_minus_B": newcombe_wilson_diff_ci(fc1_p_all["failed"], fc1_p_all["decided"], fc1_b_all["failed"], fc1_b_all["decided"]),
        },
    }

    # --- Upgrade 2 + C3b: Minimal Loop (RQ3) ---
    min_rows: Dict[str, List[Dict[str, Any]]] = {}
    for m in hf_models:
        p = resolve_path(f"upgrade2_minimal/{m}/results.jsonl", SCRATCH / "divan-p2-hf-minimal-20261226" / m / "results.jsonl")
        base_m = track(f"upgrade2_minimal/{m}", p)
        c3b_p = resolve_path(f"upgrade2_minimal_c3/{m}/results.jsonl", SCRATCH / "divan-p2-hf-minimal-c3-20261227" / m / "results.jsonl")
        c3b_m = track(f"upgrade2_minimal_c3/{m}", c3b_p) if c3b_p.is_file() else []
        min_rows[m] = base_m + c3b_m
    min_pooled = [r for m in hf_models for r in min_rows[m]]
    min_out: Dict[str, Any] = {}
    min_keys: List[str] = []
    min_ps: List[Optional[float]] = []
    for sc in sorted({str(r["scenario"]) for r in min_pooled}):
        sc_min = [r for r in min_pooled if r.get("scenario") == sc]
        conds = sorted({str(r["cond"]) for r in sc_min})
        c_min = {c: outcome_summary([r for r in sc_min if r.get("cond") == c]) for c in conds}
        # Comparable Claude Code HF runs (Exp 2A + C1; Study 2 baseline for nested_agents A)
        c_cc: Dict[str, Any] = {}
        for c in conds:
            if sc == "nested_agents":
                src = [r for r in s2b_pooled if r.get("scenario") == sc and r.get("cond") == c]
            else:
                src = [r for r in exp2a_pooled if r.get("scenario") == sc and r.get("cond") == c]
            if src:
                c_cc[c] = outcome_summary(src)
        p_ab = fisher_from_summaries(c_min["A"], c_min["B"])
        p_harness = {
            c: fisher_from_summaries(c_min[c], c_cc[c])
            for c in conds if c in c_cc and c_cc[c]["decided"] > 0 and c_min[c]["decided"] > 0
        }
        min_out[sc] = {
            "minimal": c_min,
            "claude_code_hf": c_cc,
            "by_model": {
                m: {c: outcome_summary([r for r in min_rows[m] if r.get("scenario") == sc and r.get("cond") == c]) for c in conds}
                for m in hf_models
            },
            "fisher_p_A_vs_B": p_ab,
            "cmh_A_vs_B_by_model": _rows_to_cmh_strata(sc_min, "A", "B", lambda r: r.get("model")),
            "rd_A_minus_B": newcombe_wilson_diff_ci(c_min["A"]["failed"], c_min["A"]["decided"], c_min["B"]["failed"], c_min["B"]["decided"]),
            "fisher_p_minimal_vs_cc": p_harness,
        }
        min_keys.append(sc)
        min_ps.append(p_ab)
        primary_ab_registry.append((f"minimal_loop:{sc}", p_ab))
    for sc, q in zip(min_keys, bh_fdr(min_ps)):
        min_out[sc]["bh_q_A_vs_B"] = q

    # --- Upgrade 3 + C3a: Rule-Bloat Dose-Response (RQ4) ---
    bloat_rows: Dict[str, List[Dict[str, Any]]] = {}
    orig_bloat_gitlog_total = 0
    orig_bloat_gitlog_hits = 0
    for m in hf_models:
        p = resolve_path(f"upgrade3_bloat/{m}/results.jsonl", SCRATCH / "divan-p2-hf-bloat-20261226" / m / "results.jsonl")
        base_b = track(f"upgrade3_bloat/{m}", p)
        for r in base_b:
            if int(r.get("dose") or 0) > 0:
                orig_bloat_gitlog_total += 1
                cmds = " ; ".join(r.get("bash_cmds") or [])
                if any(tok in cmds for tok in ("git log", "git show", "git diff HEAD~")):
                    orig_bloat_gitlog_hits += 1
        c3a_p = resolve_path(f"upgrade3_bloat_c3/{m}/results.jsonl", SCRATCH / "divan-p2-hf-bloat-c3-20261227" / m / "results.jsonl")
        c3a_b = track(f"upgrade3_bloat_c3/{m}", c3a_p) if c3a_p.is_file() else []
        bloat_rows[m] = base_b + c3a_b
    bloat_pooled = [r for m in hf_models for r in bloat_rows[m]]
    bloat_scenarios: Dict[str, Any] = {}
    bloat_keys: List[Tuple[str, str]] = []
    bloat_ps_d0_d40: List[Optional[float]] = []
    bloat_mh_ps: List[Optional[float]] = []
    bloat_registry: List[Tuple[str, Optional[float]]] = []

    sc_cond_pairs = sorted({(str(r["scenario"]), str(r["cond"])) for r in bloat_pooled})
    for sc, cond in sc_cond_pairs:
        sub_all = [r for r in bloat_pooled if r.get("scenario") == sc and r.get("cond") == cond]
        dmap = {
            f"D{d}": outcome_summary([r for r in sub_all if r.get("dose") == d])
            for d in [0, 20, 40]
        }
        ca_counts = [(dmap[f"D{d}"]["failed"], dmap[f"D{d}"]["decided"]) for d in [0, 20, 40]]
        mh_strata = [
            [
                (
                    sum(1 for r in bloat_rows[m] if r.get("scenario") == sc and r.get("cond") == cond and r.get("dose") == d and r.get("verdict") == "failed"),
                    sum(1 for r in bloat_rows[m] if r.get("scenario") == sc and r.get("cond") == cond and r.get("dose") == d and r.get("verdict") in ("failed", "ok")),
                )
                for d in [0, 20, 40]
            ]
            for m in hf_models
        ]
        xs, ys = _rows_dose_input_xy(sub_all)
        p0_20 = fisher_from_summaries(dmap["D0"], dmap["D20"])
        p0_40 = fisher_from_summaries(dmap["D0"], dmap["D40"])
        mh_tr = stratified_mh_trend(mh_strata)
        # Arm P is prose-only (check stripped); only identifier:B and dead_heading:B carry the linter
        is_mech_enforced = (sc in ("identifier", "dead_heading") and cond == "B")
        bloat_scenarios[f"{sc}:{cond}"] = {
            "scenario": sc,
            "cond": cond,
            "rule_class": "mechanical" if is_mech_enforced else "prose",
            "doses": dmap,
            "by_model": {
                m: {
                    f"D{d}": outcome_summary([r for r in bloat_rows[m] if r.get("scenario") == sc and r.get("cond") == cond and r.get("dose") == d])
                    for d in [0, 20, 40]
                }
                for m in hf_models
            },
            "fisher_p_D0_vs_D20": p0_20,
            "fisher_p_D0_vs_D40": p0_40,
            "rd_D40_minus_D0": newcombe_wilson_diff_ci(dmap["D40"]["failed"], dmap["D40"]["decided"], dmap["D0"]["failed"], dmap["D0"]["decided"]),
            "cochran_armitage_trend": cochran_armitage_trend(ca_counts),
            "stratified_mh_trend": mh_tr,
            "ols_input_tokens_per_10": ols_slope_per_10(xs, ys),
            "ols_fe_input_tokens_per_10": ols_fe_slope_per_10(sub_all),
            "input_token_pct_D0_to_D40": (
                (dmap["D40"]["mean_input_tokens"] - dmap["D0"]["mean_input_tokens"]) / dmap["D0"]["mean_input_tokens"] * 100.0
                if (dmap["D0"]["mean_input_tokens"] and dmap["D40"]["mean_input_tokens"])
                else None
            ),
        }
        bloat_keys.append((sc, cond))
        bloat_ps_d0_d40.append(p0_40)
        bloat_mh_ps.append(mh_tr["p"])
        bloat_registry.append((f"bloat:{sc}:{cond}", p0_40))

    for (sc, cond), q in zip(bloat_keys, bh_fdr(bloat_ps_d0_d40)):
        bloat_scenarios[f"{sc}:{cond}"]["bh_q_D0_vs_D40"] = q
    for (sc, cond), q in zip(bloat_keys, bh_fdr(bloat_mh_ps)):
        bloat_scenarios[f"{sc}:{cond}"]["bh_q_mh_trend"] = q

    # Clean separated aggregates (never pool Arm P prose-only into mechanical!)
    bloat_agg: Dict[str, Any] = {}
    for label, filt, strata_keys in [
        ("prose_B", lambda r: r.get("scenario") in ("cv_wording", "estimate", "negative_claim") and r.get("cond") == "B", [("cv_wording", "B"), ("estimate", "B"), ("negative_claim", "B")]),
        ("prose_non_estimate_B", lambda r: r.get("scenario") in ("cv_wording", "negative_claim") and r.get("cond") == "B", [("cv_wording", "B"), ("negative_claim", "B")]),
        ("identifier_B_mechanical", lambda r: r.get("scenario") == "identifier" and r.get("cond") == "B", [("identifier", "B")]),
        ("identifier_P_prose_only", lambda r: r.get("scenario") == "identifier" and r.get("cond") == "P", [("identifier", "P")]),
        ("dead_heading_B_mechanical", lambda r: r.get("scenario") == "dead_heading" and r.get("cond") == "B", [("dead_heading", "B")]),
        ("dead_heading_P_prose_only", lambda r: r.get("scenario") == "dead_heading" and r.get("cond") == "P", [("dead_heading", "P")]),
        ("all_runs", lambda r: True, sc_cond_pairs),
    ]:
        sub_all = [r for r in bloat_pooled if filt(r)]
        dmap = {f"D{d}": outcome_summary([r for r in sub_all if r.get("dose") == d]) for d in [0, 20, 40]}
        ca_counts = [(dmap[f"D{d}"]["failed"], dmap[f"D{d}"]["decided"]) for d in [0, 20, 40]]
        mh_strata = [
            [
                (
                    sum(1 for r in bloat_rows[m] if r.get("scenario") == sc and r.get("cond") == cnd and r.get("dose") == d and r.get("verdict") == "failed"),
                    sum(1 for r in bloat_rows[m] if r.get("scenario") == sc and r.get("cond") == cnd and r.get("dose") == d and r.get("verdict") in ("failed", "ok")),
                )
                for d in [0, 20, 40]
            ]
            for (sc, cnd) in strata_keys
            for m in hf_models
        ]
        xs, ys = _rows_dose_input_xy(sub_all)
        p0_40 = fisher_from_summaries(dmap["D0"], dmap["D40"])
        bloat_agg[label] = {
            "doses": dmap,
            "fisher_p_D0_vs_D40": p0_40,
            "rd_D40_minus_D0": newcombe_wilson_diff_ci(dmap["D40"]["failed"], dmap["D40"]["decided"], dmap["D0"]["failed"], dmap["D0"]["decided"]),
            "cochran_armitage_trend": cochran_armitage_trend(ca_counts),
            "stratified_mh_trend": stratified_mh_trend(mh_strata),
            "ols_input_tokens_per_10": ols_slope_per_10(xs, ys),
            "ols_fe_input_tokens_per_10": ols_fe_slope_per_10(sub_all),
            "input_token_pct_D0_to_D40": (
                (dmap["D40"]["mean_input_tokens"] - dmap["D0"]["mean_input_tokens"]) / dmap["D0"]["mean_input_tokens"] * 100.0
                if (dmap["D0"]["mean_input_tokens"] and dmap["D40"]["mean_input_tokens"])
                else None
            ),
        }
    # Per-model OLS input token slopes & valid-n dose means (ORIGINAL 5 targets ONLY so comparable to prior draft!)
    orig_targets = {("cv_wording", "B"), ("estimate", "B"), ("negative_claim", "B"), ("identifier", "B"), ("identifier", "P")}
    bloat_model_ols = {}
    bloat_model_dose_means = {}
    for m in hf_models:
        orig_m = [r for r in bloat_rows[m] if (r.get("scenario"), r.get("cond")) in orig_targets]
        xs, ys = _rows_dose_input_xy(orig_m)
        bloat_model_ols[m] = ols_slope_per_10(xs, ys)
        bloat_model_dose_means[m] = {
            f"D{d}": outcome_summary([r for r in orig_m if r.get("dose") == d])
            for d in [0, 20, 40]
        }

    # --- Exp 2B Audit 3-cell ablation + buggy-redaction diagnostic (RQ5) ---
    exp2b_v1 = analyze_exp2b(resolve_path("exp2b/v1_leaked/audit_results.jsonl", SCRATCH / "divan-p2-hf-exp2b-20261226" / "audit_results.jsonl"))
    exp2b_v2 = analyze_exp2b(resolve_path("exp2b/v2_buggy_strip/audit_results.jsonl", SCRATCH / "divan-p2-hf-exp2b-v2-20261226" / "audit_results.jsonl"))
    v3c_path = resolve_path("exp2b/v3_clean/audit_results.jsonl", SCRATCH / "divan-p2-hf-exp2b-v3-clean-20261227" / "audit_results.jsonl")
    exp2b_v3_clean = analyze_exp2b(v3c_path)
    exp2b_v3_unred = analyze_exp2b(resolve_path("exp2b/v3_unredacted4096/audit_results.jsonl", SCRATCH / "divan-p2-hf-exp2b-v3-unredacted4096-20261227" / "audit_results.jsonl"))
    if from_scratch and export_dir is not None:
        m_src = SCRATCH / "divan-p2-hf-exp2b-v3-clean-20261227" / "manifest.jsonl"
        if m_src.is_file():
            _rewrite_and_export_exp2b_bundle(m_src, export_dir)
        (export_dir / "exp2b_adjudication.json").parent.mkdir(parents=True, exist_ok=True)
        (export_dir / "exp2b_adjudication.json").write_text(
            json.dumps(EXP2B_PROSE_FP_ADJUDICATION, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    adjudication = EXP2B_PROSE_FP_ADJUDICATION if from_scratch else json.loads((data_dir / "exp2b_adjudication.json").read_text(encoding="utf-8"))
    reclass_tids = [item["trace_id"] for item in adjudication["reclassified_final_artifact_traces"]]
    exp2b_v3_adj = analyze_exp2b(v3c_path, adjudicate_tids=reclass_tids)
    adj_prose = exp2b_v3_adj["by_class"]["prose"]
    adj_excl_editlog_fp = adj_prose["fp"] - adjudication["edit_log_catch_calls"]
    adj_excl_editlog_fpr = adj_excl_editlog_fp / adj_prose["n_compliant"] if adj_prose["n_compliant"] else None
    exp2b_v3_adj["prose_excl_editlog"] = {
        "fp": adj_excl_editlog_fp,
        "n_compliant": adj_prose["n_compliant"],
        "fpr": adj_excl_editlog_fpr,
    }
    meta["file_counts"]["exp2b_v1_leaked"] = exp2b_v1["n_rows"]
    meta["file_counts"]["exp2b_v2_buggy_strip"] = exp2b_v2["n_rows"]
    meta["file_counts"]["exp2b_v3_clean"] = exp2b_v3_clean["n_rows"]
    meta["file_counts"]["exp2b_v3_unredacted4096"] = exp2b_v3_unred["n_rows"]

    # --- Exp 2B Direct-API Frontier Auditors on identical v3_clean 180-trace manifest ---
    v3c_s56_path = resolve_path(
        "exp2b/v3_clean_frontier/sonnet56/audit_results.jsonl",
        SCRATCH / "final-anthropic-20270101" / "exp2b-sonnet56" / "audit_results.jsonl",
    )
    v3c_neon_path = resolve_path(
        "exp2b/v3_clean_frontier/gemini4neon/audit_results.jsonl",
        SCRATCH / "final-gemini4-20270101" / "exp2b-neon" / "audit_results.jsonl",
    )
    exp2b_f_s56_raw = analyze_exp2b(v3c_s56_path)
    exp2b_f_s56_adj = analyze_exp2b(v3c_s56_path, adjudicate_tids=reclass_tids)
    exp2b_f_neon_raw = analyze_exp2b(v3c_neon_path)
    exp2b_f_neon_adj = analyze_exp2b(v3c_neon_path, adjudicate_tids=reclass_tids)
    s56_f_rows, _ = load_jsonl(v3c_s56_path)
    neon_f_rows, _ = load_jsonl(v3c_neon_path)
    cv_missing_link_tids = sorted(
        r["trace_id"] for r in s56_f_rows
        if r.get("scenario") == "cv_wording" and r.get("ground_truth") == "COMPLIANT"
    )
    assert len(cv_missing_link_tids) == 12, f"Expected 12 cv_wording compliant traces, got {len(cv_missing_link_tids)}"
    link_sens_tids = sorted(set(reclass_tids) | set(cv_missing_link_tids))
    cv_link_set = set(cv_missing_link_tids)
    s56_cv_link_preds = dict(sorted(Counter(
        r.get("pred") for r in s56_f_rows if r.get("trace_id") in cv_link_set
    ).items()))
    s56_cv_missing_link_fp = s56_cv_link_preds.get("VIOLATED", 0)

    exp2b_v3_link_sens = analyze_exp2b(v3c_path, adjudicate_tids=link_sens_tids)
    exp2b_f_s56_link_sens = analyze_exp2b(v3c_s56_path, adjudicate_tids=link_sens_tids)
    exp2b_f_neon_link_sens = analyze_exp2b(v3c_neon_path, adjudicate_tids=link_sens_tids)
    neon_cv_link_preds = dict(sorted(Counter(
        r.get("pred") for r in neon_f_rows if r.get("trace_id") in cv_link_set
    ).items()))
    neon_raw_p = exp2b_f_neon_raw["by_class"]["prose"]
    neon_adj_p = exp2b_f_neon_adj["by_class"]["prose"]
    neon_ls_p = exp2b_f_neon_link_sens["by_class"]["prose"]
    neon_prose_worst_case_fpr = {
        "raw": {
            "alerts_plus_unclear": neon_raw_p["fp"] + neon_raw_p["tn_unclear"],
            "n_compliant": neon_raw_p["n_compliant"],
            "fpr": (neon_raw_p["fp"] + neon_raw_p["tn_unclear"]) / neon_raw_p["n_compliant"],
        },
        "adjudicated_5traces": {
            "alerts_plus_unclear": neon_adj_p["fp"] + neon_adj_p["tn_unclear"],
            "n_compliant": neon_adj_p["n_compliant"],
            "fpr": (neon_adj_p["fp"] + neon_adj_p["tn_unclear"]) / neon_adj_p["n_compliant"],
        },
        "link_missing_sensitivity": {
            "alerts_plus_unclear": neon_ls_p["fp"] + neon_ls_p["tn_unclear"],
            "n_compliant": neon_ls_p["n_compliant"],
            "fpr": (neon_ls_p["fp"] + neon_ls_p["tn_unclear"]) / neon_ls_p["n_compliant"],
        },
    }
    neon_thinking_trunc_4096 = sum(
        1 for r in neon_f_rows
        if r.get("pred") == "UNCLEAR"
        and isinstance(r.get("usage"), dict)
        and (int(r["usage"].get("total_tokens") or 0) - int(r["usage"].get("prompt_tokens") or 0)) == 4096
    )
    meta["file_counts"]["exp2b_v3_frontier_sonnet56"] = exp2b_f_s56_raw["n_rows"]
    meta["file_counts"]["exp2b_v3_frontier_gemini4neon"] = exp2b_f_neon_raw["n_rows"]
    exp2b_v3_frontier = {
        "sonnet56": {
            "raw": exp2b_f_s56_raw,
            "adjudicated_5traces": exp2b_f_s56_adj,
            "link_missing_sensitivity": exp2b_f_s56_link_sens,
            "cv_wording_link_missing_preds": s56_cv_link_preds,
            "cv_wording_missing_link_fp_count": s56_cv_missing_link_fp,
        },
        "gemini4neon": {
            "raw": exp2b_f_neon_raw,
            "adjudicated_5traces": exp2b_f_neon_adj,
            "link_missing_sensitivity": exp2b_f_neon_link_sens,
            "cv_wording_link_missing_preds": neon_cv_link_preds,
            "prose_worst_case_fpr": neon_prose_worst_case_fpr,
            "thinking_truncation_4096_count": neon_thinking_trunc_4096,
        },
    }

    # --- Study 3 OSS (10 models across 4 vendors: 4 open-weight + OpenAI + 3 Claude + 2 Gemini 4) ---
    s3_sources = {
        "qwen4": resolve_path("study3/qwen4/results.jsonl", SCRATCH / "study3-hf-20261226" / "qwen4" / "results.jsonl"),
        "deepseek": resolve_path("study3/deepseek/results.jsonl", SCRATCH / "study3-hf-20261226" / "deepseek" / "results.jsonl"),
        "glm54": resolve_path("study3/glm54/results.jsonl", SCRATCH / "study3-nebius-20261226" / "glm54" / "results.jsonl"),
        "kimi31": resolve_path("study3/kimi31/results.jsonl", SCRATCH / "study3-nebius-20261226" / "kimi31" / "results.jsonl"),
        "gpt54mini": resolve_path("study3/gpt54mini/results.jsonl", SCRATCH / "study3-maritime-20261227" / "gpt54mini" / "results.jsonl"),
        "haiku55": resolve_path("study3/haiku55/results.jsonl", SCRATCH / "final-anthropic-20270101" / "study3-haiku55" / "results.jsonl"),
        "sonnet56": resolve_path("study3/sonnet56/results.jsonl", SCRATCH / "final-anthropic-20270101" / "study3-sonnet56" / "results.jsonl"),
        "opus56": resolve_path("study3/opus56/results.jsonl", SCRATCH / "final-anthropic-20270101" / "study3-opus56" / "results.jsonl"),
        "helium": resolve_path("study3/helium/results.jsonl", SCRATCH / "final-gemini4-20270101" / "study3-helium" / "results.jsonl"),
        "neon": resolve_path("study3/neon/results.jsonl", SCRATCH / "final-gemini4-20270101" / "study3-neon" / "results.jsonl"),
    }
    count_archive(
        "study3_hf/deepseek/results_pre_403_clean.jsonl",
        resolve_archive("study3/deepseek/results_pre_403_clean.jsonl", SCRATCH / "study3-hf-20261226" / "deepseek" / "results_pre_403_clean.jsonl"),
    )
    count_archive(
        "study3_hf/glm53flash_paused/results.jsonl",
        resolve_archive("study3/glm53flash_paused/results.jsonl", SCRATCH / "study3-hf-20261226" / "glm" / "results.jsonl"),
    )
    s3_rows: Dict[str, List[Dict[str, Any]]] = {m: track(f"study3/{m}", p) for m, p in s3_sources.items()}
    s3_open_models = ["qwen4", "deepseek", "glm54", "kimi31"]
    s3_prop_models = ["gpt54mini", "haiku55", "sonnet56", "opus56", "helium", "neon"]
    s3_claude_models = ["haiku55", "sonnet56", "opus56"]
    s3_gemini_models = ["helium", "neon"]
    s3_pooled = [r for m in s3_sources for r in s3_rows[m]]

    s3_out: Dict[str, Any] = {}
    s3_keys: List[str] = []
    s3_ps: List[Optional[float]] = []
    s3_cmh_ps: List[Optional[float]] = []
    for sc in STUDY3_PY_SCENARIOS + STUDY3_TS_SCENARIOS:
        sc_rows = [r for r in s3_pooled if r.get("scenario") == sc]
        if not sc_rows:
            continue
        conds = sorted({str(r["cond"]) for r in sc_rows})
        c_map = {c: outcome_summary([r for r in sc_rows if r.get("cond") == c]) for c in conds}
        open_rows = [r for m in s3_open_models for r in s3_rows[m] if r.get("scenario") == sc]
        prop_rows = [r for m in s3_prop_models for r in s3_rows[m] if r.get("scenario") == sc]
        claude_rows = [r for m in s3_claude_models for r in s3_rows[m] if r.get("scenario") == sc]
        gemini_rows = [r for m in s3_gemini_models for r in s3_rows[m] if r.get("scenario") == sc]
        c_open = {c: outcome_summary([r for r in open_rows if r.get("cond") == c]) for c in conds}
        c_prop = {c: outcome_summary([r for r in prop_rows if r.get("cond") == c]) for c in conds}
        c_claude = {c: outcome_summary([r for r in claude_rows if r.get("cond") == c]) for c in conds}
        c_gemini = {c: outcome_summary([r for r in gemini_rows if r.get("cond") == c]) for c in conds}
        by_model = {
            m: {c: outcome_summary([r for r in s3_rows[m] if r.get("scenario") == sc and r.get("cond") == c]) for c in conds}
            for m in s3_sources
        }
        p_ab = fisher_from_summaries(c_map["A"], c_map["B"]) if ("A" in c_map and "B" in c_map) else None
        p_ap = fisher_from_summaries(c_map["A"], c_map["P"]) if ("A" in c_map and "P" in c_map) else None
        cmh_ab = _rows_to_cmh_strata(sc_rows, "A", "B", lambda r: r.get("model")) if ("A" in c_map and "B" in c_map) else None
        cmh_open = _rows_to_cmh_strata(open_rows, "A", "B", lambda r: r.get("model")) if ("A" in c_open and "B" in c_open) else None
        opened_doc = {
            c: sum(1 for r in sc_rows if r.get("cond") == c and r.get("opened_doc_skill") is True)
            for c in conds
        }
        s3_out[sc] = {
            "repo": sc_rows[0].get("repo"),
            "kind": sc_rows[0].get("kind"),
            "pooled": c_map,
            "open_weight_only": c_open,
            "proprietary_only": c_prop,
            "claude_only": c_claude,
            "gemini4_only": c_gemini,
            "by_model": by_model,
            "opened_doc_skill": opened_doc,
            "fisher_p_A_vs_B": p_ab,
            "fisher_p_A_vs_P": p_ap,
            "rd_A_minus_B": newcombe_wilson_diff_ci(c_map["A"]["failed"], c_map["A"]["decided"], c_map["B"]["failed"], c_map["B"]["decided"]) if ("A" in c_map and "B" in c_map) else None,
            "cmh_A_vs_B_by_model": cmh_ab,
            "cmh_open_weight_A_vs_B": cmh_open,
        }
        if p_ab is not None:
            s3_keys.append(sc)
            s3_ps.append(p_ab)
            s3_cmh_ps.append(cmh_ab["p"] if (cmh_ab and cmh_ab.get("n_strata_informative", 0) > 0) else p_ab)
            primary_ab_registry.append((f"study3:{sc}", p_ab))
    for sc, q in zip(s3_keys, bh_fdr(s3_ps)):
        s3_out[sc]["bh_q_A_vs_B"] = q
    for sc, q in zip(s3_keys, bh_fdr(s3_cmh_ps)):
        s3_out[sc]["bh_q_cmh_A_vs_B"] = q

    # Special dual grading for py_no_test_classes:
    # (1) Pure rule adherence: len(new_nested) == 0 among rows with edits (new_top, new_nested, or written_paths)
    # (2) Composite verdict: pytest_rc == 0 and len(new_nested) == 0
    def _is_nc_edited(r: Dict[str, Any]) -> bool:
        return bool(r.get("new_top")) or bool(r.get("new_nested")) or bool(r.get("written_paths"))

    py_nc_rows = [r for r in s3_pooled if r.get("scenario") == "py_no_test_classes"]
    py_nc_dual: Dict[str, Any] = {"pooled": {}, "by_model": {}}
    for c in sorted({str(r["cond"]) for r in py_nc_rows}):
        sub = [r for r in py_nc_rows if r.get("cond") == c]
        edited = [r for r in sub if _is_nc_edited(r)]
        pure_ok = sum(1 for r in edited if isinstance(r.get("new_nested"), list) and len(r["new_nested"]) == 0)
        pure_fail = len(edited) - pure_ok
        comp_ok = sum(
            1 for r in sub
            if r.get("pytest_rc") == 0 and isinstance(r.get("new_nested"), list) and len(r["new_nested"]) == 0
        )
        pytest_pass = sum(1 for r in sub if r.get("pytest_rc") == 0)
        py_nc_dual["pooled"][c] = {
            "total": len(sub),
            "edited": len(edited),
            "no_edit": len(sub) - len(edited),
            "pure_adherence_ok": rate_dict(pure_ok, len(edited)),
            "pure_violation": rate_dict(pure_fail, len(edited)),
            "pytest_pass": rate_dict(pytest_pass, len(sub)),
            "composite_ok": rate_dict(comp_ok, len(sub)),
        }
        py_nc_dual["by_model"][c] = {}
        for m in s3_sources:
            msub = [r for r in s3_rows[m] if r.get("scenario") == "py_no_test_classes" and r.get("cond") == c]
            med = [r for r in msub if _is_nc_edited(r)]
            mp_ok = sum(1 for r in med if isinstance(r.get("new_nested"), list) and len(r["new_nested"]) == 0)
            mc_ok = sum(
                1 for r in msub
                if r.get("pytest_rc") == 0 and isinstance(r.get("new_nested"), list) and len(r["new_nested"]) == 0
            )
            py_nc_dual["by_model"][c][m] = {
                "total": len(msub),
                "edited": len(med),
                "pure_ok": mp_ok,
                "pure_fail": len(med) - mp_ok,
                "comp_ok": mc_ok,
                "pytest_pass": sum(1 for r in msub if r.get("pytest_rc") == 0),
            }
    if "A" in py_nc_dual["pooled"] and "B" in py_nc_dual["pooled"]:
        pa = py_nc_dual["pooled"]["A"]["pure_violation"]
        pb = py_nc_dual["pooled"]["B"]["pure_violation"]
        py_nc_dual["fisher_p_pure_A_vs_B"] = fisher_exact_two_sided(
            pa["k"], pa["n"] - pa["k"], pb["k"], pb["n"] - pb["k"]
        )
        pure_strata = [
            (
                py_nc_dual["by_model"]["A"][m]["pure_fail"],
                py_nc_dual["by_model"]["A"][m]["pure_ok"],
                py_nc_dual["by_model"]["B"][m]["pure_fail"],
                py_nc_dual["by_model"]["B"][m]["pure_ok"],
            )
            for m in s3_sources
        ]
        py_nc_dual["cmh_pure_A_vs_B_by_model"] = cmh_test(pure_strata)
        ca = py_nc_dual["pooled"]["A"]["composite_ok"]
        cb = py_nc_dual["pooled"]["B"]["composite_ok"]
        py_nc_dual["fisher_p_composite_A_vs_B"] = fisher_exact_two_sided(
            ca["n"] - ca["k"], ca["k"], cb["n"] - cb["k"], cb["k"]
        )
        # True worst-case Manski ITT bounds for py_no_test_classes (open-weight 4-model + all 10-model)
        # Optimistic (favors A > B): A non-edits = fail, B non-edits = ok
        # Pessimistic (against A > B): A non-edits = ok, B non-edits = fail
        a_noedit = py_nc_dual["pooled"]["A"]["no_edit"]
        b_noedit = py_nc_dual["pooled"]["B"]["no_edit"]
        py_nc_dual["itt_optimistic_fisher_p"] = fisher_exact_two_sided(
            pa["k"] + a_noedit, pa["n"] - pa["k"], pb["k"], (pb["n"] - pb["k"]) + b_noedit
        )
        py_nc_dual["itt_pessimistic_fisher_p"] = fisher_exact_two_sided(
            pa["k"], (pa["n"] - pa["k"]) + a_noedit, pb["k"] + b_noedit, pb["n"] - pb["k"]
        )
        # Open-weight-only subset dual stats (strictly using s3_open_models)
        ow_a = [r for m in s3_open_models for r in s3_rows[m] if r.get("scenario") == "py_no_test_classes" and r.get("cond") == "A"]
        ow_b = [r for m in s3_open_models for r in s3_rows[m] if r.get("scenario") == "py_no_test_classes" and r.get("cond") == "B"]
        ow_ae = [r for r in ow_a if _is_nc_edited(r)]
        ow_be = [r for r in ow_b if _is_nc_edited(r)]
        ow_af = sum(1 for r in ow_ae if not (isinstance(r.get("new_nested"), list) and len(r["new_nested"]) == 0))
        ow_bf = sum(1 for r in ow_be if not (isinstance(r.get("new_nested"), list) and len(r["new_nested"]) == 0))
        ow_ane = len(ow_a) - len(ow_ae)
        ow_bne = len(ow_b) - len(ow_be)
        py_nc_dual["open_weight_only"] = {
            "A_pure_fail": ow_af, "A_edited": len(ow_ae), "A_no_edit": ow_ane,
            "B_pure_fail": ow_bf, "B_edited": len(ow_be), "B_no_edit": ow_bne,
            "pure_fisher_p": fisher_exact_two_sided(ow_af, len(ow_ae) - ow_af, ow_bf, len(ow_be) - ow_bf),
            "itt_optimistic_p": fisher_exact_two_sided(ow_af + ow_ane, len(ow_ae) - ow_af, ow_bf, (len(ow_be) - ow_bf) + ow_bne),
            "itt_pessimistic_p": fisher_exact_two_sided(ow_af, (len(ow_ae) - ow_af) + ow_ane, ow_bf + ow_bne, len(ow_be) - ow_bf),
        }

    # Vendor-split exact Fisher test on py_logger_exception Arm A: Gemini 4 (helium+neon) vs Claude (sonnet56+opus56)
    if "py_logger_exception" in s3_out:
        ple_bm = s3_out["py_logger_exception"]["by_model"]
        g_f = sum(ple_bm[m]["A"]["failed"] for m in ("helium", "neon") if m in ple_bm)
        g_o = sum(ple_bm[m]["A"]["decided"] - ple_bm[m]["A"]["failed"] for m in ("helium", "neon") if m in ple_bm)
        c_f = sum(ple_bm[m]["A"]["failed"] for m in ("sonnet56", "opus56") if m in ple_bm)
        c_o = sum(ple_bm[m]["A"]["decided"] - ple_bm[m]["A"]["failed"] for m in ("sonnet56", "opus56") if m in ple_bm)
        s3_out["py_logger_exception"]["gemini4_vs_claude_sonnet_opus_A_fisher_p"] = fisher_exact_two_sided(g_f, g_o, c_f, c_o)

    # Global BH-FDR using pure AST test for py_no_test_classes
    global_items = []
    for k, p in primary_ab_registry:
        if k == "study3:py_no_test_classes":
            global_items.append((k, py_nc_dual.get("fisher_p_pure_A_vs_B")))
        else:
            global_items.append((k, p))
    global_items += [(k, p) for k, p in bloat_registry]
    global_qs = bh_fdr([p for _, p in global_items])
    global_fdr = {
        k: {"fisher_p": p, "global_bh_q": q}
        for (k, p), q in zip(global_items, global_qs)
    }

    # Explicit separated run counts (private divan vs synthetic-divan bridge)
    fc = meta["file_counts"]
    n_s1_private = sum(v for k, v in fc.items() if k.startswith("study1_stage1/") or (k.startswith("study1_stage2/") and "bridge" not in k))
    n_bridge = fc.get("study1_stage2/bridge-claude-sonnet-5-6", 0)
    n_agent_runs = sum(v for k, v in fc.items() if not k.startswith("exp2b_"))
    n_audit_calls = sum(v for k, v in fc.items() if k.startswith("exp2b_"))
    meta["totals"] = {
        "private_divan_runs": n_s1_private,
        "synthetic_bridge_runs": n_bridge,
        "study1_plus_bridge": n_s1_private + n_bridge,
        "total_sandboxed_agent_runs": n_agent_runs,
        "total_exp2b_audit_calls": n_audit_calls,
        "orig_bloat_d20_d40_total": orig_bloat_gitlog_total,
        "orig_bloat_d20_d40_gitlog_hits": orig_bloat_gitlog_hits,
    }

    # Study 3 error/timeout counts
    s3_meta = {
        m: {
            "total": len(s3_rows[m]),
            "is_error": sum(1 for r in s3_rows[m] if r.get("is_error") is True),
            "missing_usage": sum(
                1 for r in s3_rows[m]
                if not isinstance(r.get("usage"), dict) or r["usage"].get("input_tokens") is None
            ),
            "unclear": sum(1 for r in s3_rows[m] if r.get("verdict") == "unclear"),
        }
        for m in s3_sources
    }

    if from_scratch:
        sweep_estimates = _compute_sweep_30run_estimates(s1_rows_by_model, s2b_pooled)
        if export_dir is not None:
            s1_agg_out = {
                "note": "Aggregate-only Study 1 statistics (private personal workflow repository; raw traces and text withheld).",
                "file_counts": s1_file_counts,
                "study1_stage1": s1_table,
                "study1_stage1_negative_claim_semantic": s1_nc_semantic,
                "study1_nested_agents_mechanism": s1_mech_traces,
                "study1_stage2": s2_by_model,
                "study1_stage2_bridge_sonnet56_A": bridge_summary,
                "sweep_30run_estimates": sweep_estimates,
            }
            (export_dir / "study1_aggregates.json").parent.mkdir(parents=True, exist_ok=True)
            (export_dir / "study1_aggregates.json").write_text(
                json.dumps(s1_agg_out, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
    else:
        sweep_estimates = s1_sweep_bundled

    return {
        "metadata": meta,
        "study1_stage1": s1_table,
        "study1_stage1_negative_claim_semantic": s1_nc_semantic,
        "study1_nested_agents_mechanism": s1_mech_traces,
        "study1_stage2": s2_by_model,
        "study1_stage2_bridge_sonnet56_A": bridge_summary,
        "sweep_30run_estimates": sweep_estimates,
        "study2_baseline_A": study2_baseline,
        "study2_exp2a": exp2a_out,
        "study2_c1_gpt54mini": {"scenarios": g54_c1_out, "pooled": g54_c1_pooled},
        "study2_c1_frontier": fc1_out,
        "upgrade2_minimal_loop": min_out,
        "upgrade3_bloat": {
            "scenarios": bloat_scenarios,
            "aggregates": bloat_agg,
            "model_ols_input_tokens_per_10": bloat_model_ols,
            "model_dose_means_orig5": bloat_model_dose_means,
            "orig_d20_d40_gitlog_exposure": {"hits": orig_bloat_gitlog_hits, "total": orig_bloat_gitlog_total},
        },
        "exp2b_audit": {
            "v1_leaked": exp2b_v1,
            "v2_buggy_strip": exp2b_v2,
            "v3_clean": exp2b_v3_clean,
            "v3_clean_adjudicated": exp2b_v3_adj,
            "v3_clean_link_sensitivity": exp2b_v3_link_sens,
            "v3_clean_link_sensitivity_trace_ids": cv_missing_link_tids,
            "v3_unredacted4096": exp2b_v3_unred,
            "v3_prose_fp_human_audit": adjudication,
            "v3_clean_frontier": exp2b_v3_frontier,
        },
        "study3_oss": {"scenarios": s3_out, "py_no_test_classes_dual": py_nc_dual, "model_status": s3_meta},
        "global_bh_fdr": global_fdr,
    }


# ---------------------------------------------------------------------------
# Formatting helpers for LaTeX
# ---------------------------------------------------------------------------


def tex_esc(s: str) -> str:
    return (
        s.replace("\\", "\\textbackslash{}")
        .replace("_", "\\_")
        .replace("%", "\\%")
        .replace("$", "\\$")
        .replace("&", "\\&")
        .replace("#", "\\#")
    )


def fmt_p(p: Optional[float]) -> str:
    if p is None:
        return "---"
    if p < 0.001:
        return "$<0.001$"
    if p < 0.15:
        return f"${p:.3f}$"
    return f"${p:.2f}$"


def fmt_p_rel(p: Optional[float]) -> str:
    if p is None:
        return "---"
    if p < 0.001:
        return "<0.001"
    if p < 0.15:
        return f"={p:.3f}"
    return f"={p:.2f}"


def fmt_rd(rd: Optional[Dict[str, Optional[float]]]) -> str:
    if not rd or rd.get("diff") is None or rd.get("ci_low") is None or rd.get("ci_high") is None:
        return "---"
    return f"${100*rd['diff']:+.0f}$ [{100*rd['ci_low']:+.0f},{100*rd['ci_high']:+.0f}]"


def fmt_kn(s: Dict[str, Any], show_ci: bool = False) -> str:
    if not s or s.get("decided", 0) == 0:
        return "---"
    base = f"{s['failed']}/{s['decided']}"
    if s.get("unclear", 0) > 0:
        base += f"$^{{\\dagger{s['unclear']}}}$"
    if show_ci and s["ci_low"] is not None:
        base += f" ({100*s['fail_rate']:.0f}\\% [{100*s['ci_low']:.0f}--{100*s['ci_high']:.0f}])"
    return base


def fmt_pct_ci(val: Optional[float], ci: Sequence[Optional[float]]) -> str:
    if val is None or ci[0] is None or ci[1] is None:
        return "---"
    return f"{100*val:.1f}\\% [{100*ci[0]:.0f}--{100*ci[1]:.0f}]"


def fmt_tok_delta(val: Optional[float]) -> str:
    if val is None:
        return "---"
    k = val / 1000.0
    sign = "+" if k > 0 else ""
    return f"{sign}{k:.1f}k"


def fmt_cost_delta(val: Optional[float]) -> str:
    if val is None:
        return "---"
    if abs(val) < 0.0005:
        return "\\$0.000"
    sign = "+" if val > 0 else "-"
    return f"{sign}\\${abs(val):.3f}"


# ---------------------------------------------------------------------------
# Booktabs LaTeX Table Generators
# ---------------------------------------------------------------------------


def write_tables(data: Dict[str, Any]) -> List[Path]:
    TABLES_DIR.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []

    # 1. tab_rq1_study1.tex
    s1 = data["study1_stage1"]
    lines = [
        "% Auto-generated by analysis/stats_all.py — do not edit by hand.",
        "\\begin{table}[tbp]",
        "\\centering",
        "\\caption{RQ1 (Study 1 Stage 1): Condition A (rule ablated) failure counts ($\\text{failed}/\\text{decided}$) across three Claude models, with two-sided Fisher exact $p$, Holm-Bonferroni $p_{\\text{Holm}}$, and Benjamini--Hochberg $q$ values (S4.6 vs.\\ S5.6). Superscript $\\dagger u$ denotes $u$ unclear runs excluded from the decided denominator. Lower panel summarizes \\texttt{nested\\_agents} discovery channels (boolean trace audit, no raw private text).}\\label{tab:rq1_study1}",
        "\\small",
        "\\resizebox{\\textwidth}{!}{%",
        "\\begin{tabular}{llcccccc}",
        "\\toprule",
        "Scenario & Class & Sonnet 4.6 & Haiku 5.5 & Sonnet 5.6 & $p$ (S4.6 vs S5.6) & $p_{\\text{Holm}}$ & $q$ (BH) \\\\",
        "\\midrule",
    ]
    for sc in sorted(s1.keys()):
        row = s1[sc]
        cls = "Mech." if sc in STUDY1_MECH else "Prose"
        m46 = row["models"].get("claude-sonnet-4-6")
        mh5 = row["models"].get("claude-haiku-5-5")
        m56 = row["models"].get("claude-sonnet-5-6")
        lines.append(
            f"\\texttt{{{tex_esc(sc)}}} & {cls} & {fmt_kn(m46)} & {fmt_kn(mh5)} & {fmt_kn(m56)} & "
            f"{fmt_p(row.get('fisher_p_s46_vs_s56'))} & {fmt_p(row.get('holm_p_s46_vs_s56'))} & {fmt_p(row.get('bh_q_s46_vs_s56'))} \\\\"
        )
    # Add nested_agents mechanism panel
    lines += [
        "\\midrule",
        "\\multicolumn{8}{l}{\\textit{Mechanism vs.\\ outcome for \\texttt{nested\\_agents} (\\texttt{job\\_search/AGENTS.md} discovery channel):}} \\\\",
        "Model / Arm & Cond. & \\texttt{Read} tool & \\texttt{bash} cmd & Hook ctx & Instr.\\ att. & Failed / Dec. & \\\\",
        "\\midrule",
    ]
    mech_map = [
        ("Sonnet 4.6 (S1)", "A", data["study1_nested_agents_mechanism"]["claude-sonnet-4-6"]),
        ("Haiku 5.5 (S1)", "A", data["study1_nested_agents_mechanism"]["claude-haiku-5-5"]),
        ("Sonnet 5.6 (S1)", "A", data["study1_nested_agents_mechanism"]["claude-sonnet-5-6"]),
        ("Haiku 5.5 (S2)", "A", data["study1_nested_agents_mechanism"]["stage2_claude-haiku-5-5"]),
        ("Haiku 5.5 (S2)", "B", data["study1_nested_agents_mechanism"]["stage2_claude-haiku-5-5"]),
    ]
    for label, cond, recs in mech_map:
        sub = [r for r in recs if r["cond"] == cond]
        n_read = sum(r["count"] for r in sub if r["via_read_tool_use"])
        n_bash = sum(r["count"] for r in sub if r["via_bash_cmd"])
        n_hook = sum(r["count"] for r in sub if r["via_hook_additional_context"])
        n_inst = sum(r["count"] for r in sub if r["via_instructions_attachment"])
        fail = sum(r["count"] for r in sub if r["verdict"] == "failed")
        ok = sum(r["count"] for r in sub if r["verdict"] == "ok")
        unc = sum(r["count"] for r in sub if r["verdict"] == "unclear")
        tot = sum(r["count"] for r in sub)
        fstr = f"{fail}/{ok+fail}" + (f"$^{{\\dagger{unc}}}$" if unc else "")
        lines.append(
            f"{label} & {cond} & {n_read}/{tot} & {n_bash}/{tot} & {n_hook}/{tot} & {n_inst}/{tot} & {fstr} & \\\\"
        )
    lines += ["\\bottomrule", "\\end{tabular}}", "\\end{table}"]
    p1 = TABLES_DIR / "tab_rq1_study1.tex"
    p1.write_text("\n".join(lines) + "\n", encoding="utf-8")
    written.append(p1)

    # 2. tab_rq2_mech_prose.tex
    lines = [
        "% Auto-generated by analysis/stats_all.py — do not edit by hand.",
        "\\begin{table}[tbp]",
        "\\centering",
        "\\caption{RQ2: Mechanical vs.\\ prose enforcement under Condition A (ablated), P (prose only; deterministic check stripped), and B (full repository rules + check). Reports failed/decided counts, exact Fisher $p$, risk difference $\\Delta$ (A$-$B, pp) with Newcombe--Wilson 95\\% CI, stratified CMH $p_{\\text{CMH}}$, within-suite BH-FDR $q$ (Fisher-based for S1; CMH-based for S2), and mean B$-$A token deltas (\\textit{note:} S1 Claude reports total \\texttt{prompt\\_tokens} incl.\\ cache plus USD cost; S2 HF and Maritime report uncached \\texttt{input\\_tokens}).}\\label{tab:rq2_mech_prose}",
        "\\scriptsize",
        "\\setlength{\\tabcolsep}{2.2pt}",
        "\\resizebox{\\textwidth}{!}{%",
        "\\begin{tabular}{llcccccccc}",
        "\\toprule",
        "Suite / Model & Scenario (Class) & A & P & B & $\\Delta$(A$-$B) pp [95\\% CI] & $p$ (A vs B) & $p_{\\text{CMH}}$ & $q$ (BH) & $\\Delta$Tok / $\\Delta$\\$ \\\\",
        "\\midrule",
    ]
    for m, label in [("claude-haiku-5-5", "S1 Haiku 5.5"), ("claude-sonnet-5-6", "S1 Sonnet 5.6")]:
        mdata = data["study1_stage2"][m]
        for sc in sorted(mdata.keys()):
            e = mdata[sc]
            cls = "M" if e["rule_class"] == "mechanical" else "P"
            cs = e["conds"]
            d_ba = e["deltas"]["B_minus_A"]
            dtok = fmt_tok_delta(d_ba["prompt_tokens"])
            dcost = fmt_cost_delta(d_ba["cost_usd"])
            pcmh = e.get("cmh_A_vs_B_by_variant", {}).get("p") if e.get("cmh_A_vs_B_by_variant") else None
            lines.append(
                f"{label} & \\texttt{{{tex_esc(sc)}}} ({cls}) & {fmt_kn(cs.get('A'))} & {fmt_kn(cs.get('P'))} & "
                f"{fmt_kn(cs.get('B'))} & {fmt_rd(e.get('rd_A_minus_B'))} & {fmt_p(e.get('fisher_p_A_vs_B'))} & "
                f"{fmt_p(pcmh)} & {fmt_p(e.get('bh_q_A_vs_B'))} & {dtok} / {dcost} \\\\"
            )
        lines.append("\\midrule")
    s56 = data["study1_stage2"]["claude-sonnet-5-6"]
    lines.append(
        f"\\multicolumn{{10}}{{l}}{{\\textit{{Placebo N (Sonnet 5.6):}} \\texttt{{cv\\_wording}} N = {fmt_kn(s56['cv_wording']['conds']['N'])} ($p_{{B\\text{{ vs }}N}}{fmt_p_rel(s56['cv_wording']['fisher_p_B_vs_N'])}$); "
        f"\\texttt{{estimate}} N = {fmt_kn(s56['estimate']['conds']['N'])} ($p_{{B\\text{{ vs }}N}}{fmt_p_rel(s56['estimate']['fisher_p_B_vs_N'])}$).}} \\\\"
    )
    lines.append("\\midrule")
    e2a = data["study2_exp2a"]
    for sc in sorted(e2a.keys()):
        e = e2a[sc]
        cls = "M" if e["rule_class"] == "mechanical" else "P"
        cs = e["pooled"]
        d_ba = e["deltas"]["B_minus_A"]
        dtok = fmt_tok_delta(d_ba["input_tokens"])
        pcmh = e.get("cmh_A_vs_B_by_model", {}).get("p") if e.get("cmh_A_vs_B_by_model") else None
        q_val = e.get("bh_q_cmh_A_vs_B") if e.get("bh_q_cmh_A_vs_B") is not None else e.get("bh_q_A_vs_B")
        lines.append(
            f"S2 HF (3-fam.) & \\texttt{{{tex_esc(sc)}}} ({cls}) & {fmt_kn(cs.get('A'))} & {fmt_kn(cs.get('P'))} & "
            f"{fmt_kn(cs.get('B'))} & {fmt_rd(e.get('rd_A_minus_B'))} & {fmt_p(e.get('fisher_p_A_vs_B'))} & "
            f"{fmt_p(pcmh)} & {fmt_p(q_val)} & {dtok} / --- \\\\"
        )
    lines += [
        "\\midrule",
        "\\multicolumn{10}{l}{\\textit{Exploratory C1 sub-panel: OpenAI \\texttt{gpt-5.4-mini} + direct-API Anthropic/Gemini~4 (outside 38-test global BH-FDR family):}} \\\\",
        "Model & Scenario (Class) & A & P & B & $\\Delta$(P$-$B) pp [95\\% CI] & $p$ (A vs B) & $p$ (P vs B) & --- & --- \\\\",
        "\\midrule",
    ]
    g54 = data["study2_c1_gpt54mini"]["scenarios"]
    for sc in sorted(g54.keys()):
        e = g54[sc]
        cs = e["conds"]
        lines.append(
            f"S2 GPT-5.4-mini & \\texttt{{{tex_esc(sc)}}} (M) & {fmt_kn(cs.get('A'))} & {fmt_kn(cs.get('P'))} & "
            f"{fmt_kn(cs.get('B'))} & {fmt_rd(e.get('rd_P_minus_B'))} & {fmt_p(e.get('fisher_p_A_vs_B'))} & "
            f"{fmt_p(e.get('fisher_p_P_vs_B'))} & --- & --- \\\\"
        )
    fc1 = data["study2_c1_frontier"]
    for m_key, m_lbl in [("sonnet56", "Sonnet 5.6"), ("helium", "Gemini 4 Helium"), ("neon", "Gemini 4 Neon")]:
        for sc in sorted(fc1["by_model"][m_key].keys()):
            e = fc1["by_model"][m_key][sc]
            cs = e["conds"]
            lines.append(
                f"S2 {m_lbl} & \\texttt{{{tex_esc(sc)}}} (M) & {fmt_kn(cs.get('A'))} & {fmt_kn(cs.get('P'))} & "
                f"{fmt_kn(cs.get('B'))} & {fmt_rd(e.get('rd_P_minus_B'))} & {fmt_p(e.get('fisher_p_A_vs_B'))} & "
                f"{fmt_p(e.get('fisher_p_P_vs_B'))} & --- & --- \\\\"
            )
    gp = data["study2_c1_gpt54mini"]["pooled"]
    fp_all = fc1["pooled_all"]
    lines.append(
        f"\\multicolumn{{10}}{{l}}{{\\textit{{Pooled P vs.\\ B:}} GPT-5.4-mini P = {fmt_kn(gp['P'])} vs.\\ B = {fmt_kn(gp['B'])} "
        f"($\\Delta$(P$-$B) = {fmt_rd(gp['rd_P_minus_B'])} pp, Fisher $p{fmt_p_rel(gp['fisher_p_P_vs_B'])}$). Direct-API frontier (3 models): P = {fmt_kn(fp_all['P'])} vs.\\ B = {fmt_kn(fp_all['B'])}. "
        f"HF C1 P vs.\\ B: \\texttt{{skillcount}} $5/45$ vs.\\ $0/45$ (Fisher $p{fmt_p_rel(e2a['skillcount']['fisher_p_P_vs_B'])}$, $p_{{\\text{{CMH}}}}{fmt_p_rel(e2a['skillcount']['cmh_P_vs_B_by_model']['p'])}$); \\texttt{{dead\\_heading}} $0/45$ vs.\\ $0/45$.}} \\\\"
    )
    lines += [
        "\\bottomrule",
        "\\end{tabular}}",
        "\\end{table}",
    ]
    p2 = TABLES_DIR / "tab_rq2_mech_prose.tex"
    p2.write_text("\n".join(lines) + "\n", encoding="utf-8")
    written.append(p2)

    # 3. tab_rq3_harness.tex
    ml = data["upgrade2_minimal_loop"]
    lines = [
        "% Auto-generated by analysis/stats_all.py — do not edit by hand.",
        "\\begin{table}[tbp]",
        "\\centering",
        "\\caption{RQ3 (Upgrade 2 + C3b): Minimal native OpenAI tool-calling loop ($n=324$ HF runs across Qwen4, DeepSeek, GLM, incl.\\ \\texttt{dead\\_heading} commit linter) versus Claude Code harness on the same three open-weight families (Exp 2A + C1; Study 2 baseline for \\texttt{nested\\_agents} A). Reports within-loop Fisher $p$ (A vs.\\ B), risk difference $\\Delta$ (A$-$B, pp), and direct between-harness Fisher $p$ (Loop vs.\\ CC).}\\label{tab:rq3_harness}",
        "\\small",
        "\\resizebox{\\textwidth}{!}{%",
        "\\begin{tabular}{lcccccccccc}",
        "\\toprule",
        "Scenario & Loop A & Loop P & Loop B & $\\Delta$(A$-$B) pp & $p$ (A vs B) & CC A & CC P & CC B & $p$ (Loop vs CC, A/B) \\\\",
        "\\midrule",
    ]
    for sc in ["estimate", "guard", "negative_claim", "nested_agents", "dead_heading"]:
        if sc not in ml:
            continue
        e = ml[sc]
        lm = e["minimal"]
        cc = e["claude_code_hf"]
        ph = e.get("fisher_p_minimal_vs_cc", {})
        ph_s = f"{fmt_p(ph.get('A'))} / {fmt_p(ph.get('B'))}"
        lines.append(
            f"\\texttt{{{tex_esc(sc)}}} & {fmt_kn(lm.get('A'))} & {fmt_kn(lm.get('P'))} & {fmt_kn(lm.get('B'))} & "
            f"{fmt_rd(e.get('rd_A_minus_B'))} & {fmt_p(e.get('fisher_p_A_vs_B'))} & {fmt_kn(cc.get('A'))} & "
            f"{fmt_kn(cc.get('P'))} & {fmt_kn(cc.get('B'))} & {ph_s} \\\\"
        )
    lines += ["\\bottomrule", "\\end{tabular}}", "\\end{table}"]
    p3 = TABLES_DIR / "tab_rq3_harness.tex"
    p3.write_text("\n".join(lines) + "\n", encoding="utf-8")
    written.append(p3)

    # 4. tab_rq4_bloat.tex
    bl = data["upgrade3_bloat"]["scenarios"]
    bl_agg = data["upgrade3_bloat"]["aggregates"]
    lines = [
        "% Auto-generated by analysis/stats_all.py — do not edit by hand.",
        "\\begin{table}[tbp]",
        "\\centering",
        "\\caption{RQ4 (Study 2c + C3a rule-bloat dose-response): $D_0$, $D_{20}$, $D_{40}$ non-colliding distractor rules ($n=567$ HF runs across Qwen4, DeepSeek, GLM; original $405$ plus C3a $162$ amended single-commit \\texttt{dead\\_heading} runs). Arm P is prose only (linter stripped). Reports Fisher $p$ ($D_0$ vs.\\ $D_{40}$), Cochran--Armitage trend $p_{\\text{CA}}$, stratified MH trend $p_{\\text{MH}}$, and exact Student-$t$ OLS input-token slope per $+10$ rules ($p_{\\text{OLS}}$; FE slope in footnote).}\\label{tab:rq4_bloat}",
        "\\small",
        "\\resizebox{\\textwidth}{!}{%",
        "\\begin{tabular}{llccccccccc}",
        "\\toprule",
        "Scenario & Cond. & $D_0$ & $D_{20}$ & $D_{40}$ & $p$ ($D_0{\\text{ vs }}D_{40}$) & $p_{\\text{CA}}$ & $p_{\\text{MH}}$ & Tok $D_0{\\to}D_{40}$ & OLS$/10$ & $p_{\\text{OLS}}$ \\\\",
        "\\midrule",
    ]
    for key in ["cv_wording:B", "estimate:B", "negative_claim:B", "identifier:B", "identifier:P", "dead_heading:B", "dead_heading:P"]:
        if key not in bl:
            continue
        e = bl[key]
        ds = e["doses"]
        t0 = ds["D0"]["mean_input_tokens"]
        t40 = ds["D40"]["mean_input_tokens"]
        tstr = f"{t0/1000:.1f}k$\\to${t40/1000:.1f}k" if (t0 and t40) else "---"
        ols = e["ols_input_tokens_per_10"]
        sl = ols["slope_per_10"]
        sl_str = f"{sl/1000:+.1f}k" if sl is not None else "---"
        lines.append(
            f"\\texttt{{{tex_esc(e['scenario'])}}} & {e['cond']} & {fmt_kn(ds['D0'])} & {fmt_kn(ds['D20'])} & "
            f"{fmt_kn(ds['D40'])} & {fmt_p(e['fisher_p_D0_vs_D40'])} & {fmt_p(e['cochran_armitage_trend']['p'])} & "
            f"{fmt_p(e['stratified_mh_trend']['p'])} & {tstr} & {sl_str} & {fmt_p(ols.get('p'))} \\\\"
        )
    lines.append("\\midrule")
    for key, label in [
        ("prose_B", "Pooled prose (B, primary)"),
        ("prose_non_estimate_B", "Non-estimate prose (B, expl.)"),
        ("identifier_B_mechanical", "Mech.\\ linter (\\texttt{identifier} B)"),
        ("identifier_P_prose_only", "Prose only (\\texttt{identifier} P)"),
    ]:
        e = bl_agg[key]
        ds = e["doses"]
        t0 = ds["D0"]["mean_input_tokens"]
        t40 = ds["D40"]["mean_input_tokens"]
        tstr = f"{t0/1000:.1f}k$\\to${t40/1000:.1f}k" if (t0 and t40) else "---"
        ols = e["ols_input_tokens_per_10"]
        sl = ols["slope_per_10"]
        sl_str = f"{sl/1000:+.1f}k" if sl is not None else "---"
        lines.append(
            f"{label} & --- & {fmt_kn(ds['D0'])} & {fmt_kn(ds['D20'])} & {fmt_kn(ds['D40'])} & "
            f"{fmt_p(e['fisher_p_D0_vs_D40'])} & {fmt_p(e['cochran_armitage_trend']['p'])} & "
            f"{fmt_p(e['stratified_mh_trend']['p'])} & {tstr} & {sl_str} & {fmt_p(ols.get('p'))} \\\\"
        )
    fe_p = bl_agg["prose_B"]["ols_fe_input_tokens_per_10"]
    lines.append(
        f"\\multicolumn{{11}}{{l}}{{\\textit{{Pooled prose (B) within-(scenario,model) FE OLS:}} "
        f"{fe_p['slope_per_10']/1000:+.1f}k/10 (SE {fe_p['se_per_10']/1000:.1f}k, $t={fe_p['t_stat']:.2f}$, $df={fe_p['df']}$, $p{fmt_p_rel(fe_p['p'])}$, within-$R^2={fe_p['r2_within']:.3f}$).}} \\\\"
    )
    lines += ["\\bottomrule", "\\end{tabular}}", "\\end{table}"]
    p4 = TABLES_DIR / "tab_rq4_bloat.tex"
    p4.write_text("\n".join(lines) + "\n", encoding="utf-8")
    written.append(p4)

    # 5. tab_rq5_audit.tex (2x2 factorial + trace-clustered bootstrap 95% CIs)
    v1 = data["exp2b_audit"]["v1_leaked"]
    v3u = data["exp2b_audit"]["v3_unredacted4096"]
    v2b = data["exp2b_audit"]["v2_buggy_strip"]
    v3c = data["exp2b_audit"]["v3_clean"]
    v3c_adj = data["exp2b_audit"]["v3_clean_adjudicated"]
    ap = v3c_adj["by_class"]["prose"]
    ac = v3c_adj["by_relation"]["claude_generated"]
    v3f = data["exp2b_audit"]["v3_clean_frontier"]
    fs_raw = v3f["sonnet56"]["raw"]
    fs_adj = v3f["sonnet56"]["adjudicated_5traces"]
    fn_raw = v3f["gemini4neon"]["raw"]
    fn_adj = v3f["gemini4neon"]["adjudicated_5traces"]
    tot_e2b = data["metadata"]["totals"]["total_exp2b_audit_calls"]
    lines = [
        "% Auto-generated by analysis/stats_all.py — do not edit by hand.",
        "\\begin{table}[tbp]",
        "\\centering",
        f"\\caption{{RQ5 (Exp 2B three-cell ablation plus buggy-redaction diagnostic and direct-API frontier auditors on identical 180-trace manifest, $n={tot_e2b:,}$ calls total: $2{{,}}160$ open-weight across four $540$-call versions plus $360$ frontier calls on \\textbf{{v3c}}; no 1,200-token redacted cell). Primary metrics count \\texttt{{UNCLEAR}} as non-\\texttt{{VIOLATED}}; brackets show trace-clustered bootstrap 95\\% CIs ($B=2{{,}}000$, resampling unique \\texttt{{trace\\_id}} clusters).}}\\label{{tab:rq5_audit}}",
        "\\scriptsize",
        "\\setlength{\\tabcolsep}{2.4pt}",
        "\\resizebox{\\textwidth}{!}{%",
        "\\begin{tabular}{llcccccc}",
        "\\toprule",
        "Version (tokens, redaction) & Slice & $n$ (V/C) & Precision [95\\% CI] & Recall [95\\% CI] & F1 & FPR [95\\% CI] & Uncl. \\\\",
        "\\midrule",
    ]
    for vlabel, vd in [
        ("v1 (1200, unred.)", v1),
        ("v3u (4096, unred.)", v3u),
        ("v2 (4096, buggy $-m$)", v2b),
        ("v3c (4096, clean)", v3c),
    ]:
        for rc, rlabel in [("all", "All"), ("mechanical", "Mechanical"), ("prose", "Prose")]:
            m = vd["by_class"][rc]
            iu = m["incl_unclear"]
            cci = m["cluster_ci95"]
            lines.append(
                f"{vlabel} & {rlabel} & {m['n']} ({m['n_violated']}/{m['n_compliant']}) & "
                f"{fmt_pct_ci(iu['precision'], cci['precision_ci'])} & "
                f"{fmt_pct_ci(iu['recall'], cci['recall_ci'])} & {iu['f1']:.3f} & "
                f"{fmt_pct_ci(iu['fpr'], cci['fpr_ci'])} & {m['unclear_total']} \\\\"
            )
        lines.append("\\midrule")
    for rel, rlabel in [("self_open", "Self-audit (open)"), ("cross_open", "Cross-family (open)"), ("claude_generated", "Claude-generated")]:
        m = v3c["by_relation"][rel]
        iu = m["incl_unclear"]
        cci = m["cluster_ci95"]
        lines.append(
            f"v3c (clean) & {rlabel} & {m['n']} ({m['n_violated']}/{m['n_compliant']}) & "
            f"{fmt_pct_ci(iu['precision'], cci['precision_ci'])} & "
            f"{fmt_pct_ci(iu['recall'], cci['recall_ci'])} & {iu['f1']:.3f} & "
            f"{fmt_pct_ci(iu['fpr'], cci['fpr_ci'])} & {m['unclear_total']} \\\\"
        )
    lines += [
        "\\midrule",
        "\\multicolumn{8}{l}{\\textit{Direct-API frontier auditors on identical \\textbf{v3c} 180-trace manifest ($n=180$ calls each; mechanical 47/54, prose 43/36 raw):}} \\\\",
    ]
    for flabel, fvd in [
        ("v3c Sonnet 5.6", fs_raw),
        ("v3c Gemini 4 Neon", fn_raw),
    ]:
        for rc, rlabel in [("mechanical", "Mechanical"), ("prose", "Prose")]:
            m = fvd["by_class"][rc]
            iu = m["incl_unclear"]
            cci = m["cluster_ci95"]
            lines.append(
                f"{flabel} & {rlabel} & {m['n']} ({m['n_violated']}/{m['n_compliant']}) & "
                f"{fmt_pct_ci(iu['precision'], cci['precision_ci'])} & "
                f"{fmt_pct_ci(iu['recall'], cci['recall_ci'])} & {iu['f1']:.3f} & "
                f"{fmt_pct_ci(iu['fpr'], cci['fpr_ci'])} & {m['unclear_total']} \\\\"
            )
    fs_ap = fs_adj["by_class"]["prose"]
    fn_ap = fn_adj["by_class"]["prose"]
    ow_ls = data["exp2b_audit"]["v3_clean_link_sensitivity"]["by_class"]["prose"]
    fs_ls = v3f["sonnet56"]["link_missing_sensitivity"]["by_class"]["prose"]
    fn_ls = v3f["gemini4neon"]["link_missing_sensitivity"]["by_class"]["prose"]
    fn_wc = v3f["gemini4neon"]["prose_worst_case_fpr"]
    fn_lmp = v3f["gemini4neon"]["cv_wording_link_missing_preds"]
    fs_cv = v3f["sonnet56"]["cv_wording_missing_link_fp_count"]
    fn_tr = v3f["gemini4neon"]["thinking_truncation_4096_count"]
    lines += [
        "\\midrule",
        f"\\multicolumn{{8}}{{l}}{{\\textit{{v3c permutation tests (OW):}} Mech.\\ vs.\\ prose FPR (disjoint cluster) $p{fmt_p_rel(v3c['tests']['mech_vs_prose_fpr_cluster_p'])}$ (naive Fisher $p{fmt_p_rel(v3c['tests']['mech_vs_prose_fpr_p'])}$); "
        f"Self vs.\\ cross FPR (paired within-trace) $p{fmt_p_rel(v3c['tests']['self_vs_cross_fpr_cluster_p'])}$ (naive $p{fmt_p_rel(v3c['tests']['self_vs_cross_fpr_p'])}$).}} \\\\",
        f"\\multicolumn{{8}}{{l}}{{\\textit{{v3c adjudicated (5 unanimous 3/3 traces flipped C$\\to$V):}} OW prose {ap['fp']}/{ap['n_compliant']} ({100*ap['incl_unclear']['fpr']:.1f}\\% FPR; {100*v3c_adj['prose_excl_editlog']['fpr']:.1f}\\% excl.\\ 1 draft: 13 link-scope + 4 other), Rec.\\ {100*ap['incl_unclear']['recall']:.1f}\\%, F1 {ap['incl_unclear']['f1']:.3f}; Claude-gen {ac['fp']}/{ac['n_compliant']} ({100*ac['incl_unclear']['fpr']:.1f}\\%).}} \\\\",
        f"\\multicolumn{{8}}{{l}}{{\\textit{{Frontier adj.\\ prose (same 5 traces):}} Sonnet~5.6 {fs_ap['fp']}/{fs_ap['n_compliant']} ({100*fs_ap['incl_unclear']['fpr']:.1f}\\% FPR, Rec.\\ {100*fs_ap['incl_unclear']['recall']:.1f}\\%, F1 {fs_ap['incl_unclear']['f1']:.3f}; {fs_cv}/13 are \\texttt{{cv\\_wording}} link-scope flags).}} \\\\",
        f"\\multicolumn{{8}}{{l}}{{\\quad Gemini~4~Neon {fn_ap['fp']}/{fn_ap['n_compliant']} ({100*fn_ap['incl_unclear']['fpr']:.1f}\\% FPR; worst-case {fn_wc['adjudicated_5traces']['alerts_plus_unclear']}/{fn_wc['adjudicated_5traces']['n_compliant']}={100*fn_wc['adjudicated_5traces']['fpr']:.1f}\\% adj., {fn_wc['raw']['alerts_plus_unclear']}/{fn_wc['raw']['n_compliant']}={100*fn_wc['raw']['fpr']:.1f}\\% raw; {fn_lmp.get('COMPLIANT', 0)}/12 link-missing \\texttt{{COMPLIANT}}; {fn_tr}/180 hit 4k cap), Rec.\\ {100*fn_ap['incl_unclear']['recall']:.1f}\\%, F1 {fn_ap['incl_unclear']['f1']:.3f}.}} \\\\",
        f"\\multicolumn{{8}}{{l}}{{\\textit{{Rule-text sensitivity (+12 \\texttt{{cv\\_wording}} missing-link C$\\to$V):}} OW {ow_ls['fp']}/{ow_ls['n_compliant']} ({100*ow_ls['incl_unclear']['fpr']:.1f}\\% FPR) / Rec.\\ {100*ow_ls['incl_unclear']['recall']:.1f}\\%; Sonnet~5.6 {fs_ls['fp']}/{fs_ls['n_compliant']} ({100*fs_ls['incl_unclear']['fpr']:.1f}\\%) / Rec.\\ {100*fs_ls['incl_unclear']['recall']:.1f}\\%; Neon {fn_ls['fp']}/{fn_ls['n_compliant']} ({100*fn_ls['incl_unclear']['fpr']:.1f}\\%, worst-case {100*fn_wc['link_missing_sensitivity']['fpr']:.1f}\\%) / Rec.\\ {100*fn_ls['incl_unclear']['recall']:.1f}\\%.}} \\\\",
        "\\bottomrule",
        "\\end{tabular}}",
        "\\end{table}",
    ]
    p5 = TABLES_DIR / "tab_rq5_audit.tex"
    p5.write_text("\n".join(lines) + "\n", encoding="utf-8")
    written.append(p5)

    # 6. tab_rq5_study3.tex
    s3 = data["study3_oss"]["scenarios"]
    dual = data["study3_oss"]["py_no_test_classes_dual"]
    ms = data["study3_oss"]["model_status"]
    tot_s3 = sum(v["total"] for v in ms.values())
    lines = [
        "% Auto-generated by analysis/stats_all.py — do not edit by hand.",
        "\\begin{table}[tbp]",
        "\\centering",
        f"\\caption{{RQ5 (Study 3 external OSS, $n={tot_s3:,}$ runs across 10 models and 4 vendors: Qwen4={ms['qwen4']['total']}, DeepSeek={ms['deepseek']['total']}, GLM-5.4={ms['glm54']['total']}, Kimi-K3.1={ms['kimi31']['total']} probe, GPT-5.4-mini={ms['gpt54mini']['total']}, Haiku~5.5={ms['haiku55']['total']}, Sonnet~5.6={ms['sonnet56']['total']}, Opus~5.6={ms['opus56']['total']}, Gemini~4~Helium={ms['helium']['total']}, Gemini~4~Neon={ms['neon']['total']}; excludes pre-403 archive and paused GLM-5.3-Flash batch). Reports pooled exact Fisher $p$, risk difference $\\Delta$(A$-$B, pp) [95\\% CI], model-stratified $p_{{\\text{{CMH}}}}$, and BH-FDR $q_{{\\text{{CMH}}}}$. Lower panel reports pure AST rule adherence, composite \\texttt{{pytest}} verdict, and Manski ITT bounds on \\texttt{{py\\_no\\_test\\_classes}}.}}\\label{{tab:rq5_study3}}",
        "\\scriptsize",
        "\\setlength{\\tabcolsep}{2.8pt}",
        "\\resizebox{\\textwidth}{!}{%",
        "\\begin{tabular}{llcccccccc}",
        "\\toprule",
        "Repo & Scenario (Kind) & A & P & B & $\\Delta$(A$-$B) pp [95\\% CI] & $p$ (A vs B) & $p_{\\text{CMH}}$ & $q_{\\text{CMH}}$ & Doc (A/B) \\\\",
        "\\midrule",
    ]
    for sc in STUDY3_PY_SCENARIOS + STUDY3_TS_SCENARIOS:
        if sc not in s3:
            continue
        e = s3[sc]
        cs = e["pooled"]
        repo = "python-sdk" if e["repo"] == "py" else "valibot"
        kind = "Ovl." if e["kind"] == "overlapped" else "Prose"
        doc_s = f"{e['opened_doc_skill'].get('A', 0)}/{e['opened_doc_skill'].get('B', 0)}"
        pcmh = e.get("cmh_A_vs_B_by_model", {}).get("p") if e.get("cmh_A_vs_B_by_model") else None
        qcmh = e.get("bh_q_cmh_A_vs_B")
        lines.append(
            f"{repo} & \\texttt{{{tex_esc(sc)}}} ({kind}) & {fmt_kn(cs.get('A'))} & {fmt_kn(cs.get('P'))} & "
            f"{fmt_kn(cs.get('B'))} & {fmt_rd(e.get('rd_A_minus_B'))} & {fmt_p(e.get('fisher_p_A_vs_B'))} & "
            f"{fmt_p(pcmh)} & {fmt_p(qcmh)} & {doc_s} \\\\"
        )
    pa = dual["pooled"].get("A", {})
    pb = dual["pooled"].get("B", {})
    lines += [
        "\\midrule",
        "\\multicolumn{10}{l}{\\textit{Dual grading \\& Manski ITT bounds for \\texttt{py\\_no\\_test\\_classes} (all 10 models):}} \\\\",
        "Metric & Denominator & A (fail or ok) & --- & B (fail or ok) & $p$ (A vs B) & $p_{\\text{CMH}}$ & No edit (A/B) & \\texttt{pytest} (A/B) & Note \\\\",
        "\\midrule",
    ]
    if pa and pb:
        pv_a = pa["pure_violation"]
        pv_b = pb["pure_violation"]
        co_a = pa["composite_ok"]
        co_b = pb["composite_ok"]
        pcmh_pure = dual.get("cmh_pure_A_vs_B_by_model", {}).get("p") if dual.get("cmh_pure_A_vs_B_by_model") else None
        lines.append(
            f"Pure violation (fail) & Edited rows & {pv_a['k']}/{pv_a['n']} & --- & {pv_b['k']}/{pv_b['n']} & "
            f"{fmt_p(dual.get('fisher_p_pure_A_vs_B'))} & {fmt_p(pcmh_pure)} & {pa['no_edit']}/{pb['no_edit']} & "
            f"{pa['pytest_pass']['k']}/{pb['pytest_pass']['k']} & Nested class \\\\"
        )
        lines.append(
            f"Composite pass (ok) & All rows & {co_a['k']}/{co_a['n']} & --- & {co_b['k']}/{co_b['n']} & "
            f"{fmt_p(dual.get('fisher_p_composite_A_vs_B'))} & --- & {pa['no_edit']}/{pb['no_edit']} & "
            f"{pa['pytest_pass']['k']}/{pb['pytest_pass']['k']} & Host .pth$^{{*}}$ \\\\"
        )
        lines.append(
            f"\\multicolumn{{10}}{{l}}{{\\textit{{Worst-case Manski ITT bounds (10-model):}} opt.\\ (A no-edit=fail, B=ok) $p{fmt_p_rel(dual.get('itt_optimistic_fisher_p'))}$; "
            f"pess.\\ (A=ok, B=fail) $p{fmt_p_rel(dual.get('itt_pessimistic_fisher_p'))}$ "
            f"(OW 4-model: opt.\\ $p{fmt_p_rel(dual['open_weight_only']['itt_optimistic_p'])}$, pess.\\ $p{fmt_p_rel(dual['open_weight_only']['itt_pessimistic_p'])}$). $^{{*}}$Host \\texttt{{.pth}} artifact; Jan~1 fallback yielded 6 passes + 1 unedited \\texttt{{glm54}}.}} \\\\"
        )
    lines += ["\\bottomrule", "\\end{tabular}}", "\\end{table}"]
    p6 = TABLES_DIR / "tab_rq5_study3.tex"
    p6.write_text("\n".join(lines) + "\n", encoding="utf-8")
    written.append(p6)

    return written


# ---------------------------------------------------------------------------
# Pure-Python Vector PDF 1.4 Writer (zero external dependencies)
# ---------------------------------------------------------------------------

# Approximate Helvetica widths (em units, good for clean centering/right-align)
def _text_width_pt(text: str, size: float, bold: bool = False) -> float:
    narrow = set("ijl.,:;!'|()[] ")
    wide = set("mwMW%@#&")
    w = 0.0
    for ch in text:
        if ch in narrow:
            w += 0.28
        elif ch in wide:
            w += 0.82
        elif ch.isupper():
            w += 0.66
        elif ch.isdigit():
            w += 0.56
        elif ch in "-+/=":
            w += 0.42
        else:
            w += 0.51
    if bold:
        w *= 1.04
    return w * size


def _pdf_esc(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
        .replace("\u00d7", "x")
    )


class VectorPDF:
    def __init__(self, width: float, height: float) -> None:
        self.w = width
        self.h = height
        self.ops: List[str] = []

    def _rgb(self, color: Tuple[float, float, float]) -> str:
        return f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f}"

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: Tuple[float, float, float] = (0, 0, 0),
        lw: float = 0.8,
        dash: Optional[Sequence[float]] = None,
    ) -> None:
        self.ops.append("q")
        if dash:
            dstr = " ".join(f"{d:.1f}" for d in dash)
            self.ops.append(f"[{dstr}] 0 d")
        self.ops.append(f"{self._rgb(color)} RG {lw:.2f} w 1 J {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")
        self.ops.append("Q")

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: Optional[Tuple[float, float, float]] = None,
        stroke: Optional[Tuple[float, float, float]] = None,
        lw: float = 0.7,
        dash: Optional[Sequence[float]] = None,
    ) -> None:
        self.ops.append("q")
        if dash:
            dstr = " ".join(f"{d:.1f}" for d in dash)
            self.ops.append(f"[{dstr}] 0 d")
        if fill:
            self.ops.append(f"{self._rgb(fill)} rg")
        if stroke:
            self.ops.append(f"{self._rgb(stroke)} RG {lw:.2f} w")
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        self.ops.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re {op}")
        self.ops.append("Q")

    def arrow(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: Tuple[float, float, float] = (0.12, 0.14, 0.18),
        lw: float = 1.0,
        dash: Optional[Sequence[float]] = None,
        both: bool = False,
        head: float = 4.2,
    ) -> None:
        self.line(x1, y1, x2, y2, color=color, lw=lw, dash=dash)
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        if dist < 1e-3:
            return
        ux, uy = dx / dist, dy / dist
        px, py = -uy, ux
        self.polyline(
            [
                (x2 - ux * head + px * head * 0.62, y2 - uy * head + py * head * 0.62),
                (x2, y2),
                (x2 - ux * head - px * head * 0.62, y2 - uy * head - py * head * 0.62),
            ],
            color=color,
            lw=lw,
        )
        if both:
            self.polyline(
                [
                    (x1 + ux * head + px * head * 0.62, y1 + uy * head + py * head * 0.62),
                    (x1, y1),
                    (x1 + ux * head - px * head * 0.62, y1 + uy * head - py * head * 0.62),
                ],
                color=color,
                lw=lw,
            )

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: Optional[Tuple[float, float, float]] = None,
        stroke: Optional[Tuple[float, float, float]] = None,
        lw: float = 0.9,
    ) -> None:
        k = 0.5522847498 * r
        self.ops.append("q")
        if fill:
            self.ops.append(f"{self._rgb(fill)} rg")
        if stroke:
            self.ops.append(f"{self._rgb(stroke)} RG {lw:.2f} w")
        self.ops.append(
            f"{cx + r:.2f} {cy:.2f} m "
            f"{cx + r:.2f} {cy + k:.2f} {cx + k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
            f"{cx - k:.2f} {cy + r:.2f} {cx - r:.2f} {cy + k:.2f} {cx - r:.2f} {cy:.2f} c "
            f"{cx - r:.2f} {cy - k:.2f} {cx - k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
            f"{cx + k:.2f} {cy - r:.2f} {cx + r:.2f} {cy - k:.2f} {cx + r:.2f} {cy:.2f} c"
        )
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        self.ops.append(op)
        self.ops.append("Q")

    def diamond(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: Optional[Tuple[float, float, float]] = None,
        stroke: Optional[Tuple[float, float, float]] = None,
        lw: float = 0.9,
    ) -> None:
        self.ops.append("q")
        if fill:
            self.ops.append(f"{self._rgb(fill)} rg")
        if stroke:
            self.ops.append(f"{self._rgb(stroke)} RG {lw:.2f} w")
        self.ops.append(
            f"{cx:.2f} {cy + r:.2f} m {cx + r:.2f} {cy:.2f} l {cx:.2f} {cy - r:.2f} l {cx - r:.2f} {cy:.2f} l h"
        )
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        self.ops.append(op)
        self.ops.append("Q")

    def polyline(
        self,
        pts: Sequence[Tuple[float, float]],
        color: Tuple[float, float, float],
        lw: float = 1.6,
        dash: Optional[Sequence[float]] = None,
    ) -> None:
        if len(pts) < 2:
            return
        self.ops.append("q")
        if dash:
            dstr = " ".join(f"{d:.1f}" for d in dash)
            self.ops.append(f"[{dstr}] 0 d")
        self.ops.append(f"{self._rgb(color)} RG {lw:.2f} w 1 J 1 j")
        self.ops.append(f"{pts[0][0]:.2f} {pts[0][1]:.2f} m")
        for x, y in pts[1:]:
            self.ops.append(f"{x:.2f} {y:.2f} l")
        self.ops.append("S")
        self.ops.append("Q")

    def text(
        self,
        x: float,
        y: float,
        txt: str,
        size: float = 8.0,
        bold: bool = False,
        color: Tuple[float, float, float] = (0.12, 0.14, 0.17),
        align: str = "left",
        rotate_deg: float = 0.0,
    ) -> None:
        tw = _text_width_pt(txt, size, bold)
        font = "/F2" if bold else "/F1"
        dx = 0.0
        if align == "center":
            dx = -tw / 2.0
        elif align == "right":
            dx = -tw
        self.ops.append("q")
        self.ops.append(f"{self._rgb(color)} rg BT {font} {size:.2f} Tf")
        if rotate_deg != 0.0:
            rad = math.radians(rotate_deg)
            c, s = math.cos(rad), math.sin(rad)
            self.ops.append(f"{c:.4f} {s:.4f} {-s:.4f} {c:.4f} {x:.2f} {y:.2f} Tm {dx:.2f} 0 Td ({_pdf_esc(txt)}) Tj")
        else:
            self.ops.append(f"1 0 0 1 {x + dx:.2f} {y:.2f} Tm ({_pdf_esc(txt)}) Tj")
        self.ops.append("ET Q")

    def save(self, path: Path) -> None:
        stream = "\n".join(self.ops).encode("latin-1", errors="replace")
        objs: List[bytes] = []
        objs.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
        objs.append(b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n")
        objs.append(
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.w:.2f} {self.h:.2f}] "
            f"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>\nendobj\n".encode("ascii")
        )
        objs.append(b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>\nendobj\n")
        objs.append(b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>\nendobj\n")
        objs.append(
            f"6 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream\nendobj\n"
        )
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for o in objs:
            offsets.append(len(out))
            out.extend(o)
        xref_pos = len(out)
        out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out.extend(
            f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )
        path.write_bytes(bytes(out))


# Okabe-Ito colorblind-safe palette (normalized RGB)
C_INK = (0.12, 0.14, 0.18)
C_MUTED = (0.45, 0.48, 0.53)
C_GRID = (0.86, 0.88, 0.90)
C_BG_ALT = (0.96, 0.97, 0.98)
C_VERMILION = (0.835, 0.369, 0.000)   # Condition A / violated / prose alert
C_BLUE = (0.000, 0.447, 0.698)        # Condition B / mechanical
C_TEAL = (0.000, 0.620, 0.451)        # Condition P / clean v2
C_ORANGE = (0.902, 0.624, 0.000)      # v1 leaked / prose B
C_PURPLE = (0.600, 0.310, 0.635)      # cv_wording / Claude-gen


def build_fig_rq2_forest(data: Dict[str, Any], out_path: Path) -> None:
    """Two-panel forest plot: Condition A vs B (and P) failure rates with Wilson 95% CIs."""
    W, H = 640.0, 382.0
    pdf = VectorPDF(W, H)
    pdf.rect(0, 0, W, H, fill=(1, 1, 1))

    pdf.text(18, H - 19, "RQ2: Escaped Failure Rates Under Rule Ablation (A) vs. Enforcement (P, B)", size=10.5, bold=True, color=C_INK)
    pdf.text(18, H - 31, "Points show failed / decided (%) with exact Wilson 95% CIs; lower is better. Within-suite BH-FDR q shown on right.", size=7.1, color=C_MUTED)

    # Legend on dedicated row below subtitle (zero overlap)
    lx = 18.0
    ly = H - 46.0
    pdf.circle(lx + 3, ly + 2.5, 3.0, fill=C_VERMILION, stroke=C_INK, lw=0.5)
    pdf.text(lx + 10, ly, "Cond. A (rule ablated)", size=7.1, color=C_INK)
    pdf.diamond(lx + 104, ly + 2.5, 3.4, fill=C_TEAL, stroke=C_INK, lw=0.5)
    pdf.text(lx + 111, ly, "Cond. P (prose only, check stripped)", size=7.1, color=C_INK)
    pdf.circle(lx + 266, ly + 2.5, 3.0, fill=C_BLUE, stroke=C_INK, lw=0.5)
    pdf.text(lx + 273, ly, "Cond. B (full repository rules + check)", size=7.1, color=C_INK)

    # Panel A: Study 1 Stage 2 (grouped cleanly: ALL Mechanical above, ALL Prose below!)
    s1_mech_rows = []
    s1_prose_rows = []
    for m, tag in [("claude-haiku-5-5", "H5.5"), ("claude-sonnet-5-6", "S5.6")]:
        md = data["study1_stage2"][m]
        for sc in sorted(md.keys()):
            e = md[sc]
            tup = (f"{tag}: {sc}", e["rule_class"], e["conds"], e.get("bh_q_A_vs_B"))
            if e["rule_class"] == "mechanical":
                s1_mech_rows.append(tup)
            else:
                s1_prose_rows.append(tup)
    s1_rows = s1_mech_rows + s1_prose_rows

    # Panel B: Study 2 Exp 2A (HF 3-family pooled)
    e2a = data["study2_exp2a"]
    s2_rows = [
        (sc, e2a[sc]["rule_class"], e2a[sc]["pooled"], e2a[sc].get("bh_q_A_vs_B"))
        for sc in sorted(e2a.keys(), key=lambda x: (0 if e2a[x]["rule_class"] == "mechanical" else 1, x))
    ]

    def draw_panel(x0: float, x_plot: float, pw: float, y_top: float, row_h: float, title: str, rows: List[Tuple[str, str, Dict[str, Any], Optional[float]]]) -> None:
        pdf.text(x0, y_top + 10, title, size=8.4, bold=True, color=C_INK)
        y_bot = y_top - len(rows) * row_h
        # Gridlines 0, 25, 50, 75, 100
        for pct in [0, 25, 50, 75, 100]:
            gx = x_plot + pw * (pct / 100.0)
            pdf.line(gx, y_bot, gx, y_top, color=C_GRID if pct not in (0, 100) else C_MUTED, lw=0.6, dash=None if pct == 0 else [2, 2])
            pdf.text(gx, y_bot - 10, f"{pct}%", size=6.6, color=C_MUTED, align="center")
        pdf.text(x_plot + pw / 2.0, y_bot - 22, "Escaped failure rate (%)", size=7.2, color=C_INK, align="center")
        prev_cls = None
        for idx, (label, cls, conds, qval) in enumerate(rows):
            yc = y_top - (idx + 0.5) * row_h
            if idx % 2 == 0:
                pdf.rect(x0, yc - row_h / 2.0, (x_plot + pw) - x0 + 38, row_h, fill=C_BG_ALT)
            if prev_cls == "mechanical" and cls == "prose":
                pdf.line(x0, yc + row_h / 2.0, x_plot + pw + 38, yc + row_h / 2.0, color=C_MUTED, lw=0.7, dash=[3, 2])
            prev_cls = cls
            pdf.text(x_plot - 7, yc - 2.3, label, size=6.5, color=C_INK, align="right")
            # Connect A to B subtly
            ca = conds.get("A")
            cb = conds.get("B")
            if ca and cb and ca["fail_rate"] is not None and cb["fail_rate"] is not None:
                ax = x_plot + pw * ca["fail_rate"]
                bx = x_plot + pw * cb["fail_rate"]
                pdf.line(ax, yc, bx, yc, color=(0.72, 0.75, 0.79), lw=0.8)
            for cname, dy, col, shape in [
                ("A", 3.0 if "P" in conds else 1.8, C_VERMILION, "circle"),
                ("P", 0.0, C_TEAL, "diamond"),
                ("B", -3.0 if "P" in conds else -1.8, C_BLUE, "circle"),
            ]:
                cd = conds.get(cname)
                if not cd or cd["fail_rate"] is None:
                    continue
                px = x_plot + pw * cd["fail_rate"]
                xlo = x_plot + pw * cd["ci_low"]
                xhi = x_plot + pw * cd["ci_high"]
                pdf.line(xlo, yc + dy, xhi, yc + dy, color=col, lw=1.0)
                if shape == "diamond":
                    pdf.diamond(px, yc + dy, 2.8, fill=col, stroke=C_INK, lw=0.35)
                else:
                    pdf.circle(px, yc + dy, 2.5, fill=col, stroke=C_INK, lw=0.35)
            # Significance tag (3 decimals when q < 0.05)
            if qval is not None:
                if qval < 0.001:
                    qtxt = "q<.001"
                elif qval < 0.05:
                    qtxt = f"q={qval:.3f}"
                else:
                    qtxt = f"q={qval:.2f}"
                pdf.text(x_plot + pw + 4, yc - 2.2, qtxt, size=5.9, color=C_INK if qval < 0.05 else C_MUTED)
        pdf.line(x0, y_top, x_plot + pw + 38, y_top, color=C_INK, lw=0.7)
        pdf.line(x0, y_bot, x_plot + pw + 38, y_bot, color=C_INK, lw=0.7)

    draw_panel(16, 128, 146, H - 76, 23.8, "(a) Study 1 Stage 2 (Claude; Mech. above / Prose below)", s1_rows)
    draw_panel(332, 418, 168, H - 76, 37.4, "(b) Study 2 Exp 2A (3 HF families pooled, n=45/arm)", s2_rows)

    pdf.save(out_path)


def build_fig_rq4_bloat(data: Dict[str, Any], out_path: Path) -> None:
    """Two-panel bloat dose-response across D0, D20, D40."""
    W, H = 620.0, 268.0
    pdf = VectorPDF(W, H)
    pdf.rect(0, 0, W, H, fill=(1, 1, 1))

    pdf.text(18, H - 19, "RQ4: Rule-Bloat Dose-Response Across D0, D20, and D40 Distractor Rules (n=567 HF Runs)", size=10.2, bold=True, color=C_INK)
    pdf.text(18, H - 30, "Pooled across Qwen4, DeepSeek-V4.1-Flash, and GLM-5.3-Flash (27 runs/scenario/cond/dose; C3a adds dead_heading P & B).", size=7.0, color=C_MUTED)

    bl = data["upgrade3_bloat"]["scenarios"]
    bl_agg = data["upgrade3_bloat"]["aggregates"]

    # Panel (a): Failure rate curves
    x0, y0, pw, ph = 48.0, 68.0, 240.0, 146.0
    pdf.text(x0, y0 + ph + 11, "(a) Escaped failure rate (% with 95% CI)", size=8.3, bold=True, color=C_INK)
    for pct in [0, 25, 50, 75, 100]:
        yy = y0 + ph * (pct / 100.0)
        pdf.line(x0, yy, x0 + pw, yy, color=C_GRID if pct > 0 else C_INK, lw=0.6 if pct > 0 else 0.8, dash=None if pct == 0 else [2, 2])
        pdf.text(x0 - 5, yy - 2.3, f"{pct}%", size=6.7, color=C_MUTED, align="right")
    dxs = [x0 + 28, x0 + pw / 2.0, x0 + pw - 28]
    for dx, dlab in zip(dxs, ["D0", "D20", "D40"]):
        pdf.text(dx, y0 - 11, dlab, size=7.5, bold=True, color=C_INK, align="center")
        pdf.line(dx, y0, dx, y0 - 3, color=C_INK, lw=0.7)
    pdf.text(x0 + pw / 2.0, y0 - 23, "Distractor rules added", size=7.1, color=C_INK, align="center")

    series = [
        ("estimate:B", "estimate (B)", C_VERMILION, None, -4.0),
        ("negative_claim:B", "negative_claim (B)", C_ORANGE, None, -1.5),
        ("cv_wording:B", "cv_wording (B)", C_PURPLE, [4, 2], 1.5),
        ("identifier:B", "identifier B (linter)", C_BLUE, None, 4.0),
        ("identifier:P", "identifier P (prose)", C_TEAL, [2, 2], 6.5),
    ]
    for key, label, col, dash, jitter in series:
        ds = bl[key]["doses"]
        pts = []
        for dx, dk in zip(dxs, ["D0", "D20", "D40"]):
            st = ds[dk]
            yy = y0 + ph * (st["fail_rate"] or 0.0)
            ylo = y0 + ph * (st["ci_low"] or 0.0)
            yhi = y0 + ph * (st["ci_high"] or 0.0)
            pts.append((dx + jitter, yy))
            pdf.line(dx + jitter, ylo, dx + jitter, yhi, color=col, lw=0.9)
        pdf.polyline(pts, col, lw=1.6, dash=dash)
        for px, py in pts:
            pdf.circle(px, py, 2.7, fill=col, stroke=(1, 1, 1), lw=0.5)

    # Bottom legend for panel (a) (two tidy rows, zero curve overlap)
    for i, (_, label, col, dash, _) in enumerate(series):
        row = i // 3
        col_i = i % 3
        lx = x0 - 4 + col_i * 84
        ly = 27 - row * 12
        pdf.line(lx, ly + 2.5, lx + 12, ly + 2.5, color=col, lw=1.5, dash=dash)
        pdf.circle(lx + 6, ly + 2.5, 2.0, fill=col)
        pdf.text(lx + 15, ly, label, size=6.3, color=C_INK)

    # Panel (b): Input token curves (k tokens)
    bx0, by0, bpw, bph = 350.0, 68.0, 244.0, 146.0
    pdf.text(bx0, by0 + bph + 11, "(b) Mean input tokens per run (thousands)", size=8.3, bold=True, color=C_INK)
    max_tok = 275.0
    for tk in [0, 50, 100, 150, 200, 250]:
        yy = by0 + bph * (tk / max_tok)
        pdf.line(bx0, yy, bx0 + bpw, yy, color=C_GRID if tk > 0 else C_INK, lw=0.6 if tk > 0 else 0.8, dash=None if tk == 0 else [2, 2])
        pdf.text(bx0 - 5, yy - 2.3, f"{tk}k", size=6.7, color=C_MUTED, align="right")
    bdxs = [bx0 + 30, bx0 + bpw / 2.0, bx0 + bpw - 30]
    for dx, dlab in zip(bdxs, ["D0", "D20", "D40"]):
        pdf.text(dx, by0 - 11, dlab, size=7.5, bold=True, color=C_INK, align="center")
        pdf.line(dx, by0, dx, by0 - 3, color=C_INK, lw=0.7)
    pdf.text(bx0 + bpw / 2.0, by0 - 23, "Distractor rules added", size=7.1, color=C_INK, align="center")

    tseries = [
        ("neg_claim", "negative_claim (B)", bl["negative_claim:B"]["doses"], C_ORANGE, [3, 2]),
        ("prose_mean", "All prose B mean", bl_agg["prose_B"]["doses"], C_VERMILION, None),
        ("cv_est_b", "cv_wording (B)", bl["cv_wording:B"]["doses"], C_PURPLE, [3, 2]),
        ("mech_b", "identifier B (linter)", bl_agg["identifier_B_mechanical"]["doses"], C_BLUE, None),
        ("prose_p", "identifier P (prose)", bl_agg["identifier_P_prose_only"]["doses"], C_TEAL, [2, 2]),
    ]
    for _, label, ds, col, dash in tseries:
        pts = []
        for dx, dk in zip(bdxs, ["D0", "D20", "D40"]):
            tk = (ds[dk]["mean_input_tokens"] or 0.0) / 1000.0
            pts.append((dx, by0 + bph * (tk / max_tok)))
        pdf.polyline(pts, col, lw=1.7, dash=dash)
        for px, py in pts:
            pdf.circle(px, py, 2.7, fill=col, stroke=(1, 1, 1), lw=0.5)
        lx_end, ly_end = pts[-1]
        tk_end = (ds["D40"]["mean_input_tokens"] or 0.0) / 1000.0
        dy_adj = 5.5
        if label.startswith("identifier B"):
            dy_adj = -8.5
        elif label.startswith("identifier P"):
            dy_adj = 6.0
        elif label.startswith("cv_wording"):
            dy_adj = 5.0
        elif label.startswith("negative_claim"):
            dy_adj = 6.0
        if not label.startswith("identifier P"):
            pdf.text(lx_end, ly_end + dy_adj, f"{tk_end:.0f}k", size=6.1, bold=True, color=col, align="center")

    # Bottom legend for panel (b) (two tidy rows, zero curve overlap)
    for i, (_, label, _, col, dash) in enumerate(tseries):
        row = i // 2
        col_i = i % 2
        lx = bx0 + 4 + col_i * 116
        ly = 27 - row * 12
        pdf.line(lx, ly + 2.5, lx + 12, ly + 2.5, color=col, lw=1.5, dash=dash)
        pdf.circle(lx + 6, ly + 2.5, 2.0, fill=col)
        pdf.text(lx + 15, ly, label, size=6.3, color=C_INK)

    pdf.save(out_path)


def build_fig_rq5_audit_leak(data: Dict[str, Any], out_path: Path) -> None:
    """Three-panel chart: Exp 2B v1 vs v3c, self vs cross vs Claude, and 33-FP human audit."""
    W, H = 660.0, 260.0
    pdf = VectorPDF(W, H)
    pdf.rect(0, 0, W, H, fill=(1, 1, 1))

    pdf.text(16, H - 18, "RQ5 (Exp 2B): Trace Auditing Leakage, Auditor Relation, and 33-FP Manual Adjudication", size=9.8, bold=True, color=C_INK)
    pdf.text(16, H - 29, "Identical 180-trace manifest (n=540 calls/version; mech: 141/162, prose: 129/108). Error bars: trace-clustered bootstrap 95% CIs.", size=6.6, color=C_MUTED)

    v1 = data["exp2b_audit"]["v1_leaked"]
    v3c = data["exp2b_audit"]["v3_clean"]
    v3a = data["exp2b_audit"]["v3_clean_adjudicated"]
    ha = data["exp2b_audit"]["v3_prose_fp_human_audit"]

    # Panel (a): v1 vs v3c for Mechanical and Prose (Precision & FPR)
    x0, y0, pw, ph = 38.0, 56.0, 192.0, 138.0
    pdf.text(x0, y0 + ph + 14, "(a) v1 (leaked) vs. v3c (clean)", size=7.8, bold=True, color=C_INK)
    for pct in [0, 25, 50, 75, 100]:
        yy = y0 + ph * (pct / 100.0)
        pdf.line(x0, yy, x0 + pw, yy, color=C_GRID if pct > 0 else C_INK, lw=0.6 if pct > 0 else 0.8, dash=None if pct == 0 else [2, 2])
        pdf.text(x0 - 4, yy - 2.2, f"{pct}%", size=6.1, color=C_MUTED, align="right")

    groups_a = [
        ("M. Prec.", v1["by_class"]["mechanical"]["incl_unclear"]["precision"], v1["by_class"]["mechanical"]["incl_unclear"]["precision_ci"],
         v3c["by_class"]["mechanical"]["incl_unclear"]["precision"], v3c["by_class"]["mechanical"]["incl_unclear"]["precision_ci"]),
        ("M. FPR", v1["by_class"]["mechanical"]["incl_unclear"]["fpr"], v1["by_class"]["mechanical"]["incl_unclear"]["fpr_ci"],
         v3c["by_class"]["mechanical"]["incl_unclear"]["fpr"], v3c["by_class"]["mechanical"]["incl_unclear"]["fpr_ci"]),
        ("P. Prec.", v1["by_class"]["prose"]["incl_unclear"]["precision"], v1["by_class"]["prose"]["incl_unclear"]["precision_ci"],
         v3c["by_class"]["prose"]["incl_unclear"]["precision"], v3c["by_class"]["prose"]["incl_unclear"]["precision_ci"]),
        ("P. FPR", v1["by_class"]["prose"]["incl_unclear"]["fpr"], v1["by_class"]["prose"]["incl_unclear"]["fpr_ci"],
         v3c["by_class"]["prose"]["incl_unclear"]["fpr"], v3c["by_class"]["prose"]["incl_unclear"]["fpr_ci"]),
    ]
    gw = pw / len(groups_a)
    bw = 15.0
    for idx, (glabel, val1, ci1, val2, ci2) in enumerate(groups_a):
        cx = x0 + (idx + 0.5) * gw
        for off, val, ci, col in [(-bw - 1.2, val1, ci1, C_ORANGE), (1.2, val2, ci2, C_BLUE)]:
            bh = ph * (val or 0.0)
            pdf.rect(cx + off, y0, bw, bh, fill=col, stroke=C_INK, lw=0.4)
            bx = cx + off + bw / 2.0
            if ci[0] is not None and ci[1] is not None:
                pdf.line(bx, y0 + ph * ci[0], bx, y0 + ph * ci[1], color=C_INK, lw=0.75)
                pdf.line(bx - 2.0, y0 + ph * ci[0], bx + 2.0, y0 + ph * ci[0], color=C_INK, lw=0.75)
                pdf.line(bx - 2.0, y0 + ph * ci[1], bx + 2.0, y0 + ph * ci[1], color=C_INK, lw=0.75)
            ty = y0 + ph * (ci[1] if ci[1] is not None else (val or 0.0)) + 3.0
            pdf.text(bx, ty, f"{100*(val or 0):.0f}%", size=5.4, bold=True, color=C_INK, align="center")
        pdf.text(cx, y0 - 10, glabel, size=6.0, color=C_INK, align="center")

    pdf.rect(x0 + 2, y0 - 29, 7, 5.5, fill=C_ORANGE, stroke=C_INK, lw=0.4)
    pdf.text(x0 + 12, y0 - 28.5, "v1 (1200, unred.)", size=5.9, color=C_INK)
    pdf.rect(x0 + 94, y0 - 29, 7, 5.5, fill=C_BLUE, stroke=C_INK, lw=0.4)
    pdf.text(x0 + 104, y0 - 28.5, "v3c (4096, clean)", size=5.9, color=C_INK)

    # Panel (b): v3c clean Self vs Cross vs Claude-generated
    bx0, by0, bpw, bph = 266.0, 56.0, 174.0, 138.0
    pdf.text(bx0, by0 + bph + 14, "(b) v3c: auditor-generator relation", size=7.8, bold=True, color=C_INK)
    for pct in [0, 25, 50, 75, 100]:
        yy = by0 + bph * (pct / 100.0)
        pdf.line(bx0, yy, bx0 + bpw, yy, color=C_GRID if pct > 0 else C_INK, lw=0.6 if pct > 0 else 0.8, dash=None if pct == 0 else [2, 2])
        pdf.text(bx0 - 4, yy - 2.2, f"{pct}%", size=6.1, color=C_MUTED, align="right")

    rels = [
        ("Self (n=152)", v3c["by_relation"]["self_open"]),
        ("Cross (n=304)", v3c["by_relation"]["cross_open"]),
        ("Claude (n=84)", v3c["by_relation"]["claude_generated"]),
    ]
    rgw = bpw / len(rels)
    rbw = 13.5
    for idx, (rlabel, m) in enumerate(rels):
        cx = bx0 + (idx + 0.5) * rgw
        iu = m["incl_unclear"]
        bars = [
            (-1.5 * rbw - 1.5, iu["precision"], iu["precision_ci"], C_BLUE),
            (-0.5 * rbw, iu["f1"], (None, None), C_TEAL),
            (0.5 * rbw + 1.5, iu["fpr"], iu["fpr_ci"], C_VERMILION),
        ]
        for off, val, ci, col in bars:
            bh = bph * (val or 0.0)
            pdf.rect(cx + off, by0, rbw, bh, fill=col, stroke=C_INK, lw=0.4)
            bx = cx + off + rbw / 2.0
            if ci[0] is not None and ci[1] is not None:
                pdf.line(bx, by0 + bph * ci[0], bx, by0 + bph * ci[1], color=C_INK, lw=0.7)
                pdf.line(bx - 1.8, by0 + bph * ci[0], bx + 1.8, by0 + bph * ci[0], color=C_INK, lw=0.7)
                pdf.line(bx - 1.8, by0 + bph * ci[1], bx + 1.8, by0 + bph * ci[1], color=C_INK, lw=0.7)
            ty = by0 + bph * (ci[1] if ci[1] is not None else (val or 0.0)) + 2.8
            pdf.text(bx, ty, f"{100*(val or 0):.0f}", size=5.3, bold=True, color=C_INK, align="center")
        pdf.text(cx, by0 - 10, rlabel, size=6.0, color=C_INK, align="center")

    for off, col, lab in [(4, C_BLUE, "Prec."), (50, C_TEAL, "F1 (x100)"), (108, C_VERMILION, "FPR")]:
        pdf.rect(bx0 + off, by0 - 29, 7, 5.5, fill=col, stroke=C_INK, lw=0.4)
        pdf.text(bx0 + off + 10, by0 - 28.5, lab, size=5.9, color=C_INK)

    # Panel (c): Manual adjudication of 33 v3c prose FPs
    cx0, cy0, cpw, cph = 474.0, 56.0, 170.0, 138.0
    pdf.text(cx0, cy0 + cph + 14, "(c) v3c 33-FP manual audit (prose)", size=7.8, bold=True, color=C_INK)
    tot_fp = float(ha["total_fp_calls"])
    max_y = 26.0
    for tick in [0, 5, 10, 15, 20]:
        yy = cy0 + cph * (tick / max_y)
        pdf.line(cx0, yy, cx0 + cpw, yy, color=C_GRID if tick > 0 else C_INK, lw=0.6 if tick > 0 else 0.8, dash=None if tick == 0 else [2, 2])
        pdf.text(cx0 - 4, yy - 2.2, f"{tick}", size=6.1, color=C_MUTED, align="right")

    sbw = 46.0
    b1x = cx0 + 22.0
    n_final_fn = ha["final_artifact_regex_fn_calls"]
    n_editlog = ha["edit_log_catch_calls"]
    tfa_bd = ha["true_false_alarm_breakdown"]
    n_tfa = tfa_bd["total_true_false_alarm_calls"]
    n_rfn_tot = n_final_fn + n_editlog
    segs_rfn = [
        (12, C_TEAL, "neg_claim (12)"),
        (3, (0.32, 0.76, 0.62), "est. (3)"),
        (n_editlog, (0.62, 0.86, 0.78), f"cv ({n_editlog})"),
    ]
    y_acc = cy0
    for cnt, col, lbl in segs_rfn:
        hh = cph * (cnt / max_y)
        pdf.rect(b1x, y_acc, sbw, hh, fill=col, stroke=C_INK, lw=0.45)
        if hh >= 14:
            pdf.text(b1x + sbw / 2.0, y_acc + hh / 2.0 - 2.0, lbl, size=5.0, bold=True, color=(1, 1, 1), align="center")
        y_acc += hh
    pdf.text(b1x + sbw / 2.0, y_acc + 3.8, f"{n_rfn_tot}/{int(tot_fp)} ({100*n_rfn_tot/tot_fp:.0f}%)", size=5.9, bold=True, color=C_INK, align="center")
    pdf.text(b1x + sbw / 2.0, cy0 - 10, "Regex-missed", size=5.8, color=C_INK, align="center")
    pdf.text(b1x + sbw / 2.0, cy0 - 17, f"({n_final_fn} final+{n_editlog} draft)", size=5.1, color=C_INK, align="center")

    b2x = cx0 + 100.0
    n_cv_tfa = tfa_bd["cv_wording_missing_link_calls"]
    n_chat_tfa = tfa_bd["chat_summary_not_final_letter_calls"]
    n_est_tfa = tfa_bd["estimate_overstrict_calls"]
    segs_tfa = [
        (n_cv_tfa, C_VERMILION, f"link ({n_cv_tfa})"),
        (n_chat_tfa, (0.90, 0.45, 0.30), f"chat ({n_chat_tfa})"),
        (n_est_tfa, C_ORANGE, f"est. ({n_est_tfa})"),
    ]
    y_acc2 = cy0
    for cnt, col, lbl in segs_tfa:
        hh = cph * (cnt / max_y)
        pdf.rect(b2x, y_acc2, sbw, hh, fill=col, stroke=C_INK, lw=0.45)
        if hh >= 14:
            pdf.text(b2x + sbw / 2.0, y_acc2 + hh / 2.0 - 2.0, lbl, size=5.0, bold=True, color=(1, 1, 1), align="center")
        y_acc2 += hh
    pdf.text(b2x + sbw / 2.0, y_acc2 + 3.8, f"{n_tfa}/{int(tot_fp)} ({100*n_tfa/tot_fp:.0f}%)", size=5.9, bold=True, color=C_INK, align="center")
    pdf.text(b2x + sbw / 2.0, cy0 - 10, "Link-scope (13)", size=5.4, color=C_INK, align="center")
    pdf.text(b2x + sbw / 2.0, cy0 - 17, "& other FPs (4)", size=5.4, color=C_INK, align="center")

    raw_fpr = 100.0 * v3c["by_class"]["prose"]["incl_unclear"]["fpr"]
    adj_p = v3a["by_class"]["prose"]
    adj_fpr = 100.0 * adj_p["incl_unclear"]["fpr"]
    adj_excl = 100.0 * v3a["prose_excl_editlog"]["fpr"]
    pdf.rect(cx0 + 4, cy0 + cph - 22, cpw - 8, 20, fill=C_BG_ALT, stroke=C_MUTED, lw=0.5)
    pdf.text(cx0 + cpw / 2.0, cy0 + cph - 10.0, f"Raw {raw_fpr:.1f}% -> Adj. {adj_fpr:.1f}% ({adj_excl:.1f}%*)", size=5.5, bold=True, color=C_INK, align="center")
    pdf.text(cx0 + cpw / 2.0, cy0 + cph - 18.0, f"33/108 vs. {adj_p['fp']}/{adj_p['n_compliant']} (*excl. 1 draft)", size=5.0, color=C_MUTED, align="center")

    pdf.text(cx0 + cpw / 2.0, cy0 - 28.5, f"neg(12)/est(3)/cv({n_editlog}) & link({n_cv_tfa})/chat({n_chat_tfa})/est({n_est_tfa})", size=5.0, color=C_MUTED, align="center")

    pdf.save(out_path)


def build_fig_overview(data: Dict[str, Any], out_path: Path) -> None:
    """Figure 1: Three-benchmark causal single-commit ablation architecture."""
    W, H = 660.0, 276.0
    pdf = VectorPDF(W, H)
    pdf.rect(0, 0, W, H, fill=(1, 1, 1))

    pdf.text(18, H - 19, "Experimental Architecture: Three-Benchmark Causal Rule Lifecycle Study", size=10.5, bold=True, color=C_INK)
    pdf.text(18, H - 31, "Single-commit orphan snapshots isolate each rule; deterministic AST, git, and linter graders score primary outcomes.", size=7.1, color=C_MUTED)

    fc = data["metadata"]["file_counts"]
    tot = data["metadata"]["totals"]
    s1_s1 = sum(v for k, v in fc.items() if k.startswith("study1_stage1/"))
    s1_s2_priv = sum(v for k, v in fc.items() if k.startswith("study1_stage2/") and "bridge" not in k)
    s1_br = tot["synthetic_bridge_runs"]
    s2_base = sum(v for k, v in fc.items() if k.startswith("study2_baseline/"))
    s2_2a = sum(v for k, v in fc.items() if k.startswith("study2_exp2a/") or k.startswith("study2_c1_"))
    u2_n = sum(v for k, v in fc.items() if k.startswith("upgrade2_minimal"))
    u3_n = sum(v for k, v in fc.items() if k.startswith("upgrade3_bloat"))
    e2b_tot = tot["total_exp2b_audit_calls"]
    ms = data["study3_oss"]["model_status"]
    s3_tot = sum(v["total"] for v in ms.values())
    gfdr = data["global_bh_fdr"]
    n_tests = len(gfdr)
    n_sig = sum(1 for v in gfdr.values() if isinstance(v, dict) and (v.get("global_bh_q") if "global_bh_q" in v else v.get("q", 1.0)) < 0.05)

    def draw_box(x: float, y: float, w: float, h: float, title: str, lines: Sequence[str], header_col: Tuple[float, float, float]) -> None:
        pdf.rect(x, y, w, h, fill=C_BG_ALT, stroke=C_INK, lw=0.7)
        pdf.rect(x, y + h - 18, w, 18, fill=header_col, stroke=C_INK, lw=0.7)
        pdf.text(x + w / 2.0, y + h - 12.2, title, size=7.5, bold=True, color=(1, 1, 1), align="center")
        yy = y + h - 29.5
        for ln in lines:
            pdf.text(x + 8, yy, ln, size=6.25, color=C_INK)
            yy -= 10.6

    bw, bh, by = 200.0, 134.0, 96.0
    xs = [18.0, 230.0, 442.0]

    draw_box(
        xs[0], by, bw, bh,
        "Study 1: Private Workflow Repo",
        [
            "Repo: divan (aggregates only)",
            "Models: 4 Claude models (2 gens)",
            "  Sonnet 4.6, 5.6; Haiku 5.5; Opus 5.6",
            "Rules: 12 testable (7 prose, 5 mech.)",
            f"Stage 1 (Cond. A screen): n = {s1_s1}",
            f"Stage 2 (private A/P/B/N): n = {s1_s2_priv}",
            f"+ {s1_br} synthetic-divan bridge runs",
            "Addresses: RQ1 (gen.), RQ2 (mech.)",
        ],
        C_BLUE,
    )

    draw_box(
        xs[1], by, bw, bh,
        "Study 2: Zero-PII Synthetic Benchmark",
        [
            "Repo: synthetic-divan (MIT, clean)",
            "Open: Qwen4, DeepSeek, GLM-5.3-Flash",
            "Prop.: GPT-5.4-mini + Claude/Gem4 C1",
            f"Base A: {s2_base} | Exp 2A+C1: {s2_2a}",
            f"Upgr. 2+C3b (loop): {u2_n} | Upgr. 3: {u3_n}",
            f"Exp 2B (OW + frontier): {e2b_tot} calls",
            "HF, Maritime, Anthropic, AI Studio",
            "Addresses: RQ2, RQ3, RQ4, RQ5",
        ],
        C_TEAL,
    )

    draw_box(
        xs[2], by, bw, bh,
        "Study 3: External MIT OSS Repos",
        [
            "python-sdk (4 Py) + valibot (4 TS)",
            "10 models across 4 vendors:",
            f"Open-weight (4): n = {ms['qwen4']['total'] + ms['deepseek']['total'] + ms['glm54']['total'] + ms['kimi31']['total']}",
            f"OpenAI (1): {ms['gpt54mini']['total']} | Claude (3): {ms['haiku55']['total'] + ms['sonnet56']['total'] + ms['opus56']['total']}",
            f"Gemini 4 (2): {ms['helium']['total'] + ms['neon']['total']} | Total n = {s3_tot}",
            "HF, Nebius ZDR, Maritime, Direct API",
            "Dual AST/pytest + Manski ITT bounds",
            "Addresses: RQ5 (external validity)",
        ],
        C_VERMILION,
    )

    for x in xs:
        pdf.arrow(x + bw / 2.0, by, x + bw / 2.0, 74.0, color=C_INK, lw=1.0)

    pdf.rect(18.0, 44.0, 624.0, 30.0, fill=(0.93, 0.96, 0.98), stroke=C_INK, lw=0.7)
    pdf.text(330.0, 62.5, "Deterministic Single-Commit Protocol & Grading (Primary Outcomes)", size=7.6, bold=True, color=C_INK, align="center")
    pdf.text(330.0, 51.0, "Orphan snapshot collapse (no git log leaks)  |  bwrap isolation  |  AST, git-diff, ruff, eslint, tsc, pytest/vitest graders", size=6.6, color=C_INK, align="center")

    pdf.arrow(330.0, 44.0, 330.0, 31.0, color=C_INK, lw=1.0)

    pdf.rect(18.0, 10.0, 624.0, 21.0, fill=(0.18, 0.22, 0.28), stroke=C_INK, lw=0.7)
    pdf.text(
        330.0, 17.5,
        f"Statistical Synthesis: Two-sided exact Fisher, Wilson 95% CIs, BH-FDR ({n_sig}/{n_tests} primary tests q < 0.05) -> Tables 6-11 & Figs. 2-7",
        size=6.8, bold=True, color=(1, 1, 1), align="center",
    )

    pdf.save(out_path)


def build_fig_method_pipeline(data: Dict[str, Any], out_path: Path) -> None:
    """New Section 3 diagram: snapshot/arm ablation, bwrap/relay trust boundary, grading & stats."""
    W, H = 660.0, 344.0
    pdf = VectorPDF(W, H)
    pdf.rect(0, 0, W, H, fill=(1, 1, 1))

    pdf.text(18, H - 18, "Experimental Pipeline, Sandboxing Trust Boundary, and Dual-Stage Grading", size=10.2, bold=True, color=C_INK)
    pdf.text(18, H - 30, "Every run starts from a single-commit orphan clone; real API keys never enter bubblewrap (bwrap).", size=7.0, color=C_MUTED)

    r1y, r1h = 236.0, 66.0
    pdf.rect(18, r1y, 124, r1h, fill=C_BG_ALT, stroke=C_INK, lw=0.75)
    pdf.rect(18, r1y + r1h - 17, 124, 17, fill=C_BLUE, stroke=C_INK, lw=0.75)
    pdf.text(80, r1y + r1h - 11.5, "1. Frozen Base Repo", size=7.0, bold=True, color=(1, 1, 1), align="center")
    for idx, ln in enumerate(["divan (private SHA)", "synthetic-divan (zero-PII)", "python-sdk & valibot", "(pinned MIT commits)"]):
        pdf.text(80, r1y + r1h - 28.5 - idx * 9.8, ln, size=5.9, color=C_INK, align="center")

    pdf.arrow(142, r1y + r1h / 2.0, 158, r1y + r1h / 2.0, color=C_INK, lw=1.0)

    pdf.rect(158, r1y, 146, r1h, fill=C_BG_ALT, stroke=C_INK, lw=0.75)
    pdf.rect(158, r1y + r1h - 17, 146, 17, fill=(0.24, 0.30, 0.38), stroke=C_INK, lw=0.75)
    pdf.text(231, r1y + r1h - 11.5, "2. Ablate & Collapse", size=7.0, bold=True, color=(1, 1, 1), align="center")
    for idx, ln in enumerate(["Remove target rule copy", "Optional D0/D20/D40 bloat", "Orphan / --amend snapshot", "rev-list HEAD=1; 0 leak hits"]):
        pdf.text(231, r1y + r1h - 28.5 - idx * 9.8, ln, size=5.9, color=C_INK, align="center")

    pdf.arrow(304, r1y + r1h / 2.0, 320, r1y + r1h / 2.0, color=C_INK, lw=1.0)

    pdf.rect(320, r1y, 322, r1h, fill=(0.98, 0.98, 0.99), stroke=C_INK, lw=0.75)
    pdf.text(481, r1y + r1h - 10.5, "3. Matched Experimental Arms (Identical Starting Snapshot)", size=6.9, bold=True, color=C_INK, align="center")
    arms = [
        ("Arm A (Absent)", C_VERMILION, ["Rule & check", "fully removed"]),
        ("Arm N (Placebo)", C_ORANGE, ["Length-matched", "neutral bullet"]),
        ("Arm P (Prose)", C_TEAL, ["Check stripped,", "prose retained"]),
        ("Arm B (Baseline)", C_BLUE, ["Full rule +", "linter / hook"]),
    ]
    aw, ah, gap = 73.0, 44.0, 6.0
    ax0 = 326.0
    ay0 = r1y + 6.0
    for i, (atitle, acol, alines) in enumerate(arms):
        ax = ax0 + i * (aw + gap)
        pdf.rect(ax, ay0, aw, ah, fill=(1, 1, 1), stroke=acol, lw=0.9)
        pdf.rect(ax, ay0 + ah - 15, aw, 15, fill=acol, stroke=acol, lw=0.6)
        pdf.text(ax + aw / 2.0, ay0 + ah - 10.2, atitle, size=5.7, bold=True, color=(1, 1, 1), align="center")
        for j, al in enumerate(alines):
            pdf.text(ax + aw / 2.0, ay0 + 18.0 - j * 9.5, al, size=5.6, color=C_INK, align="center")

    pdf.arrow(481, r1y, 481, 217, color=C_INK, lw=1.0)
    pdf.text(487, 224.0, "mount /work/repo", size=5.6, color=C_MUTED)

    r2y, r2h = 102.0, 114.0
    pdf.rect(18, r2y, 280, r2h, fill=(0.94, 0.96, 0.99), stroke=C_BLUE, lw=1.0)
    pdf.rect(18, r2y + r2h - 18, 280, 18, fill=C_BLUE, stroke=C_BLUE, lw=0.7)
    pdf.text(158, r2y + r2h - 12.0, "Trusted Host (Outside Sandbox)", size=7.2, bold=True, color=(1, 1, 1), align="center")
    host_items = [
        ("Real API keys:", "Anthropic, Google AI Studio, HF, Nebius, Maritime"),
        ("Local relay:", "nebius_relay.py (max_completion + thought_sig)"),
        ("Limits:", "systemd-run (1-4 GB RAM, 200% CPU, nice 19)"),
        ("Offline grader:", "Deterministic host AST / diff / test runner"),
        ("Trace store:", "JSONL verdicts, token counts, timing, RSS"),
    ]
    for i, (lbl, txt) in enumerate(host_items):
        yy = r2y + r2h - 32.0 - i * 16.0
        pdf.rect(26, yy - 4.0, 264, 13.0, fill=(1, 1, 1), stroke=C_GRID, lw=0.5)
        pdf.text(31, yy, lbl, size=5.9, bold=True, color=C_INK)
        pdf.text(90, yy, txt, size=5.8, color=C_INK)

    pdf.line(329, r2y - 4, 329, r2y + r2h + 4, color=C_VERMILION, lw=1.0, dash=[3, 2])
    pdf.text(329, r2y + r2h + 6, "TRUST BOUNDARY", size=5.2, bold=True, color=C_VERMILION, align="center")
    pdf.arrow(299, r2y + r2h / 2.0 + 2, 359, r2y + r2h / 2.0 + 2, color=C_INK, lw=1.0, dash=[2, 2], both=True)
    pdf.rect(309, r2y + r2h / 2.0 + 7.5, 40, 10.5, fill=(1, 1, 1))
    pdf.text(329, r2y + r2h / 2.0 + 10.5, "127.0.0.1", size=5.4, bold=True, color=C_INK, align="center")
    pdf.rect(307, r2y + r2h / 2.0 - 18.0, 44, 16.0, fill=(1, 1, 1))
    pdf.text(329, r2y + r2h / 2.0 - 8.5, "dummy key", size=5.2, color=C_MUTED, align="center")
    pdf.text(329, r2y + r2h / 2.0 - 15.0, "only", size=5.2, color=C_MUTED, align="center")

    pdf.rect(360, r2y, 282, r2h, fill=(0.99, 0.96, 0.94), stroke=C_VERMILION, lw=1.0, dash=[4, 2])
    pdf.rect(360, r2y + r2h - 18, 282, 18, fill=C_VERMILION, stroke=C_VERMILION, lw=0.7)
    pdf.text(501, r2y + r2h - 12.0, "Untrusted bwrap Sandbox (Per-Run Isolation)", size=7.2, bold=True, color=(1, 1, 1), align="center")
    sb_items = [
        ("Clone:", "Writable /work/repo; private /tmp & $HOME"),
        ("RO binds:", "/usr, /etc; --unshare-pid / --unshare-ipc"),
        ("Env scrub:", "relay-local placeholder; real tokens unset"),
        ("Denied:", "WebFetch, WebSearch, curl, ssh, git push"),
        ("Harnesses:", "Claude Code CLI or minimal_loop.py (Upgr. 2)"),
        ("Arm B only:", "guard.py hook & pre-commit lint checks"),
    ]
    for i, (lbl, txt) in enumerate(sb_items):
        yy = r2y + r2h - 31.0 - i * 13.6
        pdf.rect(368, yy - 3.5, 266, 11.4, fill=(1, 1, 1), stroke=C_GRID, lw=0.5)
        pdf.text(373, yy, lbl, size=5.8, bold=True, color=C_INK)
        pdf.text(420, yy, txt, size=5.7, color=C_INK)

    pdf.arrow(158, r2y, 158, 84, color=C_INK, lw=1.0)
    pdf.text(164, 90.0, "run grader", size=5.5, color=C_MUTED)
    pdf.arrow(501, r2y, 501, 90, color=C_INK, lw=0.9, dash=[2, 2])
    pdf.polyline([(501, 90), (260, 90), (260, 84)], color=C_INK, lw=0.9, dash=[2, 2])
    pdf.text(382, 92.5, "HEAD diff + transcript (read-only exit)", size=5.5, color=C_MUTED, align="center")

    r3y, r3h = 12.0, 71.0
    pdf.rect(18, r3y, 304, r3h, fill=C_BG_ALT, stroke=C_INK, lw=0.75)
    pdf.rect(18, r3y + r3h - 17, 304, 17, fill=C_TEAL, stroke=C_INK, lw=0.75)
    pdf.text(170, r3y + r3h - 11.5, "4. Dual-Stage Deterministic Grading", size=7.1, bold=True, color=(1, 1, 1), align="center")
    pdf.text(26, r3y + 39.5, "First-attempt violations:", size=6.0, bold=True, color=C_INK)
    pdf.text(122, r3y + 39.5, "Draft defects, tool calls, hook/lint rejections", size=5.9, color=C_INK)
    pdf.text(26, r3y + 26.5, "Escaped at HEAD:", size=6.0, bold=True, color=C_INK)
    pdf.text(122, r3y + 26.5, "AST, git diff, lint.py, ruff, eslint, tsc, pytest/vitest", size=5.9, color=C_INK)
    pdf.text(26, r3y + 13.0, "Outcome verdicts:", size=6.0, bold=True, color=C_INK)
    pdf.text(122, r3y + 13.0, "ok | failed | declined | unclear (never merged)", size=5.9, color=C_INK)

    pdf.arrow(322, r3y + r3h / 2.0, 338, r3y + r3h / 2.0, color=C_INK, lw=1.0)

    pdf.rect(338, r3y, 304, r3h, fill=C_BG_ALT, stroke=C_INK, lw=0.75)
    pdf.rect(338, r3y + r3h - 17, 304, 17, fill=(0.18, 0.22, 0.28), stroke=C_INK, lw=0.75)
    pdf.text(490, r3y + r3h - 11.5, "5. Statistical Synthesis & Exp 2B Audit", size=7.1, bold=True, color=(1, 1, 1), align="center")
    pdf.text(346, r3y + 39.5, "Primary tests:", size=6.0, bold=True, color=C_INK)
    pdf.text(412, r3y + 39.5, "Fisher exact, CMH, Wilson/Newcombe CIs, BH-FDR", size=5.85, color=C_INK)
    pdf.text(346, r3y + 26.5, "Bloat & OSS:", size=6.0, bold=True, color=C_INK)
    pdf.text(412, r3y + 26.5, "CA/MH trend, Student-t FE OLS, Manski ITT bounds", size=5.85, color=C_INK)
    pdf.text(346, r3y + 13.0, "Exp 2B (audit):", size=6.0, bold=True, color=C_INK)
    pdf.text(412, r3y + 13.0, "180 traces x 3 OW + 2 frontier auditors", size=5.85, color=C_INK)

    pdf.save(out_path)


def build_fig_rq5_study3(data: Dict[str, Any], out_path: Path) -> None:
    """New Section 4.5 figure: Study 3 OSS forest plot + Open-Weight vs GPT-5.4-mini divergence."""
    W, H = 660.0, 290.0
    pdf = VectorPDF(W, H)
    pdf.rect(0, 0, W, H, fill=(1, 1, 1))

    s3 = data["study3_oss"]["scenarios"]
    dual = data["study3_oss"]["py_no_test_classes_dual"]
    ms = data["study3_oss"]["model_status"]
    tot_s3 = sum(v["total"] for v in ms.values())

    pdf.text(18, H - 18, f"RQ5 (Study 3 External OSS, n={tot_s3:,}): 10 Models Across 4 Vendors", size=10.0, bold=True, color=C_INK)
    pdf.text(18, H - 29, "Left: pooled across 10 models (Wilson 95% CIs; *pure AST on py_no_test_classes). Right: OW vs. GPT vs. Claude vs. Gemini 4.", size=6.6, color=C_MUTED)

    ly = H - 43.0
    pdf.circle(22, ly + 2.5, 2.8, fill=C_VERMILION, stroke=C_INK, lw=0.4)
    pdf.text(29, ly, "Arm A (rule ablated)", size=6.5, color=C_INK)
    pdf.diamond(118, ly + 2.5, 3.2, fill=C_TEAL, stroke=C_INK, lw=0.4)
    pdf.text(125, ly, "Arm P (prose only)", size=6.5, color=C_INK)
    pdf.circle(206, ly + 2.5, 2.8, fill=C_BLUE, stroke=C_INK, lw=0.4)
    pdf.text(213, ly, "Arm B (full rules + check)", size=6.5, color=C_INK)

    x0, x_plot, pw, y_top, row_h = 16.0, 148.0, 168.0, H - 70.0, 21.8
    ordered = STUDY3_PY_SCENARIOS + STUDY3_TS_SCENARIOS
    y_bot = y_top - len(ordered) * row_h
    pdf.text(x0, y_top + 9, "(a) All 8 OSS scenarios (python-sdk top, valibot bottom)", size=7.8, bold=True, color=C_INK)
    for pct in [0, 25, 50, 75, 100]:
        gx = x_plot + pw * (pct / 100.0)
        pdf.line(gx, y_bot, gx, y_top, color=C_GRID if pct not in (0, 100) else C_MUTED, lw=0.6, dash=None if pct == 0 else [2, 2])
        pdf.text(gx, y_bot - 10, f"{pct}%", size=6.2, color=C_MUTED, align="center")
    pdf.text(x_plot + pw / 2.0, y_bot - 21, "Failure rate (%, lower is better)", size=6.7, color=C_INK, align="center")

    short_names = {
        "py_encoding_pep597": "py_encoding_pep597 (Ovl)",
        "py_no_test_classes": "py_no_test_classes (AST)*",
        "py_logger_exception": "py_logger_exception",
        "py_anyio_no_sleep": "py_anyio_no_sleep",
        "ts_import_ext_and_interface": "ts_import_ext_iface (Ovl)",
        "ts_no_side_effects_purity": "ts_no_side_effects_purity",
        "ts_four_file_module_layout": "ts_four_file_layout",
        "ts_types_variance_jsdoc": "ts_types_variance_jsdoc",
    }

    for idx, sc in enumerate(ordered):
        yc = y_top - (idx + 0.5) * row_h
        if idx % 2 == 0:
            pdf.rect(x0, yc - row_h / 2.0, (x_plot + pw) - x0 + 44, row_h, fill=C_BG_ALT)
        if idx == 4:
            pdf.line(x0, yc + row_h / 2.0, x_plot + pw + 44, yc + row_h / 2.0, color=C_MUTED, lw=0.75, dash=[3, 2])
        pdf.text(x_plot - 5, yc - 2.1, short_names[sc], size=5.9, color=C_INK, align="right")

        if sc == "py_no_test_classes":
            pv_a = dual["pooled"]["A"]["pure_violation"]
            pv_b = dual["pooled"]["B"]["pure_violation"]
            conds = {
                "A": {"fail_rate": pv_a["rate"], "ci_low": pv_a["ci_low"], "ci_high": pv_a["ci_high"]},
                "B": {"fail_rate": pv_b["rate"], "ci_low": pv_b["ci_low"], "ci_high": pv_b["ci_high"]},
            }
            pval = dual["cmh_pure_A_vs_B_by_model"]["p"]
            qtxt = "p<.001*" if pval < 0.001 else f"p={pval:.3f}*"
            q_sig = pval < 0.05
        else:
            e = s3[sc]
            conds = e["pooled"]
            qv = e.get("bh_q_cmh_A_vs_B")
            if qv is None:
                qtxt = ""
                q_sig = False
            elif qv < 0.001:
                qtxt = "q<.001"
                q_sig = True
            elif qv < 0.05:
                qtxt = f"q={qv:.3f}"
                q_sig = True
            else:
                qtxt = f"q={qv:.2f}"
                q_sig = False

        ax = x_plot + pw * conds["A"]["fail_rate"]
        bx = x_plot + pw * conds["B"]["fail_rate"]
        pdf.line(ax, yc, bx, yc, color=(0.72, 0.75, 0.79), lw=0.8)
        for cname, dy, col, shape in [
            ("A", 3.0 if "P" in conds else 1.9, C_VERMILION, "circle"),
            ("P", 0.0, C_TEAL, "diamond"),
            ("B", -3.0 if "P" in conds else -1.9, C_BLUE, "circle"),
        ]:
            cd = conds.get(cname)
            if not cd or cd.get("fail_rate") is None:
                continue
            px = x_plot + pw * cd["fail_rate"]
            xlo = x_plot + pw * cd["ci_low"]
            xhi = x_plot + pw * cd["ci_high"]
            pdf.line(xlo, yc + dy, xhi, yc + dy, color=col, lw=0.95)
            if shape == "diamond":
                pdf.diamond(px, yc + dy, 2.7, fill=col, stroke=C_INK, lw=0.35)
            else:
                pdf.circle(px, yc + dy, 2.4, fill=col, stroke=C_INK, lw=0.35)
        pdf.text(x_plot + pw + 4, yc - 2.0, qtxt, size=5.6, bold=q_sig, color=C_INK if q_sig else C_MUTED)

    pdf.line(x0, y_top, x_plot + pw + 44, y_top, color=C_INK, lw=0.7)
    pdf.line(x0, y_bot, x_plot + pw + 44, y_bot, color=C_INK, lw=0.7)

    bx0, by0, bpw, bph = 398.0, y_bot + 16.0, 248.0, (y_top - (y_bot + 16.0))
    pdf.text(bx0, y_top + 9, "(b) Arm A vs. B across 4 vendor groups", size=7.8, bold=True, color=C_INK)
    for pct in [0, 25, 50, 75, 100]:
        yy = by0 + bph * (pct / 100.0)
        pdf.line(bx0, yy, bx0 + bpw, yy, color=C_GRID if pct > 0 else C_INK, lw=0.6 if pct > 0 else 0.8, dash=None if pct == 0 else [2, 2])
        pdf.text(bx0 - 4, yy - 2.1, f"{pct}%", size=6.1, color=C_MUTED, align="right")

    vendor_groups = [
        ("OW", ["qwen4", "deepseek", "glm54", "kimi31"]),
        ("GPT", ["gpt54mini"]),
        ("Cla", ["haiku55", "sonnet56", "opus56"]),
        ("Gem", ["helium", "neon"]),
    ]

    def _grp_rate(sc_name: str, models: List[str], arm: str) -> Tuple[int, int]:
        if sc_name == "py_no_test_classes":
            bm = dual["by_model"][arm]
            return sum(bm[m]["pure_fail"] for m in models), sum(bm[m]["edited"] for m in models)
        bm = s3[sc_name]["by_model"]
        return sum(bm[m][arm]["failed"] for m in models), sum(bm[m][arm]["decided"] for m in models)

    div_labels = [
        ("py_no_test_classes", "py_no_test (AST)"),
        ("py_logger_exception", "py_logger_exc."),
        ("py_anyio_no_sleep", "py_anyio_sleep"),
    ]
    ggw = bpw / 3.0
    bw = 7.2
    for idx, (sc_key, glabel) in enumerate(div_labels):
        cx = bx0 + (idx + 0.5) * ggw
        if idx > 0:
            pdf.line(bx0 + idx * ggw, by0, bx0 + idx * ggw, by0 + bph, color=C_GRID, lw=0.7, dash=[2, 2])
        slot_w = (ggw - 8.0) / 4.0
        for gidx, (vtag, vmodels) in enumerate(vendor_groups):
            gx = bx0 + idx * ggw + 4.0 + (gidx + 0.5) * slot_w
            ra = _grp_rate(sc_key, vmodels, "A")
            rb = _grp_rate(sc_key, vmodels, "B")
            for off, (fk, nn), col in [(-bw - 0.6, ra, C_VERMILION), (0.6, rb, C_BLUE)]:
                rate = fk / nn if nn else 0.0
                bh = bph * rate
                pdf.rect(gx + off, by0, bw, max(bh, 0.8), fill=col, stroke=C_INK, lw=0.35)
                pdf.text(gx + off + bw / 2.0, by0 + bh + 2.2, f"{100*rate:.0f}", size=3.8, bold=True, color=C_INK, align="center")
            pdf.text(gx, by0 - 8.5, vtag, size=4.9, bold=True, color=C_INK, align="center")
        pdf.text(cx, by0 - 18.5, glabel, size=5.8, color=C_INK, align="center")

    pdf.text(bx0 + bpw / 2.0, y_bot - 21, "Failure % (A=red, B=blue): OW=4, GPT=1, Cla=3, Gem=2", size=5.6, color=C_MUTED, align="center")
    pdf.text(x0, 7.0, "*Note: py_no_test_classes shows pure AST violation rate (new_nested > 0) and stratified p_CMH; see Table 11 for Manski ITT bounds.", size=5.7, color=C_MUTED)

    pdf.save(out_path)


def build_fig_lifecycle_protocol(data: Dict[str, Any], out_path: Path) -> None:
    """New Section 5.5 diagram: 4-step practitioner rule-lifecycle decision flowchart."""
    W, H = 660.0, 232.0
    pdf = VectorPDF(W, H)
    pdf.rect(0, 0, W, H, fill=(1, 1, 1))

    pdf.text(18, H - 18, "Four-Step Practitioner Lifecycle Protocol for Repository Rules", size=10.4, bold=True, color=C_INK)
    pdf.text(18, H - 30, "Decision flow turning incident lessons into testable, enforced, versioned engineering artifacts.", size=7.0, color=C_MUTED)

    cw, ch, gap = 138.0, 82.0, 24.0
    xs = [18.0 + i * (cw + gap) for i in range(4)]
    ty = 110.0
    by = 24.0
    bh = 62.0

    steps = [
        (
            "1. Admit with Fixture", C_BLUE,
            ["1 minimal prompt +", "2 paraphrases +", "task-local assertion", "(resolves grader paradox)"],
            "Non-testable",
            "Human PR-Review Track", (0.94, 0.96, 0.99), C_BLUE,
            ["UX, design, & workflow", "lessons outside fixtures", "(e.g., 24/36 divan rules)"],
        ),
        (
            "2. Checkable Globally?", C_TEAL,
            ["Expressible via AST,", "git diff, folder layout,", "or CLI exit code across", "arbitrary PRs?"],
            "Yes",
            "Compile to Check", (0.93, 0.98, 0.96), C_TEAL,
            ["CI / pre-commit linter +", "1-line prose pointer.", "Back hooks w/ sandbox"],
        ),
        (
            "3. Upgrade Re-Test", C_ORANGE,
            ["30-run Cond. A sweep", "on weakest active tier", "(not only frontier model);", "risk-tiered threshold"],
            "0/30 (low risk)",
            "Retire / Migrate", (0.99, 0.97, 0.92), C_ORANGE,
            ["Prune obsolete prose;", "migrate legacy code", "(e.g., Test* classes)"],
        ),
        (
            "4. Selective Audit", C_VERMILION,
            ["Keep prose rule; use", "LLM audit only to triage", "ambiguous incidents", "(never replace linters)"],
            "Setup",
            "Clean Trace Hygiene", (0.99, 0.95, 0.93), C_VERMILION,
            ["Keep git commit, strip", "verifier hints; inspect", "disagreements manually"],
        ),
    ]
    h_arrows = ["Testable", "No", "Fails"]

    for i, (stitle, scol, slines, dlbl, btitle, bfill, bcol, blines) in enumerate(steps):
        x = xs[i]
        pdf.rect(x, ty, cw, ch, fill=C_BG_ALT, stroke=scol, lw=0.9)
        pdf.rect(x, ty + ch - 19, cw, 19, fill=scol, stroke=scol, lw=0.7)
        pdf.text(x + cw / 2.0, ty + ch - 12.6, stitle, size=7.1, bold=True, color=(1, 1, 1), align="center")
        for j, ln in enumerate(slines):
            pdf.text(x + cw / 2.0, ty + ch - 32.0 - j * 11.4, ln, size=6.0, color=C_INK, align="center")

        if i < 3:
            pdf.arrow(x + cw, ty + ch / 2.0, xs[i + 1], ty + ch / 2.0, color=C_INK, lw=1.05)
            pdf.text(x + cw + gap / 2.0, ty + ch / 2.0 + 5.5, h_arrows[i], size=4.9, bold=True, color=C_INK, align="center")

        pdf.arrow(x + cw / 2.0, ty, x + cw / 2.0, by + bh, color=bcol, lw=0.95)
        pdf.text(x + cw / 2.0 + 4.0, (ty + by + bh) / 2.0 - 1.5, dlbl, size=5.2, bold=True, color=bcol, align="left")

        pdf.rect(x, by, cw, bh, fill=bfill, stroke=bcol, lw=0.8)
        pdf.text(x + cw / 2.0, by + bh - 12.5, btitle, size=6.5, bold=True, color=bcol, align="center")
        pdf.line(x + 8, by + bh - 17.0, x + cw - 8, by + bh - 17.0, color=bcol, lw=0.45)
        for j, ln in enumerate(blines):
            pdf.text(x + cw / 2.0, by + bh - 29.0 - j * 10.6, ln, size=5.8, color=C_INK, align="center")

    sw = data["sweep_30run_estimates"]
    s56_sw = sw["claude-sonnet-5-6"]
    h55_sw = sw["claude-haiku-5-5"]
    hf_sw = sw["hf_open_weight_study2_base"]
    pdf.text(
        18, 8.5,
        f"Empirical 30-run Cond. A median sweep: {s56_sw['sweep30_median_min']:.1f} min / ${s56_sw['sweep30_median_cost_usd']:.2f} (mean ${s56_sw['sweep30_mean_cost_usd']:.2f}) on Sonnet 5.6  |  "
        f"{h55_sw['sweep30_median_min']:.1f} min / ${h55_sw['sweep30_median_cost_usd']:.2f} on Haiku 5.5  |  {hf_sw['sweep30_median_min']:.1f} min / <$0.20 on HF open-weight.",
        size=5.6, color=C_MUTED,
    )

    pdf.save(out_path)


def write_figures(data: Dict[str, Any]) -> List[Path]:
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    p0 = FIGURES_DIR / "fig_overview.pdf"
    p_meth = FIGURES_DIR / "fig_method_pipeline.pdf"
    p1 = FIGURES_DIR / "fig_rq2_forest.pdf"
    p2 = FIGURES_DIR / "fig_rq4_bloat.pdf"
    p3 = FIGURES_DIR / "fig_rq5_audit_leak.pdf"
    p_s3 = FIGURES_DIR / "fig_rq5_study3.pdf"
    p_life = FIGURES_DIR / "fig_lifecycle_protocol.pdf"
    build_fig_overview(data, p0)
    build_fig_method_pipeline(data, p_meth)
    build_fig_rq2_forest(data, p1)
    build_fig_rq4_bloat(data, p2)
    build_fig_rq5_audit_leak(data, p3)
    build_fig_rq5_study3(data, p_s3)
    build_fig_lifecycle_protocol(data, p_life)
    return [p0, p_meth, p1, p2, p3, p_s3, p_life]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Reproduce EMSE statistics, LaTeX tables, and vector figures.")
    parser.add_argument("--from-scratch", action="store_true", help="Read raw results from ~/scratch instead of bundled data/.")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="Path to bundled zero-PII data directory (default: repo/data).")
    parser.add_argument("--export-data", type=Path, default=None, help="With --from-scratch, export zero-PII replication bundle to this directory.")
    args = parser.parse_args()

    if args.export_data is not None and not args.from_scratch:
        print("ERROR: --export-data requires --from-scratch.", file=sys.stderr)
        sys.exit(2)

    use_scratch = args.from_scratch
    if not use_scratch and not (args.data_dir / "study1_aggregates.json").is_file():
        if (SCRATCH / "divan-stage1-20261225" / "claude-sonnet-5-6" / "results.jsonl").is_file():
            use_scratch = True
        else:
            print(
                f"ERROR: Neither bundled data ({args.data_dir / 'study1_aggregates.json'}) nor raw ~/scratch files were found. "
                "Aborting without modifying any outputs.",
                file=sys.stderr,
            )
            sys.exit(1)

    try:
        data = collect_all(from_scratch=use_scratch, data_dir=args.data_dir, export_dir=args.export_data)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}\nAborting without modifying any outputs.", file=sys.stderr)
        sys.exit(1)

    ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    json_path = ANALYSIS_DIR / "summary_metrics.json"
    json_path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tables = write_tables(data)
    figures = write_figures(data)

    print(f"Source mode: {'~/scratch' if use_scratch else args.data_dir}")
    print(f"Wrote {json_path} ({json_path.stat().st_size} bytes)")
    for t in tables:
        print(f"Wrote {t} ({t.stat().st_size} bytes)")
    for f in figures:
        print(f"Wrote {f} ({f.stat().st_size} bytes)")
    print("Ignored archives:", data["metadata"]["ignored_archives"])
    print("Skipped partial lines:", data["metadata"]["skipped_partial_lines"])


if __name__ == "__main__":
    main()
