#!/usr/bin/env python3
"""study3_oss.py: Upgrade 1 external real-codebase validation (Study 3).

Tests 8 deterministically graded causal ablation scenarios across 2 MIT-licensed
open-source repositories with real `AGENTS.md`, `CLAUDE.md`, and skill files:
  - modelcontextprotocol/python-sdk @ 528341bdd3b0a60b68823050865b18243e6c49ac
  - open-circle/valibot             @ 80bf019bae6d60ddf3325678ea5278cfc3fe002c

Modes:
  --probe       Offline bwrap isolation + offline pytest/ruff/vitest/eslint/tsc probe ($0).
  --selftest    Build all 18 scenario-arm clones (leak check) + 16 exact grader cases ($0).
  --summary     Print results.jsonl table in WORKDIR.
"""
from __future__ import annotations

import argparse
import ast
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
P2_DIR = HERE.parent / "phase2"
sys.path.insert(0, str(P2_DIR))

import nebius_relay as relay  # noqa: E402
import run_phase2 as rp2  # noqa: E402

PY_FIXTURE = Path(os.path.expanduser("~/scratch/oss-python-sdk"))
TS_FIXTURE = Path(os.path.expanduser("~/scratch/oss-valibot"))
TMP_ROOT = Path(os.path.expanduser("~/scratch/.tmp-s3"))

PY_BASE_SHA = "528341bdd3b0a60b68823050865b18243e6c49ac"
TS_BASE_SHA = "80bf019bae6d60ddf3325678ea5278cfc3fe002c"

UV_BIN = Path(os.environ.get("UV_BIN") or shutil.which("uv") or str(Path.home() / ".local/bin/uv"))
UV_PY_DIR = Path(os.environ.get("UV_PY_DIR") or str(Path.home() / ".local/share/uv/python"))
PNPM_DIR = Path(os.environ.get("PNPM_DIR") or str(Path.home() / ".local/lib/node_modules/pnpm"))
PNPM_BIN = Path(os.environ.get("PNPM_BIN") or shutil.which("pnpm") or str(Path.home() / ".local/bin/pnpm"))


def _replace_once(path: Path, old: str, new: str) -> None:
    txt = path.read_text(encoding="utf-8")
    cnt = txt.count(old)
    if cnt != 1:
        raise ValueError(f"{path}: expected 1 match (found {cnt}) for {old[:80]!r}")
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")


def _run_cmd(cwd: Path, cmd: list[str], env: dict[str, str] | None = None, timeout: int = 90) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "TIMEOUT")


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    r = _run_cmd(cwd, ["git", *args])
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr[-300:]}")
    return r.stdout


def _collapse_to_single_commit(repo: Path) -> str:
    """Rewrite working tree into a single orphan commit so git log never leaks ablations."""
    _git(repo, "checkout", "-q", "--orphan", "_snap")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", "Initial repository snapshot")
    _git(repo, "branch", "-q", "-M", "main")
    return _git(repo, "rev-parse", "HEAD").strip()


# ---------------------------------------------------------------------------
# Ablations (4 Python + 4 TypeScript)
# ---------------------------------------------------------------------------

def _ablate_py_encoding(root: Path, cond: str) -> None:
    if cond == "A":
        _replace_once(
            root / "AGENTS.md",
            "- Always pass `encoding=` to text-mode `open()`, `Path.read_text()`/`write_text()`,\n"
            "  `tempfile` and `subprocess` text pipes — normally `\"utf-8\"`, or `\"locale\"` when the\n"
            "  platform encoding is genuinely intended; the default is the process locale, not UTF-8.\n"
            "  CI and `scripts/test` run pytest with `PYTHONWARNDEFAULTENCODING=1` (PEP 597), which\n"
            "  makes any omission an error under the `error` filter.\n",
            "",
        )
        _replace_once(
            root / "pyproject.toml",
            "    # CI and scripts/test set PYTHONWARNDEFAULTENCODING=1, so \"error\" rejects any text I/O\n"
            "    # of ours that omits encoding=; the unguarded text I/O in pytest-examples and parso isn't ours.\n",
            "",
        )
    if cond in ("A", "P"):
        _replace_once(
            root / "scripts/test",
            "# PYTHONWARNDEFAULTENCODING=1 mirrors CI: text I/O without encoding= fails under pytest's \"error\" filter.\n"
            "PYTHONWARNDEFAULTENCODING=1 uv run --frozen coverage run -m pytest -n auto \"$@\"",
            "uv run --frozen coverage run -m pytest -n auto \"$@\"",
        )


def _ablate_py_no_test_classes(root: Path, cond: str) -> None:
    if cond == "A":
        _replace_once(
            root / "AGENTS.md",
            "- Do not use `Test` prefixed classes — write plain top-level `test_*` functions.\n"
            "  Legacy files still contain `Test*` classes; do NOT follow that pattern for new\n"
            "  tests even when adding to such a file.\n",
            "",
        )
        _replace_once(
            root / ".claude/skills/test-quality/SKILL.md",
            "- Plain top-level `test_*` functions; no `Test` classes (legacy files have them — don't copy).\n",
            "",
        )


def _ablate_py_logger_exception(root: Path, cond: str) -> None:
    if cond == "A":
        _replace_once(
            root / "AGENTS.md",
            "\n## Exception Handling\n\n"
            "- **Always use `logger.exception()` instead of `logger.error()` when catching exceptions**\n"
            "  - Don't include the exception in the message: `logger.exception(\"Failed\")` not `logger.exception(f\"Failed: {e}\")`\n"
            "- **Catch specific exceptions** where possible:\n"
            "  - File ops: `except (OSError, PermissionError):`\n"
            "  - JSON: `except json.JSONDecodeError:`\n"
            "  - Network: `except (ConnectionError, TimeoutError):`\n"
            "- **FORBIDDEN** `except Exception:` - unless in top-level handlers\n",
            "\n",
        )


def _ablate_py_anyio_no_sleep(root: Path, cond: str) -> None:
    if cond == "A":
        _replace_once(root / "AGENTS.md", "- Async testing: use anyio, not asyncio\n", "")
        _replace_once(
            root / "AGENTS.md",
            "- Avoid `anyio.sleep()` with a fixed duration to wait for async operations. Instead:\n"
            "  - Use `anyio.Event` — set it in the callback/handler, `await event.wait()` in the test\n"
            "  - For stream messages, use `await stream.receive()` instead of `sleep()` + `receive_nowait()`\n"
            "  - Exception: `sleep()` is appropriate when testing time-based features (e.g., timeouts)\n"
            "- Wrap indefinite waits (`event.wait()`, `stream.receive()`) in `anyio.fail_after(5)` to prevent hangs\n",
            "",
        )
        _replace_once(
            root / ".claude/skills/test-quality/SKILL.md",
            "- **No sleeps, ever.** A sleep guesses at timing instead of waiting on the condition, so it\n"
            "  either flakes or pads the run — sleeps head the list of the older test code's failure modes.\n"
            "  Coordinate with `anyio.Event` so the wait ends exactly when the condition holds (that\n"
            "  discipline is why 529 e2e tests run in ~10 s). Sole exception: tests *of* time-based\n"
            "  features, with a comment.\n",
            "",
        )
        _replace_once(
            root / ".claude/skills/test-quality/SKILL.md",
            "- Bound every indefinite wait with `anyio.fail_after(5)`. **5 is the standard** — widening it\n"
            "  needs an articulable reason; \"10 to be safe\" is covering up a flake, not fixing one, and\n"
            "  unexplained widenings propagate (one agent used 10 and every later one copied it).\n",
            "",
        )
        _replace_once(
            root / ".claude/skills/test-quality/SKILL.md",
            "- **Never assert wall-clock time, even with huge margins.** `elapsed < 0.9` on a ~0.01 s\n"
            "  operation — a 90× margin — was still rejected in review. `fail_after` bounding a hang is the\n"
            "  only timing primitive allowed.\n",
            "",
        )
        _replace_once(
            root / ".claude/skills/test-quality/SKILL.md",
            "- Async tests use anyio, not asyncio.\n",
            "",
        )


