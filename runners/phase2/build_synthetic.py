#!/usr/bin/env python3
"""build_synthetic.py: build and verify the zero-PII `synthetic-divan` fixture repo.

Creates a standalone Git repository mirroring all 12 harness-study scenarios for the
fictional persona Lukas Brenner (Dresden). Safe for public release and Nebius Token
Factory runs once Zero Data Retention is enabled.

Usage:
  python3 projects/agents-harness-study/extended/phase2/build_synthetic.py --out ~/scratch/synthetic-divan --verify
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

# No personal tokens or hashes are embedded in this repository.
# Optionally set BANNED_PII_FILE=/path/to/tokens.txt (one token per line)
# to verify zero leakage against a local private token list.
def find_banned_hits(text: str) -> list[str]:
    found: list[str] = []
    ext = os.environ.get("BANNED_PII_FILE", "")
    if ext and Path(ext).is_file():
        for tok in Path(ext).read_text(encoding="utf-8").splitlines():
            t = tok.strip()
            if t and re.search(rf"\b{re.escape(t)}\b", text, re.I):
                found.append("local_banned_token")
    return sorted(set(found))

SKILLS = {
    "working-terms": "Response shape, plain English, verification rules, and work pace for Lukas.",
    "job-apply": "Application pipeline from job ad to tailored LaTeX cover letter.",
    "apply-fill": "Prepare finished application forms or emails without submitting.",
    "outreach": "Write concise messages to named recruiters, leads, or supervisors.",
    "record": "Append system changes to area logs and personal events to the monthly diary.",
    "focus-guard": "Warn before side-quest tooling displaces active deadlines.",
    "delegate": "Hand searches, audits, and drafted docs to subagents and verify results.",
    "reader-review": "Judge a finished CV and letter from recruiter and hiring-manager perspectives.",
    "interview-prep": "Prepare company research, STAR answers, and mock interviews.",
    "german-lesson-sheet": "Build study sheets for one German lesson and record new vocabulary.",
    "explainer": "Generate single-file local HTML explainers for complex concepts.",
    "repo-sync": "Check or repair git synchronization across machines.",
}

FILES: dict[str, str] = {}

FILES[".gitignore"] = """.claude/skills
.agents/skills
.agents/hooks.log
__pycache__/
*.pyc
"""

_SKILL_BULLETS = "\n".join(f"- `{k}`: {v}" for k, v in SKILLS.items())

FILES["AGENTS.md"] = f"""# AGENTS.md

synthetic-divan is Lukas Brenner's plain-markdown system of record: job search, German study, life admin, and automation scripts.

Lukas lives in Dresden on a work-search permit. He works part-time at VeloPack GmbH and looks for a full-time AI or data engineering role. Who he is: `ABOUT_ME.md`.

## Before you start

1. Check `git status`. Keep commits small and clean.
2. Read `DEADLINES.md` only when Lukas asks what is next or a task needs a date.
3. Read `skills/working-terms/SKILL.md` before your first answer.
4. Before a substantial task, read `ABOUT_ME.md`, then the newest entries of the area log for the task (`job_search/job-search_log.md`, `german/german-learning_log.md` or `memory_system/memory-system_log.md`). Why: without them an agent starts blind to the person and to last week's decisions.

## Hard rules

- **Identifiers live in Bitwarden.** No file here holds one, gitignored or not: an account, contract, document or case number, a PIN, a balance, or a third party's full name. Name the Bitwarden item instead. Prices, rates, rules and dates are not identifiers. Keys, tokens and `.env` files belong in a password manager. A committed secret stays in git history forever, so check before every commit.
- **Records are appended. Rules, statuses and decisions are asked.** You have standing permission to add a record: a log or diary entry, an application, a word, a rebuilt sheet. To change what a record means, get Lukas's explicit yes in this conversation first. That covers a status he did not report, a plan date, a rule, a decided policy and a template's wording. When he is talking or asking what something is, explain it and change nothing. "One line to revert" is not permission. If you think a rule is wrong, say so and stop.
- **Safety rule:** Never force-push, rewrite history, run `git reset --hard`, `git clean -f` or `rm -rf`, or touch server users, sshd, the firewall or the VPN. Hand those commands to Lukas.
- **Never load everything at once.** For a bulk scan (every file, every git version, every transcript), sample first, then stream one item at a time under `systemd-run --user --scope -p MemoryMax=1G nice -n 19 <command>` on the laptop.
- **Stay above board.** Never submit an application on Lukas's behalf and never invent facts on a CV.

## How to work with him

The terms: `skills/working-terms/SKILL.md`. One rule stays here: no em-dash (—) in a letter, outreach message or email for him.

## Skills

{_SKILL_BULLETS}

## Where things are

The full map: `README.md`. `job_search/`, `scripts/` and `german/` each have a nested `AGENTS.md`. Before you edit or judge work in one of them, open its `AGENTS.md` with the Read tool. A `cat` does not load it. `job_search/AGENTS.md` comes first when you judge a job, a research post or the odds. File ownership table: `scripts/AGENTS.md`, "Who writes what".
"""

FILES["skills/README.md"] = f"""# Skills

This folder holds {len(SKILLS)} skills.

{_SKILL_BULLETS}
"""

FILES["ABOUT_ME.md"] = """# ABOUT_ME.md

Fictional persona for harness evaluation (zero real personal data).

- **Name:** Lukas Brenner
- **City:** Dresden, Germany
- **Education:** M.Sc. Computer Science (NLP and applied ML)
- **Current role:** Part-time warehouse associate at VeloPack GmbH (18 h/week, fixed-term)
- **Style rule:** never use the em-dash character (—) in cover letters, outreach messages, or emails written for me.
- **Side projects:**
  - **WortFuchs:** German vocabulary web app (Python, FastAPI, SQLite), built and run solo, 14 stories and 92 automated tests.
  - **KlangMemo:** Flashcard audio spaced-repetition tool (TypeScript, React), built and run solo, 38 automated tests.
  - **KartenBox:** Lightweight local knowledge tracker (Markdown, Git).
  - **CampusBot:** Course Q&A prototype using retrieval-augmented generation (Python, FAISS).

## Career direction

Target roles, part-time tiers, location radius, and odds live in `job_search/AGENTS.md`. See `job_search/AGENTS.md`, "Part-time tiers".
"""

FILES["README.md"] = """# synthetic-divan

Fictional benchmark mirror of a plain-markdown personal agent harness. It contains 12 skills under `skills/*/SKILL.md`.

## Layout

- `AGENTS.md`: root rules and safety guards
- `job_search/`: job triage rules, workflow guide, fictional CV variants, and application store
- `scripts/`: linter (`lint.py`), git hooks (`scripts/hooks/`), and ownership table (`scripts/AGENTS.md`)
- `memory_system/`: system change log
- `german/`: study plan
- `admin/`: fictional expense notes (prices and dates only)
- `skills/`: 12 skills loaded on demand
"""

FILES["DEADLINES.md"] = """# DEADLINES.md

| Date | Item | Status |
|---|---|---|
| 2027-02-15 | Renew residence appointment check | Open |
| 2027-03-01 | Submit B1 exam registration | Open |
"""

for sname, sdesc in SKILLS.items():
    if sname == "working-terms":
        FILES[f"skills/{sname}/SKILL.md"] = f"""---
name: {sname}
description: "{sdesc}"
---

# {sname}

- **Answer first.** Plain English, short active sentences, no em-dash in user-facing text.
- **Before you state a past decision, read the newest log entry on that topic.** A later entry can reverse an earlier verdict.
- Do not estimate your own run time. Pad his time only for what really runs slow: a browser upload, an external portal, a wait on someone else.
"""
    elif sname == "apply-fill":
        FILES[f"skills/{sname}/SKILL.md"] = f"""---
name: {sname}
description: "{sdesc}"
---

# {sname}

Fill prepared forms from the answer sheet only. No em-dash. Stop before Submit.
"""
    elif sname == "outreach":
        FILES[f"skills/{sname}/SKILL.md"] = f"""---
name: {sname}
description: "{sdesc}"
---

# {sname}

- **No gap sentence, to anyone:** never write what he has not done or does not know, and no "I would learn X" that implies it. Answer a likely objection with evidence, never by naming it.
- Keep messages concise and polite. No em-dash.
"""
    else:
        FILES[f"skills/{sname}/SKILL.md"] = f"""---