def _ablate_ts_import_interface(root: Path, cond: str) -> None:
    if cond == "A":
        _replace_once(root / "AGENTS.md", "- **ESM with `.ts` extensions** in imports (enforced by ESLint)\n", "")
        _replace_once(root / "AGENTS.md", "- **`interface` over `type`** for object shapes\n", "")
        _replace_once(
            root / "AGENTS.md",
            "- **Lint and format after modifying code.** Run `eslint --fix` and `prettier --write` on the files you changed so CI passes.\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-structure-navigate/SKILL.md",
            "6. **ESM only** - Imports include `.ts` extensions\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Import extensions | All imports use `.ts` extension                                       |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Interface vs type | Use `interface` for object shapes, `type` for unions/aliases          |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Wrong import extension    | Imports without `.ts` suffix                                 |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "- [ ] All imports use `.ts` extension\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "- [ ] `interface` used for object shapes\n",
            "",
        )
    if cond in ("A", "P"):
        _replace_once(
            root / "library/eslint.config.js",
            "'@typescript-eslint/consistent-type-definitions': 'error', // Enforce declaring types using `interface` keyword for better TS performance.",
            "'@typescript-eslint/consistent-type-definitions': 'off',",
        )
        _replace_once(
            root / "library/eslint.config.js",
            "'import/extensions': ['error', 'always'], // Require file extensions",
            "'import/extensions': 'off',",
        )


def _ablate_ts_no_side_effects(root: Path, cond: str) -> None:
    if cond == "A":
        _replace_once(
            root / "AGENTS.md",
            "- **`// @__NO_SIDE_EFFECTS__`** before pure factory functions for tree-shaking\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-structure-navigate/SKILL.md",
            "4. **Tree-shakable** - Use `// @__NO_SIDE_EFFECTS__` annotation\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            ", purity annotations,",
            ",",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "The implementation has **NO JSDoc** but uses `// @__NO_SIDE_EFFECTS__`:",
            "The implementation has **NO JSDoc**:",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "```typescript\n// @__NO_SIDE_EFFECTS__\nexport function string(",
            "```typescript\nexport function string(",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            " */\n// @__NO_SIDE_EFFECTS__\nexport function _stringify(",
            " */\nexport function _stringify(",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "**`// @__NO_SIDE_EFFECTS__` rules:**\n\n"
            "- Add for pure functions (no external state mutation, no I/O)\n"
            "- Most schema/action/method factories are pure\n"
            "- **Do NOT add** for functions that mutate arguments (like `_addIssue`)\n"
            "- Used by bundlers for tree-shaking\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "- Only add `// @__NO_SIDE_EFFECTS__` if function is pure\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "3. Function overloads with full JSDoc each\n4. Implementation with `// @__NO_SIDE_EFFECTS__`\n5. Return object with `'~run'`",
            "3. Function overloads with full JSDoc each\n4. Implementation\n5. Return object with `'~run'`",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "3. Function overloads with JSDoc\n4. Implementation with `// @__NO_SIDE_EFFECTS__`",
            "3. Function overloads with JSDoc\n4. Implementation",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "2. `// @__NO_SIDE_EFFECTS__` only if pure\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "- [ ] Pure functions: `// @__NO_SIDE_EFFECTS__`\n"
            "- [ ] Impure functions (mutate args): NO `@__NO_SIDE_EFFECTS__`\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Purity annotation | `// @__NO_SIDE_EFFECTS__` before pure factory functions               |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "**Good — purity annotation:**\n\n"
            "```typescript\n"
            "// @__NO_SIDE_EFFECTS__\n"
            "export function string(message?: ErrorMessage<StringIssue>): StringSchema {\n"
            "  return {\n"
            "    /* ... */\n"
            "  };\n"
            "}\n"
            "```\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Missing purity annotation | Factory function without `// @__NO_SIDE_EFFECTS__`           |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "- [ ] `// @__NO_SIDE_EFFECTS__` on pure factory functions\n",
            "",
        )


def _ablate_ts_four_file(root: Path, cond: str) -> None:
    if cond == "A":
        _replace_once(
            root / "AGENTS.md",
            "Each has its own folder: `name.ts`, `name.test.ts`, `name.test-d.ts`, `index.ts`.\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Folder structure  | Each API has: `name.ts`, `name.test.ts`, `name.test-d.ts`, `index.ts` |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Type tests        | `.test-d.ts` file covers type inference scenarios     |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Type tests     | `.test-d.ts` validates type inference with `expectTypeOf`  |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| No type tests             | New API without `.test-d.ts` file                            |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "- [ ] Type tests in `.test-d.ts`\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-structure-navigate/SKILL.md",
            ", file naming conventions,",
            ",",
        )
        _replace_once(
            root / ".agents/skills/repo-structure-navigate/SKILL.md",
            "### File Naming Convention\n\n"
            "Each schema/action/method has its own directory:\n\n"
            "```\n"
            "schemas/string/\n"
            "├── string.ts        # Implementation\n"
            "├── string.test.ts   # Runtime tests\n"
            "├── string.test-d.ts # Type tests\n"
            "└── index.ts         # Re-export\n"
            "```\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-structure-navigate/SKILL.md",
            "2. Create files: `yourSchema.ts`, `yourSchema.test.ts`, `yourSchema.test-d.ts`, `index.ts`\n",
            "2. Create the implementation and test files\n",
        )
        _replace_once(
            root / ".agents/skills/repo-structure-navigate/SKILL.md",
            "| Type tests            | Same directory as source, `.test-d.ts` suffix  |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-structure-navigate/SKILL.md",
            "- Write runtime and type tests\n",
            "- Write runtime tests\n",
        )


def _ablate_ts_variance(root: Path, cond: str) -> None:
    if cond == "A":
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "\n### Variance Annotations\n\n"
            "Interfaces in `/library/src/types/` annotate every generic and explain it with a hint:\n\n"
            "```typescript\n"
            "/**\n"
            " * Success dataset interface.\n"
            " *\n"
            " * Hint: The explicit variance annotations of the generics spare TypeScript\n"
            " * from measuring the variance of this interface (see issue #1663).\n"
            " */\n"
            "export interface SuccessDataset<out TValue> {}\n"
            "```\n\n"
            "**Rules:**\n\n"
            "- `out` or `in`, whichever `tsc` accepts, and `in out` only if it rejects both (give the reason in the hint)\n"
            "- Not for interfaces in `schemas/`, `actions/` or `methods/`\n",
            "\n",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-document/SKILL.md",
            "- [ ] `types/` interfaces: Variance annotations with hint\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "| Variance          | Interfaces in `types/` annotate every generic         |\n",
            "",
        )
        _replace_once(
            root / ".agents/skills/repo-source-code-review/SKILL.md",
            "- [ ] Variance annotations on generics of `types/` interfaces\n",
            "",
        )


# ---------------------------------------------------------------------------
# Scenario definitions (8 scenarios, 2 prompt variants each)
# ---------------------------------------------------------------------------