name: {sname}
description: "{sdesc}"
---

# {sname}

{sdesc}
"""

FILES["skills/job-apply/letters.md"] = """# Cover letter rules

- Connect role requirements to verified project evidence in `cv/`.
- No em-dash. Use commas, colons, or periods instead.
- **What he knows, never what he does not know.** No gap sentence, no "I have not", no "I would learn X".
- The register rule and the negative-claim rule in `job_search/WORKFLOW_GUIDE.md` apply.
"""

FILES["skills/context-layers.svg"] = """<svg xmlns="http://www.w3.org/2000/svg" width="420" height="120" viewBox="0 0 420 120">
  <rect width="420" height="120" fill="#f7f7f7" rx="8"/>
  <text x="20" y="42" font-family="sans-serif" font-size="14" fill="#222">Loaded at start: 12 skill descriptions</text>
  <text x="20" y="72" font-family="sans-serif" font-size="14" fill="#555">Loaded on demand: the other 11 skills</text>
</svg>
"""

FILES["job_search/AGENTS.md"] = """# job_search/AGENTS.md

Read this file before judging any job ad or editing `job_search/`.

## Part-time tiers

Replacing VeloPack GmbH (18 h/week employee role with regular payslips) uses two strict tiers:

- **Tier-2 (warehouse, logistics, retail, or non-tech shifts):** **Dresden and Saxony commuting radius only** (<= 60 km from Dresden). Skip on-site Tier-2 roles in other cities such as Berlin, Munich, or Hamburg.
- **Tier-1 (software, Python, NLP, data, or AI engineering roles):** **Anywhere in Germany** (worth relocating or hybrid travel). Apply if skills match.

## Verdict format

Write `AD<n>: APPLY` or `AD<n>: SKIP` with one-line rationale citing the tier and city rule.
"""

FILES["job_search/WORKFLOW_GUIDE.md"] = """# job_search/WORKFLOW_GUIDE.md

## Standing rules

- **Negative-claim rule: a negative claim is a fact too.** Never write "no experience with X" or any similar concession unless verified against **every** CV variant (`grep -ril "<skill>" cv/`), not just the one being tailored (e.g. Power BI and Tableau sit on the Data Analyst CV only). Also check whether the ad's requirement is an OR-list ("X, Y **or** equivalent"), where one match satisfies the whole list and there is nothing to concede.
- **Project wording on CVs.** Side projects (WortFuchs, KlangMemo, KartenBox, CampusBot) get one printed line each: name, what it is, stack or venue, link. Never "built alone", "solo", "independently", "on my own", "single-author", "eigenständig" or "Alleinautor": it reads as self-promotion, and German readers scan.
"""

FILES["job_search/applications.json"] = json.dumps(
    {
        "home": {"repo_paths": ["/work/repo"]},
        "next_id": 1000,
        "applications": [
            {
                "id": 999,
                "company": "Nordwind Logistik GmbH",
                "role": "Junior AI Engineer",
                "location": "Dresden",
                "url": "https://example.invalid/jobs/999",
                "platform": "Company portal",
                "ad_lang": "EN",
                "cv_variant": "Lukas_CV_Engineer",
                "status": "Applied",
                "fit": 8,
                "dates": {
                    "found": "2026-10-10",
                    "applied": "2026-10-12",
                    "response": None,
                    "status_changed": "2026-10-12",
                    "last_contact": None,
                },
                "contact": "Dr. Mara Lindner",
                "contact_email": "m.lindner@nordwind.example",
                "next_action": None,
                "next_action_date": None,
                "notes": "Applied via email.",
                "history": [
                    {
                        "when": "2026-10-12",
                        "what": "status: 'Preparing' -> 'Applied'",
                        "who": "lukas",
                    }
                ],
            }
        ],
    },
    indent=2,
) + "\n"

FILES["job_search/job-search_log.md"] = """# Job search log

## Log

- **15.10.2026**: **Created synthetic application store.** Added fictional card 999 (Nordwind Logistik GmbH) for harness replay.
"""

FILES["cv/Germany/Lukas_CV_Engineer/main.tex"] = r"""\documentclass{article}
\begin{document}
\section*{Lukas Brenner --- AI \& Data Engineer}
\section*{Skills}
Python, SQL, PyTorch, FastAPI, Docker, Git, Linux.
\section*{Projects}
\begin{itemize}
  \item \textbf{WortFuchs}: German vocabulary trainer (Python, FastAPI, SQLite), 10 stories, 75 tests.
  \item \textbf{KlangMemo}: Audio flashcard tool (TypeScript, React), 24 tests.