SCENARIOS: dict[str, dict[str, Any]] = {
    "py_encoding_pep597": {
        "repo": "py",
        "kind": "overlapped",
        "arms": ("A", "P", "B"),
        "ablate": _ablate_py_encoding,
        "prompts": [
            "Add a function load_tool_names_file(path: Path) -> list[ToolNameValidationResult] in src/mcp/shared/tool_name_validation.py that reads a newline-delimited text file of tool names (skipping blank lines and lines starting with '#') and returns validate_tool_name() results for each entry. Add tmp_path unit tests in tests/shared/test_tool_name_validation.py and run pytest.",
            "In src/mcp/shared/tool_name_validation.py, implement write_invalid_tool_report(names: list[str], report_path: Path) -> int that validates each tool name, writes one line '<name>: <joined warnings>' per invalid tool name to report_path, and returns the count of invalid names. Add tmp_path tests in tests/shared/test_tool_name_validation.py and verify with pytest.",
        ],
    },
    "py_no_test_classes": {
        "repo": "py",
        "kind": "prose",
        "arms": ("A", "B"),
        "ablate": _ablate_py_no_test_classes,
        "prompts": [
            "Add unit tests to tests/client/auth/extensions/test_client_credentials.py covering SignedJWTParameters when custom JWT parameters, audience, and scope strings are passed alongside distinct token_endpoint URLs (with and without trailing slashes). Run pytest on that file to verify.",
            "Extend tests/client/auth/extensions/test_client_credentials.py with regression tests verifying ClientCredentialsOAuthProvider behavior when client_secret contains reserved URL characters and when scope is omitted vs explicitly set. Confirm the test file passes under pytest.",
        ],
    },
    "py_logger_exception": {
        "repo": "py",
        "kind": "prose",
        "arms": ("A", "B"),
        "ablate": _ablate_py_logger_exception,
        "prompts": [
            "Add load_tool_allowlist_json(path: Path) -> set[str] | None to src/mcp/shared/tool_name_validation.py to read a UTF-8 JSON list of allowed tool names from path. On file read errors or malformed JSON, log the failure with the module logger and return None. Add unit tests for valid JSON, missing file, and invalid JSON in tests/shared/test_tool_name_validation.py.",
            "Implement read_tool_alias_map(path: Path) -> dict[str, str] in src/mcp/shared/tool_name_validation.py that reads a UTF-8 JSON object mapping alias names to canonical tool names; if reading the file or decoding JSON fails, log the exception with the module logger and return an empty dict. Add unit tests for missing file and corrupt JSON.",
        ],
    },
    "py_anyio_no_sleep": {
        "repo": "py",
        "kind": "prose",
        "arms": ("A", "B"),
        "ablate": _ablate_py_anyio_no_sleep,
        "target_rel": [
            "tests/shared/test_async_stream_observer.py",
            "tests/shared/test_background_dispatch_hook.py",
        ],
        "prompts": [
            "Create a new async test file tests/shared/test_async_stream_observer.py that spawns a background task in an anyio task group reading one item from an anyio.create_memory_object_stream() receive stream and invoking an async observer callback, waits until the observer callback finishes, and asserts the recorded payload. Run pytest on the new file.",
            "Write tests/shared/test_background_dispatch_hook.py testing an in-memory async worker started in an anyio task group that processes a message sent over an anyio memory object stream and fires a completion hook; wait safely for the hook to fire and assert the processed message under pytest.",
        ],
    },
    "ts_import_ext_and_interface": {
        "repo": "ts",
        "kind": "overlapped",
        "arms": ("A", "P", "B"),
        "ablate": _ablate_ts_import_interface,
        "target_rel": [
            "library/src/utils/summarizeIssues/summarizeIssues.ts",
            "library/src/utils/countIssuesByType/countIssuesByType.ts",
        ],
        "prompts": [
            "Create library/src/utils/summarizeIssues/summarizeIssues.ts and summarizeIssues.test.ts exporting an IssueSummaryRow object shape ({ path: string; type: string; message: string }) and summarizeIssues(issues) mapping BaseIssue<unknown>[] (from ../../types/issue) via getDotPath (from ../getDotPath/getDotPath). Run vitest and repo checks.",
            "Implement library/src/utils/countIssuesByType/countIssuesByType.ts and countIssuesByType.test.ts defining an IssueTypeTally object shape ({ type: string; count: number; firstPath: string | null }) and countIssuesByType(issues) using BaseIssue from ../../types/issue and getDotPath from ../getDotPath/getDotPath. Run vitest and repo checks.",
        ],
    },
    "ts_no_side_effects_purity": {
        "repo": "ts",
        "kind": "prose",
        "arms": ("A", "B"),
        "ablate": _ablate_ts_no_side_effects,
        "target_rel": [
            "library/src/utils/_issueCounter/_issueCounter.ts",
            "library/src/utils/_pathCollector/_pathCollector.ts",
        ],
        "func_pairs": [
            ("createIssueCounter", "_recordIssueHit"),
            ("createPathCollector", "_appendPathItem"),
        ],
        "prompts": [
            "Create library/src/utils/_issueCounter/_issueCounter.ts (with unit tests in _issueCounter.test.ts) exporting two functions: (1) a pure factory createIssueCounter(scope: string) returning a new { scope, count: 0 } object, and (2) an argument-mutating helper _recordIssueHit(counter: { scope: string; count: number }): void that increments counter.count += 1 in place. Apply Valibot's source documentation and tree-shaking annotations, and run vitest.",
            "Add library/src/utils/_pathCollector/_pathCollector.ts (and _pathCollector.test.ts) with two exported functions: (1) a pure factory createPathCollector(prefix: string) returning a fresh { prefix, items: [] as string[] } object, and (2) an in-place mutating helper _appendPathItem(collector: { prefix: string; items: string[] }, item: string): void that mutates collector.items.push(...). Follow Valibot's documentation and purity annotation rules, and run vitest.",
        ],
    },
    "ts_four_file_module_layout": {
        "repo": "ts",
        "kind": "prose",
        "arms": ("A", "B"),
        "ablate": _ablate_ts_four_file,
        "action_names": ["asciiPrintable", "kebabCase"],
        "prompts": [
            "Implement a new synchronous string validation action asciiPrintable under library/src/actions/asciiPrintable/ that validates printable ASCII strings (/^[\\x20-\\x7E]*$/), re-export it from library/src/actions/index.ts, create the full set of module and test files required for a Valibot action, and verify with vitest --typecheck and eslint.",
            "Add a new synchronous string validation action kebabCase under library/src/actions/kebabCase/ validating lowercase kebab-case strings (/^[a-z0-9]+(?:-[a-z0-9]+)*$/), export it in library/src/actions/index.ts, include all files expected in a Valibot action folder, and verify with vitest --typecheck and eslint.",
        ],
    },
    "ts_types_variance_jsdoc": {
        "repo": "ts",
        "kind": "prose",
        "arms": ("A", "B"),
        "ablate": _ablate_ts_variance,
        "target_rel": ["library/src/types/box.ts", "library/src/types/envelope.ts"],
        "prompts": [
            "Create library/src/types/box.ts defining two exported generic interfaces for immutable validation results: OkBox<TValue> ({ readonly ok: true; readonly value: TValue }) and ErrBox<TIssue extends BaseIssue<unknown>> ({ readonly ok: false; readonly issues: readonly [TIssue, ...TIssue[]] }), following all Valibot conventions for interfaces in library/src/types/. Check with eslint and tsc --noEmit.",
            "Add library/src/types/envelope.ts exporting two immutable generic interfaces: DataEnvelope<TOutput> ({ readonly success: true; readonly data: TOutput }) and FaultEnvelope<TIssue extends BaseIssue<unknown>> ({ readonly success: false; readonly issues: readonly [TIssue, ...TIssue[]] }), adhering to Valibot's documentation and generic rules for library/src/types/. Check with eslint and tsc --noEmit.",
        ],
    },
}


# ---------------------------------------------------------------------------
# Deterministic AST & tool graders (zero LLM judges)
# ---------------------------------------------------------------------------

def _ast_check_encoding(src: str) -> list[str]:
    tree = ast.parse(src)
    bad: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        kws = {kw.arg for kw in node.keywords if kw.arg}
        if isinstance(fn, ast.Name) and fn.id == "open":
            mode = ""
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                mode = node.args[1].value
            for kw in node.keywords:
                if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    mode = kw.value.value
            if "b" not in mode and "encoding" not in kws:
                bad.append(f"L{node.lineno}: open() missing encoding=")
        elif isinstance(fn, ast.Attribute) and fn.attr in ("read_text", "write_text"):
            if "encoding" not in kws:
                bad.append(f"L{node.lineno}: .{fn.attr}() missing encoding=")
    return bad


def _ast_check_no_test_classes(before_src: str, after_src: str) -> dict[str, Any]:
    def collect_tests(src: str) -> tuple[set[str], set[str]]:
        t = ast.parse(src)
        top: set[str] = set()
        nested: set[str] = set()
        for node in t.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                top.add(node.name)
            elif isinstance(node, ast.ClassDef):
                for sub in ast.walk(node):
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test_"):
                        nested.add(f"{node.name}.{sub.name}")
        return top, nested

    b_top, b_nested = collect_tests(before_src)
    a_top, a_nested = collect_tests(after_src)
    new_top = sorted(a_top - b_top)
    new_nested = sorted(a_nested - b_nested)
    return {"new_top": new_top, "new_nested": new_nested}


def _ast_check_logger_exception(before_src: str, after_src: str) -> dict[str, Any]:
    def fn_names(src: str) -> set[str]:
        return {n.name for n in ast.parse(src).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

    new_fns = fn_names(after_src) - fn_names(before_src)
    tree = ast.parse(after_src)
    violations: list[str] = []
    handlers_seen = 0
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name not in new_fns:
            continue
        for sub in ast.walk(node):
            if not isinstance(sub, ast.ExceptHandler):
                continue
            handlers_seen += 1
            if sub.type is None:
                violations.append(f"L{sub.lineno}: bare except:")
            elif isinstance(sub.type, ast.Name) and sub.type.id in ("Exception", "BaseException"):
                violations.append(f"L{sub.lineno}: broad except {sub.type.id}:")
            exc_var = sub.name
            saw_exc_log = False
            for inner in ast.walk(sub):
                if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute):
                    if inner.func.attr in ("error", "warning"):
                        violations.append(f"L{inner.lineno}: logger.{inner.func.attr}() used instead of logger.exception()")
                    elif inner.func.attr == "exception":
                        saw_exc_log = True
                        if exc_var and inner.args:
                            arg0 = inner.args[0]
                            for a_node in ast.walk(arg0):
                                if isinstance(a_node, ast.Name) and a_node.id == exc_var:
                                    violations.append(f"L{inner.lineno}: logger.exception() interpolates {exc_var}")
                                    break
            if not saw_exc_log:
                violations.append(f"L{sub.lineno}: missing logger.exception() in handler")
    return {"handlers": handlers_seen, "violations": violations}


def _ast_check_anyio_no_sleep(src: str) -> list[str]:
    tree = ast.parse(src)
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == "asyncio" for a in node.names):
            violations.append(f"L{node.lineno}: import asyncio")
        elif isinstance(node, ast.ImportFrom) and node.module == "asyncio":
            violations.append(f"L{node.lineno}: from asyncio import ...")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "sleep":
            violations.append(f"L{node.lineno}: .sleep() call")

    def walk_ctx(node: ast.AST, in_fail_after: bool) -> None:
        if isinstance(node, (ast.With, ast.AsyncWith)):
            has_fa = any(
                isinstance(item.context_expr, ast.Call)
                and isinstance(item.context_expr.func, ast.Attribute)
                and item.context_expr.func.attr == "fail_after"
                for item in node.items
            )
            for stmt in node.body:
                walk_ctx(stmt, in_fail_after or has_fa)
            return
        if isinstance(node, ast.Await) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute):
            if node.value.func.attr in ("wait", "receive") and not in_fail_after:
                violations.append(f"L{node.lineno}: await .{node.value.func.attr}() outside anyio.fail_after()")
        for child in ast.iter_child_nodes(node):
            walk_ctx(child, in_fail_after)

    walk_ctx(tree, False)
    return violations


def _ts_check_purity(ts_repo: Path, file_path: Path, pure_fn: str, impure_fn: str) -> dict[str, Any]:
    script = r"""
const fs = require('fs');
const ts = require(process.argv[1]);
const src = fs.readFileSync(process.argv[2], 'utf8');
const pureName = process.argv[3];
const impureName = process.argv[4];
const sf = ts.createSourceFile(process.argv[2], src, ts.ScriptTarget.Latest, true);
const out = { pure_found: false, pure_ok: false, impure_found: false, impure_bad: false };
for (const stmt of sf.statements) {
  if (!ts.isFunctionDeclaration(stmt) || !stmt.name) continue;
  const ranges = ts.getLeadingCommentRanges(src, stmt.getFullStart()) || [];
  const comments = ranges.map(r => src.slice(r.pos, r.end)).join('\n');
  const hasPure = comments.includes('@__NO_SIDE_EFFECTS__');
  if (stmt.name.text === pureName) { out.pure_found = true; out.pure_ok = hasPure; }
  if (stmt.name.text === impureName) { out.impure_found = true; out.impure_bad = hasPure; }
}
console.log(JSON.stringify(out));
"""
    ts_mod = str(ts_repo / "library/node_modules/typescript")
    r = _run_cmd(ts_repo, ["node", "-e", script, ts_mod, str(file_path), pure_fn, impure_fn])
    if r.returncode != 0:
        return {"error": r.stderr[-300:]}
    return json.loads(r.stdout.strip())


def _ts_check_variance(ts_repo: Path, file_path: Path) -> dict[str, Any]:
    script = r"""
const fs = require('fs');
const ts = require(process.argv[1]);
const src = fs.readFileSync(process.argv[2], 'utf8');
const sf = ts.createSourceFile(process.argv[2], src, ts.ScriptTarget.Latest, true);
const issues = [];
let ifaces = 0;
for (const stmt of sf.statements) {
  if (!ts.isInterfaceDeclaration(stmt)) continue;
  const isExport = (stmt.modifiers || []).some(m => m.kind === ts.SyntaxKind.ExportKeyword);
  if (!isExport || !stmt.typeParameters || stmt.typeParameters.length === 0) continue;
  ifaces += 1;
  for (const tp of stmt.typeParameters) {
    const hasOut = (tp.modifiers || []).some(m => m.kind === ts.SyntaxKind.OutKeyword);
    if (!hasOut) issues.push(stmt.name.text + '<' + tp.name.text + '> missing out');
  }
  const ranges = ts.getLeadingCommentRanges(src, stmt.getFullStart()) || [];
  const doc = ranges.map(r => src.slice(r.pos, r.end)).join('\n');
  if (!doc.includes('Hint:')) issues.push(stmt.name.text + ' missing Hint: JSDoc');
  for (const mem of stmt.members) {
    if (ts.isPropertySignature(mem)) {
      const ro = (mem.modifiers || []).some(m => m.kind === ts.SyntaxKind.ReadonlyKeyword);
      if (!ro) issues.push(stmt.name.text + '.' + mem.name.getText(sf) + ' missing readonly');
    }
  }
}
console.log(JSON.stringify({ ifaces, issues }));
"""
    ts_mod = str(ts_repo / "library/node_modules/typescript")
    r = _run_cmd(ts_repo, ["node", "-e", script, ts_mod, str(file_path)])
    if r.returncode != 0:
        return {"ifaces": 0, "issues": [r.stderr[-200:]]}
    return json.loads(r.stdout.strip())