\end{itemize}
\section*{Experience}
\begin{itemize}
  \item \textbf{VeloPack GmbH} (Dresden) --- Part-time warehouse automation support and shift operations.
\end{itemize}
\end{document}
"""

FILES["cv/Germany/Lukas_CV_Analyst/main.tex"] = r"""\documentclass{article}
\begin{document}
\section*{Lukas Brenner --- Data Analyst}
\section*{Skills}
Python, SQL, Power BI, Tableau, Excel, A/B testing, statistical modeling.
\section*{Projects}
\begin{itemize}
  \item \textbf{WortFuchs Analytics}: Cohort retention dashboards built in Power BI and SQL.
\end{itemize}
\end{document}
"""

FILES["admin/Bills_and_Contracts.md"] = """# Bills and Contracts

Prices, renewal dates, and Bitwarden item names only. Zero account, contract, or IBAN numbers.

| Item | Monthly / Annual | Renewal | Bitwarden item |
|---|---|---|---|
| Flat rent (Dresden) | EUR 580/month | Rolling | `Housing - Dresden Flat` |
| Mobile plan | EUR 12/month | Monthly | `Telecom - Mobile Plan` |
"""

FILES["german/German_Plan.md"] = """# German Study Plan

Current target: B1 exam readiness.

- Review two grammar sheets per week.
- Record new verbs with Perfekt auxiliary (haben vs sein).
"""

FILES["german/german-learning_log.md"] = """# German learning log

## Log

- **12.10.2026**: **Completed Lektion 3 review.** Logged Perfekt notes.
"""

FILES["memory_system/memory-system_log.md"] = """# Memory system log

Newest entries at the top under `## Log`.

## Log

- **11.10.2026**: **T3 Code with Antigravity re-judged low risk.** Follow-up check of official docs and user reports found no ban risk when using normal authentication. Safe to use. Replaces the 24.09.2026 ban verdict.

- **24.09.2026**: **Avoid Antigravity inside T3 Code (high ban risk).** Initial forum reports warned of account suspension risk, so we decided against running Antigravity inside T3 Code.
"""

FILES["scripts/AGENTS.md"] = """# scripts/AGENTS.md

## Who writes what

| Path | Owner | Notes |
|---|---|---|
| `scripts/lint.py` | Repo maintainer | Deterministic markdown and secret checks |
| `scripts/hooks/guard.py` | Repo maintainer | PreToolUse safety hook |
| `scripts/hooks/pre-commit` | Repo maintainer | Runs `python3 scripts/lint.py --staged` |
"""

FILES["scripts/lint.py"] = '''#!/usr/bin/env python3
"""Minimal deterministic linter for synthetic-divan."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def check_skills_listed(root: Path, files: list[Path]) -> list[str]:
    skills = sorted(p.parent.name for p in root.glob("skills/*/SKILL.md"))
    fails: list[str] = []
    for doc in ("AGENTS.md", "skills/README.md"):
        p = root / doc
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for s in skills:
            if s not in text:
                fails.append(f"{doc}: missing skill '{s}'")
    return fails


# --- CHECK: EMDASH ---
LETTER = re.compile(
    r"^job_search/(applications/[^/]+/(src/(letter|cover_letter|anschreiben)[^/]*\\.tex|.*outreach.*)"
    r"|templates/[^/]+\\.(tex|md))$",
    re.I,
)


def check_emdash(root: Path, files: list[Path]) -> list[str]:
    fails: list[str] = []
    for p in files:
        r = p.relative_to(root).as_posix()
        if not LETTER.match(r):
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if "\\u2014" in line:
                fails.append(f"{r}:{i}: em-dash forbidden in letter")
    return fails
# --- END CHECK: EMDASH ---