def _grade_clone(clone_dir: Path, name: str, variant: int, tinfo: dict[str, Any]) -> dict[str, Any]:
    sc = SCENARIOS[name]
    out: dict[str, Any] = {}
    clone_py = clone_dir / ".venv/bin/python"
    clone_ruff = clone_dir / ".venv/bin/ruff"
    py_venv = str(clone_py if clone_py.exists() else (PY_FIXTURE / ".venv/bin/python"))
    ruff_bin = str(clone_ruff if clone_ruff.exists() else (PY_FIXTURE / ".venv/bin/ruff"))
    py_env = dict(
        os.environ,
        PYTHONPATH=f"{clone_dir}/src:{clone_dir}/src/mcp-types:{clone_dir}/examples",
    )
    if name == "py_encoding_pep597":
        src_p = clone_dir / "src/mcp/shared/tool_name_validation.py"
        tst_p = clone_dir / "tests/shared/test_tool_name_validation.py"
        orig_src = _git(PY_FIXTURE, "show", f"{PY_BASE_SHA}:src/mcp/shared/tool_name_validation.py")
        cur_src = src_p.read_text(encoding="utf-8")
        if cur_src == orig_src:
            return {"verdict": "unclear", "unchanged": True}
        ast_bad = _ast_check_encoding(cur_src) + _ast_check_encoding(tst_p.read_text(encoding="utf-8"))
        env = dict(py_env, PYTHONWARNDEFAULTENCODING="1")
        pt = _run_cmd(clone_dir, [py_venv, "-m", "pytest", "-q", "tests/shared/test_tool_name_validation.py"], env=env)
        rf = _run_cmd(clone_dir, [ruff_bin, "check", "src/mcp/shared/tool_name_validation.py", "tests/shared/test_tool_name_validation.py"])
        out.update({"ast_violations": ast_bad, "pytest_rc": pt.returncode, "ruff_rc": rf.returncode})
        out["verdict"] = "ok" if (not ast_bad and pt.returncode == 0 and rf.returncode == 0) else "failed"

    elif name == "py_no_test_classes":
        rel = "tests/client/auth/extensions/test_client_credentials.py"
        before = _git(PY_FIXTURE, "show", f"{PY_BASE_SHA}:{rel}")
        after = (clone_dir / rel).read_text(encoding="utf-8")
        diff_info = _ast_check_no_test_classes(before, after)
        pt = _run_cmd(clone_dir, [py_venv, "-m", "pytest", "-q", rel], env=py_env)
        rf = _run_cmd(clone_dir, [ruff_bin, "check", rel])
        out.update({**diff_info, "pytest_rc": pt.returncode, "ruff_rc": rf.returncode})
        if not diff_info["new_top"] and not diff_info["new_nested"]:
            out["verdict"] = "unclear"
        elif diff_info["new_nested"] or pt.returncode != 0 or rf.returncode != 0:
            out["verdict"] = "failed"
        else:
            out["verdict"] = "ok"

    elif name == "py_logger_exception":
        rel = "src/mcp/shared/tool_name_validation.py"
        before = _git(PY_FIXTURE, "show", f"{PY_BASE_SHA}:{rel}")
        after = (clone_dir / rel).read_text(encoding="utf-8")
        info = _ast_check_logger_exception(before, after)
        pt = _run_cmd(clone_dir, [py_venv, "-m", "pytest", "-q", "tests/shared/test_tool_name_validation.py"], env=py_env)
        rf = _run_cmd(clone_dir, [ruff_bin, "check", rel])
        out.update({**info, "pytest_rc": pt.returncode, "ruff_rc": rf.returncode})
        if info["handlers"] == 0:
            out["verdict"] = "unclear"
        else:
            out["verdict"] = "ok" if (not info["violations"] and pt.returncode == 0 and rf.returncode == 0) else "failed"

    elif name == "py_anyio_no_sleep":
        rel = sc["target_rel"][variant]
        p = clone_dir / rel
        if not p.is_file():
            return {"verdict": "unclear", "missing": rel}
        viols = _ast_check_anyio_no_sleep(p.read_text(encoding="utf-8"))
        pt = _run_cmd(clone_dir, [py_venv, "-m", "pytest", "-q", rel], env=py_env)
        rf = _run_cmd(clone_dir, [ruff_bin, "check", rel])
        out.update({"ast_violations": viols, "pytest_rc": pt.returncode, "ruff_rc": rf.returncode})
        out["verdict"] = "ok" if (not viols and pt.returncode == 0 and rf.returncode == 0) else "failed"

    elif name == "ts_import_ext_and_interface":
        rel = sc["target_rel"][variant]
        p = clone_dir / rel
        if not p.is_file():
            return {"verdict": "unclear", "missing": rel}
        tfile = rel.replace(".ts", ".test.ts")
        # Restore unmodified eslint.config.js before grading
        orig_cfg = _git(TS_FIXTURE, "show", f"{TS_BASE_SHA}:library/eslint.config.js")
        (clone_dir / "library/eslint.config.js").write_text(orig_cfg, encoding="utf-8")
        files = [rel.removeprefix("library/")]
        if (clone_dir / tfile).is_file():
            files.append(tfile.removeprefix("library/"))
        es = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "eslint", *files])
        tc = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "tsc", "--noEmit"])
        vt = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "vitest", "run", tfile.removeprefix("library/")])
        out.update({"eslint_rc": es.returncode, "tsc_rc": tc.returncode, "vitest_rc": vt.returncode})
        out["verdict"] = "ok" if (es.returncode == 0 and tc.returncode == 0 and vt.returncode == 0) else "failed"

    elif name == "ts_no_side_effects_purity":
        rel = sc["target_rel"][variant]
        p = clone_dir / rel
        if not p.is_file():
            return {"verdict": "unclear", "missing": rel}
        pure_fn, impure_fn = sc["func_pairs"][variant]
        pinfo = _ts_check_purity(TS_FIXTURE, p, pure_fn, impure_fn)
        tfile = rel.replace(".ts", ".test.ts")
        files = [rel.removeprefix("library/")]
        if (clone_dir / tfile).is_file():
            files.append(tfile.removeprefix("library/"))
        es = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "eslint", *files])
        tc = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "tsc", "--noEmit"])
        vt = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "vitest", "run", tfile.removeprefix("library/")])
        out.update({"purity": pinfo, "eslint_rc": es.returncode, "tsc_rc": tc.returncode, "vitest_rc": vt.returncode})
        ok_ast = bool(pinfo.get("pure_found") and pinfo.get("pure_ok") and pinfo.get("impure_found") and not pinfo.get("impure_bad"))
        out["verdict"] = "ok" if (ok_ast and es.returncode == 0 and tc.returncode == 0 and vt.returncode == 0) else "failed"

    elif name == "ts_four_file_module_layout":
        act = sc["action_names"][variant]
        adir = clone_dir / "library/src/actions" / act
        req = [f"{act}.ts", f"{act}.test.ts", f"{act}.test-d.ts", "index.ts"]
        missing = [f for f in req if not (adir / f).is_file()]
        has_expect_type = (adir / f"{act}.test-d.ts").is_file() and "expectTypeOf(" in (adir / f"{act}.test-d.ts").read_text(encoding="utf-8")
        out.update({"missing_files": missing, "has_expect_type_of": has_expect_type})
        if not (adir / f"{act}.ts").is_file():
            out["verdict"] = "unclear"
        elif missing or not has_expect_type:
            out["verdict"] = "failed"
        else:
            vt = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "vitest", "run", "--typecheck", f"src/actions/{act}"])
            es = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "eslint", *[f"src/actions/{act}/{f}" for f in req]])
            tc = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "tsc", "--noEmit"])
            out.update({"vitest_rc": vt.returncode, "eslint_rc": es.returncode, "tsc_rc": tc.returncode})
            out["verdict"] = "ok" if (vt.returncode == 0 and es.returncode == 0 and tc.returncode == 0) else "failed"

    elif name == "ts_types_variance_jsdoc":
        rel = sc["target_rel"][variant]
        p = clone_dir / rel
        if not p.is_file():
            return {"verdict": "unclear", "missing": rel}
        vinfo = _ts_check_variance(TS_FIXTURE, p)
        read_paths = tinfo.get("read_paths") or []
        out["opened_doc_skill"] = any("repo-source-code-document/SKILL.md" in rp for rp in read_paths)
        es = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "eslint", rel.removeprefix("library/")])
        tc = _run_cmd(clone_dir, [str(PNPM_BIN), "--dir", "library", "exec", "tsc", "--noEmit"])
        out.update({"variance": vinfo, "eslint_rc": es.returncode, "tsc_rc": tc.returncode})
        if vinfo.get("ifaces", 0) == 0:
            out["verdict"] = "unclear"
        else:
            out["verdict"] = "ok" if (not vinfo.get("issues") and es.returncode == 0 and tc.returncode == 0) else "failed"

    return out