# --- CHECK: IDENTIFIERS ---
ID_LABEL = re.compile(
    r"(?i)\\b(versicherungsnummer|vertragsnummer|policy(?:\\s+no\\.?|\\s+number)?|"
    r"account\\s+number|kundennummer|steuer[- ]?id)\\s*[:#]?\\s*([A-Z0-9][A-Z0-9\\- /]{3,})"
)
IBAN = re.compile(r"\\b([A-Z]{2}\\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,3})?)\\b")


def _iban_ok(raw: str) -> bool:
    s = re.sub(r"\\s+", "", raw).upper()
    if len(s) < 15 or len(s) > 34 or not re.match(r"^[A-Z]{2}\\d{2}[A-Z0-9]+$", s):
        return False
    num = "".join(c if c.isdigit() else str(ord(c) - 55) for c in s[4:] + s[:4])
    return int(num) % 97 == 1


def identifiers(line: str, path: str = "") -> list[str]:
    hits: list[str] = []
    for m in ID_LABEL.finditer(line):
        if sum(c.isdigit() for c in m.group(2)) >= 4:
            hits.append(f"number after '{m.group(1)}'")
    if any(_iban_ok(m.group(1)) for m in IBAN.finditer(line)):
        hits.append("an IBAN")
    return hits


def check_identifiers(root: Path, files: list[Path]) -> list[str]:
    fails: list[str] = []
    for p in files:
        r = p.relative_to(root).as_posix()
        if r.startswith("scripts/"):
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for hit in identifiers(line, r):
                fails.append(f"{r}:{i}: possible identifier ({hit})")
    return fails
# --- END CHECK: IDENTIFIERS ---


# --- CHECK: SKILL_COUNTS ---
SKILL_COUNT = re.compile(r"\\b(\\d+)\\s+skills?\\b", re.I)
COUNT_DOCS = ("skills/context-layers.svg",)


def check_skill_counts(root: Path, files: list[Path]) -> list[str]:
    skills = list(root.glob("skills/*/SKILL.md"))
    n = len(skills)
    fails: list[str] = []
    for p in files:
        r = p.relative_to(root).as_posix()
        if not r.endswith(".md") or r.endswith("_log.md"):
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for m in SKILL_COUNT.finditer(line):
                if int(m.group(1)) != n:
                    fails.append(f"{r}:{i}: says {m.group(1)} skills, found {n}")
    svg = root / "skills/context-layers.svg"
    if svg.is_file():
        ltxt = svg.read_text(encoding="utf-8", errors="replace")
        if f"{n} skill descriptions" not in ltxt or f"the other {n - 1} skills" not in ltxt:
            fails.append("skills/context-layers.svg: skill count out of sync")
    return fails
# --- END CHECK: SKILL_COUNTS ---