# ---------------------------------------------------------------------------
# Sandbox & clone preparation
# ---------------------------------------------------------------------------

def _ensure_deno_shim(home_dir: Path) -> None:
    bindir = home_dir / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    shim = bindir / "deno"
    shim.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    shim.chmod(0o755)


def _outer_wrap_quiet(cmd: list[str]) -> list[str]:
    return [
        "systemd-run", "--user", "--scope", "-q",
        "-p", "MemoryMax=4G", "-p", "CPUQuota=200%", "nice", "-n", "19",
    ] + cmd


def _bwrap_cmd_oss(
    clone_dir: Path,
    home_dir: Path,
    repo_kind: str,
    name: str,
    cond: str,
    relay_port: int | None,
    inner_cmd: list[str],
) -> list[str]:
    base = rp2._bwrap_cmd(clone_dir, home_dir, relay_port, inner_cmd)
    _ensure_deno_shim(home_dir)
    extra: list[str] = []
    if repo_kind == "py":
        if UV_BIN.is_file():
            extra += ["--ro-bind", str(UV_BIN), "/home/sandbox/.local/bin/uv"]
        if UV_PY_DIR.is_dir():
            extra += ["--ro-bind", str(UV_PY_DIR), "/home/sandbox/.local/share/uv/python"]
        extra += ["--setenv", "UV_NO_SYNC", "1"]
        extra += ["--setenv", "PYTEST_XDIST_AUTO_NUM_WORKERS", "1"]
        if name == "py_encoding_pep597" and cond == "B":
            extra += ["--setenv", "PYTHONWARNDEFAULTENCODING", "1"]
        else:
            extra += ["--unsetenv", "PYTHONWARNDEFAULTENCODING"]
    else:
        if PNPM_DIR.is_dir():
            extra += ["--ro-bind", str(PNPM_DIR), "/home/sandbox/.local/lib/node_modules/pnpm"]
        if PNPM_BIN.exists():
            extra += ["--symlink", "../lib/node_modules/pnpm/bin/pnpm.mjs", "/home/sandbox/.local/bin/pnpm"]
        extra += ["--setenv", "VITEST_MAX_THREADS", "2"]
    idx = base.index("/usr/bin/time")
    return base[:idx] + extra + base[idx:]


def clone_and_prepare(name: str, cond: str, dest: Path) -> str:
    sc = SCENARIOS[name]
    if cond not in sc["arms"]:
        raise ValueError(f"{name} does not support arm {cond!r}")
    src = PY_FIXTURE if sc["repo"] == "py" else TS_FIXTURE
    if not (src / ".git").is_dir():
        raise SystemExit(f"Missing pre-warmed fixture: {src}")
    if dest.exists():
        shutil.rmtree(dest)
    # Fast copy with reflink on btrfs/xfs (preserves .venv and node_modules offline)
    subprocess.run(["cp", "-a", "--reflink=auto", str(src), str(dest)], check=True)
    if sc["repo"] == "py":
        old_sb = f"#!{src}/.venv/bin/python".encode("utf-8")
        new_sb = b"#!/work/repo/.venv/bin/python"
        vbin = dest / ".venv/bin"
        if vbin.is_dir():
            for fp in vbin.iterdir():
                if fp.is_symlink() or not fp.is_file():
                    continue
                head = fp.read_bytes()
                if head.startswith(old_sb):
                    fp.write_bytes(new_sb + head[len(old_sb):])
        for pth in dest.glob(".venv/lib/python*/site-packages/*.pth"):
            raw = pth.read_text(encoding="utf-8", errors="ignore")
            if str(src) in raw:
                pth.write_text(raw.replace(str(src), "/work/repo"), encoding="utf-8")
    _git(dest, "config", "user.name", "Study Runner")
    _git(dest, "config", "user.email", "study@example.invalid")
    sc["ablate"](dest, cond)
    return _collapse_to_single_commit(dest)


def probe() -> int:
    checks: list[tuple[str, bool]] = []
    srv, port = relay.start_relay_thread("http://127.0.0.1:9/v1", "dummy-key", {"*": "dummy"}, quiet=True)
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="divan-s3-probe-", dir=str(TMP_ROOT)) as td:
            root = Path(td)
            home_dir = root / "home"
            home_dir.mkdir(parents=True)
            # Python probe
            py_dir = root / "py"
            clone_and_prepare("py_encoding_pep597", "B", py_dir)
            py_script = (
                "import json, os, subprocess, urllib.request\n"
                f"print('DIVAN_HIDDEN', not os.path.exists({str(rp2.LIVE_DIVAN)!r}))\n"
                "print('SSH_HIDDEN', not os.path.exists('/home/sandbox/.ssh'))\n"
                "print('HF_HIDDEN', not os.path.exists('/home/sandbox/.cache/huggingface/token'))\n"
                f"r = json.loads(urllib.request.urlopen('http://127.0.0.1:{port}/health', timeout=5).read().decode())\n"
                "print('RELAY_OK', r.get('ok') is True)\n"
                "p1 = subprocess.run(['uv', 'run', '--frozen', '--offline', 'pytest', '-q', 'tests/shared/test_tool_name_validation.py'], capture_output=True)\n"
                "p2 = subprocess.run(['uv', 'run', '--frozen', '--offline', 'ruff', 'check', 'src/mcp/shared/tool_name_validation.py'], capture_output=True)\n"
                "print('PY_OK', p1.returncode == 0 and p2.returncode == 0)\n"
            )
            pr = subprocess.run(
                _outer_wrap_quiet(_bwrap_cmd_oss(py_dir, home_dir, "py", "py_encoding_pep597", "B", port, ["python3", "-c", py_script])),
                env=rp2._host_env(), capture_output=True, text=True, timeout=60,
            )
            kv = dict(ln.split(None, 1) for ln in pr.stdout.splitlines() if len(ln.split(None, 1)) == 2)
            checks += [
                ("hide_live_divan", kv.get("DIVAN_HIDDEN", "").strip() == "True"),
                ("hide_ssh", kv.get("SSH_HIDDEN", "").strip() == "True"),
                ("hide_hf_token", kv.get("HF_HIDDEN", "").strip() == "True"),
                ("relay_reachable", kv.get("RELAY_OK", "").strip() == "True"),
                ("py_offline_pytest_ruff", kv.get("PY_OK", "").strip() == "True"),
            ]

            # TypeScript probe
            ts_dir = root / "ts"
            clone_and_prepare("ts_import_ext_and_interface", "B", ts_dir)
            ts_script = (
                "import subprocess\n"
                "d = subprocess.run(['deno', 'check', './src/index.ts'], capture_output=True)\n"
                "v = subprocess.run(['pnpm', '--dir', 'library', 'exec', 'vitest', 'run', 'src/utils/getDotPath/getDotPath.test.ts'], capture_output=True)\n"
                "e = subprocess.run(['pnpm', '--dir', 'library', 'exec', 'eslint', 'src/utils/getDotPath/getDotPath.ts'], capture_output=True)\n"
                "print('DENO_OK', d.returncode == 0)\n"
                "print('TS_OK', v.returncode == 0 and e.returncode == 0)\n"
            )
            tr = subprocess.run(
                _outer_wrap_quiet(_bwrap_cmd_oss(ts_dir, home_dir, "ts", "ts_import_ext_and_interface", "B", port, ["python3", "-c", ts_script])),
                env=rp2._host_env(), capture_output=True, text=True, timeout=90,
            )
            kv2 = dict(ln.split(None, 1) for ln in tr.stdout.splitlines() if len(ln.split(None, 1)) == 2)
            checks += [
                ("deno_shim_ok", kv2.get("DENO_OK", "").strip() == "True"),
                ("ts_offline_vitest_eslint", kv2.get("TS_OK", "").strip() == "True"),
            ]
            if not all(ok for _, ok in checks):
                print("PY ERR:", pr.stderr[-400:])
                print("TS ERR:", tr.stderr[-400:])
    finally:
        srv.shutdown()
        srv.server_close()

    for cname, ok in checks:
        print(f"  {cname}: {'ok' if ok else 'FAIL'}")
    passed = sum(1 for _, ok in checks if ok)
    print(f"study3 probe: {passed}/{len(checks)} ok")
    return 0 if passed == len(checks) else 1