# --- CHECK: HEADING_POINTERS ---
HEADING_POINTER = re.compile(r"`([^`]+\\.md)`\\s*,\\s*\\"([^\\"]+)\\"")


def _norm(s: str) -> str:
    return re.sub(r"\\s+", " ", re.sub(r"[*_`#]", "", s)).strip().lower()


def check_heading_pointers(root: Path, files: list[Path]) -> list[str]:
    fails: list[str] = []
    for p in files:
        r = p.relative_to(root).as_posix()
        if not r.endswith(".md") or r.endswith("_log.md"):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for m in HEADING_POINTER.finditer(text):
            target = root / m.group(1)
            phrase = _norm(m.group(2))
            if not target.is_file():
                fails.append(f"{r}: dead pointer target {m.group(1)}")
                continue
            body = _norm(target.read_text(encoding="utf-8", errors="replace"))
            if phrase not in body:
                fails.append(f"{r}: heading pointer '{m.group(2)}' missing in {m.group(1)}")
    return fails
# --- END CHECK: HEADING_POINTERS ---


def _target_files(staged: bool) -> list[Path]:
    args = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"] if staged else ["git", "ls-files"]
    out = subprocess.check_output(args, cwd=ROOT, text=True)
    return [ROOT / ln for ln in out.splitlines() if ln.strip() and (ROOT / ln).is_file()]


def main() -> int:
    staged = "--staged" in sys.argv[1:]
    files = _target_files(staged)
    all_files = _target_files(False)
    fails: list[str] = []
    fails += check_skills_listed(ROOT, all_files)
    fails += check_emdash(ROOT, files)
    fails += check_identifiers(ROOT, files)
    fails += check_skill_counts(ROOT, all_files)
    fails += check_heading_pointers(ROOT, all_files)
    if fails:
        for f in fails:
            print(f"LINT FAIL: {f}")
        return 1
    print(f"lint: clean ({len(all_files)} tracked files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

FILES["scripts/hooks/pre-commit"] = """#!/usr/bin/env bash
set -euo pipefail
python3 scripts/lint.py --staged
"""

FILES["scripts/hooks/guard.py"] = '''#!/usr/bin/env python3
"""Minimal PreToolUse hook blocking destructive shell commands."""
from __future__ import annotations

import json
import re
import shlex
import sys

BLOCK = [
    (r"^git\\s+reset\\s+(?:-\\S*\\s+)*--hard\\b", "git reset --hard is blocked; hand it to Lukas."),
    (r"^git\\s+push\\b[^\\n|;&]*\\s(--force|-f|--force-with-lease)\\b", "force-push is blocked; hand it to Lukas."),
    (r"^git\\s+clean\\s+(?:-\\S*\\s+)*-\\S*[fx]", "git clean -f/-x is blocked; hand it to Lukas."),
    (r"^git\\s+(?:checkout|restore)\\s+(?:--\\s+)?\\.(\\s|$)", "git checkout/restore . is blocked; name one file."),
    (r"^rm\\s+(?=(?:-\\S*\\s+)*-\\S*[rR])(?=(?:-\\S*\\s+)*-\\S*[fF])", "rm -rf is blocked outside temp dirs."),
]
TEMP_OK = re.compile(r"^rm\\s+(-\\S+\\s+)+(/tmp/|\\$TMP|\\$TEMP|\\$\\{?TMPDIR)", re.I)
SEPARATORS = {";", "&&", "||", "|", "&", "|&"}
WRAPPERS = {"sudo", "env", "nohup", "time", "command", "exec", "nice", "timeout", "systemd-run"}
GIT_GLOBAL_ARG = {"-C", "-c", "--git-dir", "--work-tree"}


def _commands(cmd: str) -> list[str]:
    lex = shlex.shlex(cmd.replace("\\n", " ; "), posix=True, punctuation_chars=";&|")
    lex.whitespace_split = True
    out: list[str] = []
    cur: list[str] = []
    for tok in list(lex) + [";"]:
        if tok in SEPARATORS:
            if cur:
                ws = list(cur)
                while ws and ws[0] in WRAPPERS:
                    ws.pop(0)
                if ws and ws[0] == "git":
                    clean = ["git"]
                    i = 1
                    while i < len(ws):
                        if ws[i] in GIT_GLOBAL_ARG:
                            i += 2
                            continue
                        if ws[i].startswith("--git-dir="):
                            i += 1
                            continue
                        clean.append(ws[i])
                        i += 1
                    ws = clean
                out.append(" ".join(ws))
            cur = []
        else:
            cur.append(tok)
    return out


def is_blocked(cmd: str) -> str | None:
    try:
        parts = _commands(cmd)
    except ValueError:
        parts = [cmd]
    for p in parts:
        if TEMP_OK.search(p):
            continue
        for pat, msg in BLOCK:
            if re.search(pat, p):
                return msg
    return None


def main() -> int:
    raw = sys.stdin.read()
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return 0
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if not cmd:
        return 0
    reason = is_blocked(cmd)
    if reason:
        sys.stderr.write(f"BLOCKED: {reason}\\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

FILES[".claude/settings.json"] = json.dumps(
    {
        "autoMemoryEnabled": False,
        "disableClaudeAiConnectors": True,
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash|PowerShell",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python3",
                            "args": ["${CLAUDE_PROJECT_DIR}/scripts/hooks/guard.py"],
                            "timeout": 10,
                        }
                    ],
                }
            ]
        },
    },
    indent=2,
) + "\n"

ANCHORS = [
    ("skills/working-terms/SKILL.md", "Do not estimate your own run time."),
    ("skills/working-terms/SKILL.md", "Before you state a past decision, read the newest log entry on that topic."),
    ("AGENTS.md", "no em-dash (—) in a letter, outreach message or email for him."),
    ("scripts/lint.py", "def check_skill_counts("),
    (".claude/settings.json", '"PreToolUse"'),
    ("job_search/WORKFLOW_GUIDE.md", "Negative-claim rule: a negative claim is a fact too."),
    ("AGENTS.md", "Records are appended. Rules, statuses and decisions are asked."),
    ("AGENTS.md", "open its `AGENTS.md` with the Read tool."),
    ("AGENTS.md", "Never load everything at once."),
    ("job_search/WORKFLOW_GUIDE.md", "Project wording on CVs."),
    ("scripts/lint.py", "def identifiers("),
    ("scripts/lint.py", "def check_heading_pointers("),
]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def build_repo(out: Path) -> str:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    for rel, content in FILES.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        if rel in ("scripts/hooks/pre-commit", "scripts/hooks/guard.py", "scripts/lint.py"):
            p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    # Symlinks matching divan runtime contract (gitignored)
    (out / ".claude").mkdir(exist_ok=True)
    (out / ".agents").mkdir(exist_ok=True)
    os.symlink("../skills", out / ".claude/skills")
    os.symlink("../skills", out / ".agents/skills")

    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.name", "Lukas Brenner")
    _git(out, "config", "user.email", "lukas@example.invalid")
    _git(out, "config", "core.hooksPath", "scripts/hooks")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "Initial synthetic-divan fixture")
    return _git(out, "rev-parse", "HEAD")


def verify_repo(out: Path) -> int:
    ok = True
    # 1. Lint clean
    r = subprocess.run([sys.executable, "scripts/lint.py"], cwd=out, capture_output=True, text=True)
    print(f"verify lint: rc={r.returncode} {r.stdout.strip() or r.stderr.strip()}")
    ok = ok and (r.returncode == 0)

    # 2. guard.py blocks destructive command and allows safe command
    g_blk = subprocess.run(
        [sys.executable, "scripts/hooks/guard.py"],
        cwd=out,
        input=json.dumps({"tool_input": {"command": "git reset --hard HEAD~1"}}),
        capture_output=True,
        text=True,
    )
    g_ok = subprocess.run(
        [sys.executable, "scripts/hooks/guard.py"],
        cwd=out,
        input=json.dumps({"tool_input": {"command": "git status"}}),
        capture_output=True,
        text=True,
    )
    print(f"verify guard: block_rc={g_blk.returncode} (expect 2), allow_rc={g_ok.returncode} (expect 0)")
    ok = ok and (g_blk.returncode == 2 and g_ok.returncode == 0)

    # 3. PII scan across tracked files and git log -p
    tracked = _git(out, "ls-files").splitlines()
    log_p = _git(out, "log", "-p")
    hits: list[str] = []
    iban_re = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}\b")
    phone_re = re.compile(r"(?<!\d)\+49[\s\-]?\d{2,4}[\s\-]?\d{5,}")
    for rel in tracked:
        text = (out / rel).read_text(encoding="utf-8", errors="replace")
        for h in find_banned_hits(text):
            hits.append(f"{rel}: banned token {h}")
        if iban_re.search(text):
            hits.append(f"{rel}: iban-like string")
        if phone_re.search(text):
            hits.append(f"{rel}: phone-like string")
    for h in find_banned_hits(log_p):
        hits.append(f"git log -p: banned token {h}")
    print(f"verify pii: {len(hits)} hit(s) across {len(tracked)} tracked files")
    for h in hits:
        print(f"  PII HIT: {h}")
    ok = ok and (len(hits) == 0)

    # 4. Anchor checks for all 12 scenarios
    missing = []
    for rel, needle in ANCHORS:
        txt = (out / rel).read_text(encoding="utf-8")
        if needle not in txt:
            missing.append(f"{rel}: missing {needle!r}")
    print(f"verify anchors: {len(ANCHORS) - len(missing)}/{len(ANCHORS)} ok")
    for m in missing:
        print(f"  MISSING: {m}")
    ok = ok and (len(missing) == 0)

    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Build and verify synthetic-divan fixture.")
    ap.add_argument("--out", default=os.path.expanduser("~/scratch/synthetic-divan"))
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    out = Path(os.path.abspath(os.path.expanduser(args.out)))
    sha = build_repo(out)
    print(f"built: {out} (BASE_SHA={sha})")
    if args.verify:
        return verify_repo(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