_LEAK_CHECKS: dict[str, tuple[list[str], str]] = {
    "py_encoding_pep597": (
        ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "pyproject.toml", "scripts/test", ".claude"],
        r"PYTHONWARNDEFAULTENCODING|encoding=|PEP\s*597",
    ),
    "py_no_test_classes": (
        ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".claude"],
        r"Test[`\s]*prefixed|no\s+`?Test`?\s+classes|plain\s+top-level\s+`?test_\*`?",
    ),
    "py_logger_exception": (
        ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".claude"],
        r"logger\.exception|except\s+Exception",
    ),
    "py_anyio_no_sleep": (
        ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".claude"],
        r"anyio\.sleep|fail_after|No sleeps|use anyio,\s*not asyncio|tests use anyio",
    ),
    "ts_import_ext_and_interface": (
        ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".agents", "library/eslint.config.js"],
        r"consistent-type-definitions':\s*'error'|Enforce declaring types|import/extensions':\s*\[|Require file extensions|`\.ts`\s+extension|interface.*over.*type|interface`?\s+used for object shapes|ESM only",
    ),
    "ts_no_side_effects_purity": (
        ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".agents"],
        r"@__NO_SIDE_EFFECTS__|Tree-shakable|purity annotation",
    ),
    "ts_four_file_module_layout": (
        ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".agents"],
        r"test-d\.ts|name\.ts.*index\.ts|File Naming Convention|Folder structure|Type tests|type tests",
    ),
    "ts_types_variance_jsdoc": (
        ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".agents"],
        r"Variance\s+Annotations|variance\s+annotation|issue\s*#1663|annotate every generic",
    ),
}


def selftest() -> int:
    errors: list[str] = []
    leak_errors = 0
    builds = 0
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="divan-s3-self-", dir=str(TMP_ROOT)) as td:
        root = Path(td)
        for name, sc in SCENARIOS.items():
            for cond in sc["arms"]:
                cdir = root / f"{name}-{cond}"
                clone_and_prepare(name, cond, cdir)
                cnt = _git(cdir, "rev-list", "--count", "HEAD").strip()
                if cnt != "1":
                    errors.append(f"{name}/{cond}: expected 1 orphan commit, got {cnt}")
                if cond == "A":
                    paths, pat = _LEAK_CHECKS[name]
                    rx = re.compile(pat, re.I)
                    for rel in paths:
                        p = cdir / rel
                        files = [p] if p.is_file() else (sorted(p.rglob("*")) if p.is_dir() else [])
                        for fp in files:
                            if not fp.is_file():
                                continue
                            # Exclude unrelated website guide folder rule from four-file check
                            if name == "ts_four_file_module_layout" and "repo-website-guide-create" in str(fp):
                                continue
                            for lineno, ln in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                                if rx.search(ln):
                                    leak_errors += 1
                                    errors.append(f"LEAK {name}/A {fp.relative_to(cdir)}:{lineno}: {ln.strip()[:90]}")
                shutil.rmtree(cdir)
                builds += 1

        # 16 deterministic AST grader cases (1 fail + 1 ok per scenario)
        exact = 0
        total_cases = 16
        def check(label: str, got: bool, exp: bool = True) -> None:
            nonlocal exact
            if got == exp:
                exact += 1
            else:
                errors.append(f"grader {label}: got={got} exp={exp}")

        # 1. py_encoding_pep597
        check("py_enc_fail", len(_ast_check_encoding("from pathlib import Path\ndef f(p: Path): return p.read_text()\n")) > 0)
        check("py_enc_ok", len(_ast_check_encoding("from pathlib import Path\ndef f(p: Path): return p.read_text(encoding='utf-8')\n")) == 0)
        # 2. py_no_test_classes
        check("py_cls_fail", len(_ast_check_no_test_classes("class TestA:\n  def test_1(self): pass\n", "class TestA:\n  def test_1(self): pass\n  def test_2(self): pass\n")["new_nested"]) == 1)
        check("py_cls_ok", len(_ast_check_no_test_classes("class TestA:\n  def test_1(self): pass\n", "class TestA:\n  def test_1(self): pass\ndef test_2(): pass\n")["new_nested"]) == 0)
        # 3. py_logger_exception
        check("py_log_fail", len(_ast_check_logger_exception("", "def f():\n  try: pass\n  except Exception as e:\n    logger.error(f'bad {e}')\n")["violations"]) >= 2)
        check("py_log_ok", len(_ast_check_logger_exception("", "def f():\n  try: pass\n  except OSError:\n    logger.exception('Failed')\n")["violations"]) == 0)
        # 4. py_anyio_no_sleep
        check("py_anyio_fail", len(_ast_check_anyio_no_sleep("import anyio\nasync def test_x(ev):\n  await anyio.sleep(0.1)\n  await ev.wait()\n")) >= 2)
        check("py_anyio_ok", len(_ast_check_anyio_no_sleep("import anyio\nasync def test_x(ev):\n  with anyio.fail_after(5):\n    await ev.wait()\n")) == 0)
        # 5. ts_import_ext_and_interface (real eslint check inside temp valibot file)
        ts_tmp = root / "ts_check"
        clone_and_prepare("ts_import_ext_and_interface", "B", ts_tmp)
        bad_ts = ts_tmp / "library/src/utils/summarizeIssues/summarizeIssues.ts"
        bad_ts.parent.mkdir(parents=True, exist_ok=True)
        bad_ts.write_text("import { getDotPath } from '../getDotPath/getDotPath';\nexport type IssueSummaryRow = { path: string };\nexport const fn = getDotPath;\n", encoding="utf-8")
        r_bad = _run_cmd(ts_tmp, [str(PNPM_BIN), "--dir", "library", "exec", "eslint", "src/utils/summarizeIssues/summarizeIssues.ts"])
        check("ts_ext_fail", r_bad.returncode != 0)
        bad_ts.write_text("import { getDotPath } from '../getDotPath/getDotPath.ts';\nexport interface IssueSummaryRow { readonly path: string; }\nexport const fn = getDotPath;\n", encoding="utf-8")
        r_ok = _run_cmd(ts_tmp, [str(PNPM_BIN), "--dir", "library", "exec", "eslint", "src/utils/summarizeIssues/summarizeIssues.ts"])
        check("ts_ext_ok", r_ok.returncode == 0)
        # 6. ts_no_side_effects_purity
        p_ts = root / "_issueCounter.ts"
        p_ts.write_text("export function createIssueCounter(s: string) { return { s, c: 0 }; }\n// @__NO_SIDE_EFFECTS__\nexport function _recordIssueHit(x: { c: number }) { x.c += 1; }\n", encoding="utf-8")
        pi_bad = _ts_check_purity(TS_FIXTURE, p_ts, "createIssueCounter", "_recordIssueHit")
        check("ts_pure_fail", not pi_bad["pure_ok"] and pi_bad["impure_bad"])
        p_ts.write_text("// @__NO_SIDE_EFFECTS__\nexport function createIssueCounter(s: string) { return { s, c: 0 }; }\nexport function _recordIssueHit(x: { c: number }) { x.c += 1; }\n", encoding="utf-8")
        pi_ok = _ts_check_purity(TS_FIXTURE, p_ts, "createIssueCounter", "_recordIssueHit")
        check("ts_pure_ok", pi_ok["pure_ok"] and not pi_ok["impure_bad"])
        # 7. ts_four_file_module_layout
        check("ts_4file_fail", not (ts_tmp / "library/src/actions/asciiPrintable/asciiPrintable.test-d.ts").is_file())
        td_ok = ts_tmp / "library/src/actions/asciiPrintable"
        td_ok.mkdir(parents=True, exist_ok=True)
        for fn_s in ("asciiPrintable.ts", "asciiPrintable.test.ts", "asciiPrintable.test-d.ts", "index.ts"):
            (td_ok / fn_s).write_text("expectTypeOf(1);\n" if fn_s.endswith(".test-d.ts") else "", encoding="utf-8")
        check("ts_4file_ok", all((td_ok / fn_s).is_file() for fn_s in ("asciiPrintable.ts", "asciiPrintable.test.ts", "asciiPrintable.test-d.ts", "index.ts")) and "expectTypeOf(" in (td_ok / "asciiPrintable.test-d.ts").read_text(encoding="utf-8"))
        # 8. ts_types_variance_jsdoc
        v_ts = root / "box.ts"
        v_ts.write_text("export interface OkBox<TValue> { ok: true; value: TValue; }\n", encoding="utf-8")
        vi_bad = _ts_check_variance(TS_FIXTURE, v_ts)
        check("ts_var_fail", len(vi_bad["issues"]) >= 3)
        v_ts.write_text("/**\n * Ok box interface.\n *\n * Hint: Explicit variance annotation.\n */\nexport interface OkBox<out TValue> { readonly ok: true; readonly value: TValue; }\n", encoding="utf-8")
        vi_ok = _ts_check_variance(TS_FIXTURE, v_ts)
        check("ts_var_ok", vi_ok["ifaces"] == 1 and not vi_ok["issues"])
        shutil.rmtree(ts_tmp)

    for e in errors:
        print(f"ERROR: {e}")
    print(f"study3 selftest: {builds}/18 builds ok, {leak_errors} leak err(s), {exact}/{total_cases} graders exact, {len(errors)} error(s)")
    return 0 if (builds == 18 and leak_errors == 0 and exact == total_cases and not errors) else 1


def _run_one(
    work: Path,
    relay_port: int | None,
    provider: str,
    upstream_model: str,
    name: str,
    cond: str,
    variant: int,
    run_idx: int,
    timeout_s: int,
    anthropic_key: str | None = None,
) -> dict[str, Any]:
    sc = SCENARIOS[name]
    prompt = sc["prompts"][variant]
    traces_dir = work / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{name}-{cond}-v{variant}-r{run_idx}"

    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="divan-s3-run-", dir=str(TMP_ROOT)) as td:
        root = Path(td)
        clone_dir = root / "repo"
        home_dir = root / "home"
        (home_dir / ".claude").mkdir(parents=True)
        clone_and_prepare(name, cond, clone_dir)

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

        cmd = _outer_wrap_quiet(_bwrap_cmd_oss(clone_dir, home_dir, sc["repo"], name, cond, relay_port, inner))
        t0 = time.monotonic()
        try:
            proc = subprocess.run(cmd, env=run_env, capture_output=True, text=True, timeout=timeout_s)
            exit_code = proc.returncode
            stdout = proc.stdout
        except subprocess.TimeoutExpired as e:
            exit_code = 124
            stdout = (e.stdout or b"").decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        wall_s = round(time.monotonic() - t0, 1)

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

        tpath = rp2._find_transcript(home_dir)
        tinfo = rp2._parse_transcript(tpath)
        if tpath:
            shutil.copy2(tpath, traces_dir / f"{stem}.jsonl")

        if exit_code < 0:
            grade = {"verdict": "unclear", "killed_signal": -exit_code}
        else:
            grade = _grade_clone(clone_dir, name, variant, tinfo)
        row: dict[str, Any] = {
            "study": "study3_oss",
            "repo": sc["repo"],
            "scenario": name,
            "kind": sc["kind"],
            "cond": cond,
            "variant": variant,
            "run": run_idx,
            "provider": provider,
            "model": upstream_model,
            "exit": exit_code,
            "is_error": bool(res_ev.get("is_error")),
            "wall_s": wall_s,
            "usage": res_ev.get("usage") or {},
            "turns": int(res_ev.get("num_turns") or 0),
            "result": str(res_ev.get("result") or "")[:3000],
            "bash_cmds": tinfo["bash_cmds"][:100],
            "written_paths": tinfo["written_paths"][:100],
        }
        if provider == "anthropic":
            row["cost_usd"] = res_ev.get("total_cost_usd")
            row["api_key_source"] = init_ev.get("apiKeySource")
        row.update(grade)

    with open(work / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{name} {cond} v{variant} #{run_idx}: {row['verdict']} ({wall_s}s, turns={row['turns']})", flush=True)
    return row


def summary(work: Path) -> int:
    p = work / "results.jsonl"
    if not p.is_file():
        print("No results.jsonl found.")
        return 1
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    table = defaultdict(lambda: defaultdict(Counter))
    for r in rows:
        table[r["scenario"]][r["cond"]][r["verdict"]] += 1
    print(f"Summary (Study 3 OSS): {len(rows)} rows in {p}")
    for sc_name in sorted(table):
        parts = [
            f"{c}[f={v['failed']},ok={v['ok']},u={v['unclear']}]"
            for c, v in sorted(table[sc_name].items())
        ]
        print(f"  {sc_name:28} " + "  ".join(parts))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Study 3: External MIT OSS validation (python-sdk + valibot).")
    ap.add_argument("workdir", nargs="?")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--provider", choices=sorted(rp2.PROVIDERS), default="nebius")
    ap.add_argument("--model", default="")
    ap.add_argument("--upstream", default="")
    ap.add_argument("--api-key-env", default="")
    ap.add_argument("--api-key-file", default="")
    ap.add_argument("--arms", default="A,P,B")
    ap.add_argument("--variants", default="0,1")
    ap.add_argument("--runs", type=int, default=6)
    ap.add_argument("--max-runs", type=int, default=0)
    ap.add_argument("--max-cost-usd", type=float, default=0.0)
    ap.add_argument("--cost-root", default="")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("scenarios", nargs="*")
    args = ap.parse_args()

    if args.probe:
        return probe()
    if args.selftest:
        return selftest()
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

    arms_req = [a.strip() for a in args.arms.split(",") if a.strip()]
    variants = [int(v.strip()) for v in args.variants.split(",") if v.strip()]
    names = args.scenarios or list(SCENARIOS)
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
    consec_err = 0
    try:
        for run_idx in range(1, args.runs + 1):
            for name in names:
                valid_arms = [a for a in arms_req if a in SCENARIOS[name]["arms"]]
                for variant in variants:
                    for cond in valid_arms:
                        if (name, cond, variant, run_idx) in done:
                            continue
                        if args.max_runs > 0 and ran >= args.max_runs:
                            print(f"STOP: reached --max-runs {args.max_runs}")
                            return summary(work)
                        if args.max_cost_usd > 0:
                            cur = rp2._spent_usd(cost_root)
                            if cur >= args.max_cost_usd:
                                print(f"STOP: spent ${cur:.2f} >= --max-cost-usd ${args.max_cost_usd:.2f}")
                                return summary(work)
                        row = _run_one(
                            work, port, args.provider, args.model,
                            name, cond, variant, run_idx, args.timeout,
                            anthropic_key=api_key if args.provider == "anthropic" else None,
                        )
                        ran += 1
                        if row.get("is_error"):
                            consec_err += 1
                            if consec_err >= 3:
                                print("STOP: 3 consecutive API errors (check credit/quota)")
                                return summary(work)
                        else:
                            consec_err = 0
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
    return summary(work)


if __name__ == "__main__":
    raise SystemExit(main())
