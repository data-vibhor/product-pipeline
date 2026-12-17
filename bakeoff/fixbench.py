"""Bug-fix bake-off.

A model gets a user's bug report for an app with one seeded bug and must fix it. The app's
own original test suite is the judge, so the model cannot pass by editing tests. Outcomes:
FIXED (all tests pass), PARTIAL (fewer failures, none new), BROKE (a test that passed
before the fix now fails), NOT FIXED, NO CHANGE (no app file touched), NO ORACLE (the
test suite does not catch this bug, so it is skipped), BAD PATCH, STOPPED (budget).
"""

import json
import re
import shutil
import statistics
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bakeoff.bugs import SYMPTOMS
from bakeoff.harness import (
    COPY_IGNORE,
    PYTEST_TIMEOUT,
    ModelRunner,
    Mutation,
    Runner,
    opencode_model_runner,
    pytest_runner,
)
from bakeoff.mutations import MUTATIONS
from pipeline import usage
from pipeline.build import house_rules
from pipeline.builders import classify_failure
from pipeline.change import change_message, diff_trees

OUTCOMES = ("FIXED", "PARTIAL", "BROKE", "NOT FIXED", "NO CHANGE")
SYMBOLS = {
    "FIXED": "fixed", "PARTIAL": "partial", "BROKE": "broke", "NOT FIXED": "no",
    "NO CHANGE": "none", "ERROR": "error", "LIMIT": "limit", "STOPPED": "stopped", "NO ORACLE": "-", "BAD PATCH": "-",
}
FAILED_RE = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.MULTILINE)


def bug_id(mutation: Mutation) -> str:
    return mutation[0].split()[0]


def bug_request(bug: str) -> str:
    return (
        f"Bug report from a user: {SYMPTOMS[bug]}\n"
        "Find the cause in the app code and fix it. Add a regression test for it."
    )


def pytest_cmd(python: str) -> list[str]:
    return [python, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider"]


def mutate(app_dir: Path, mutation: Mutation, dest: Path) -> bool:
    """Copy the app and plant the bug. False if the bug text is not found exactly once."""
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(app_dir, dest, ignore=COPY_IGNORE)
    _, file, old, new = mutation
    path = dest / file
    text = path.read_text() if path.exists() else ""
    if text.count(old) != 1:
        shutil.rmtree(dest, ignore_errors=True)
        return False
    path.write_text(text.replace(old, new))
    return True


def failing_tests(app_code: Path, tests_dir: Path, python: str, work: Path, runner: Runner) -> set[str]:
    """Run the original tests against this app code and return the ids of failing tests."""
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(app_code, work, ignore=shutil.ignore_patterns(
        "__pycache__", "*.pyc", ".git", "*.db", "*.db-*", ".pytest_cache", "tests",
    ))
    shutil.copytree(tests_dir, work / "tests", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    code, output = runner(pytest_cmd(python), work, PYTEST_TIMEOUT)
    found = set(FAILED_RE.findall(output))
    shutil.rmtree(work, ignore_errors=True)
    if code != 0 and not found:
        return {"<test run failed>"}
    return found


def count_changed_lines(patch: str) -> int:
    return sum(
        1 for line in patch.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    )


def classify(before: set[str], after: set[str], app_changed: bool) -> str:
    if not app_changed:
        return "NO CHANGE"
    if not after:
        return "FIXED"
    if after - before:
        return "BROKE"
    if after < before:
        return "PARTIAL"
    return "NOT FIXED"


def find_oracles(
    app_dir: Path, python: str, work: Path, runner: Runner = pytest_runner, workers: int = 4,
) -> dict[str, set[str]]:
    """For each seeded bug, the set of original tests that catch it (empty set means no oracle)."""
    tests = app_dir / "tests"

    def one(item: tuple[int, Mutation]) -> tuple[str, set[str]]:
        number, mutation = item
        dest = work / f"m{number:02d}"
        if not mutate(app_dir, mutation, dest):
            return bug_id(mutation), set()
        found = failing_tests(dest, tests, python, work / f"v{number:02d}", runner)
        shutil.rmtree(dest, ignore_errors=True)
        return bug_id(mutation), found

    with ThreadPoolExecutor(workers) as pool:
        return dict(pool.map(one, enumerate(MUTATIONS, start=1)))


def run_bug(
    model: str,
    mutation: Mutation,
    before: set[str],
    app_dir: Path,
    python: str,
    root: Path,
    model_runner: ModelRunner = opencode_model_runner,
    runner: Runner = pytest_runner,
    repeat: int = 1,
) -> dict:
    bug = bug_id(mutation)
    folder = root / model.replace("/", "_") / f"{bug}-r{repeat}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    result: dict = {"model": model, "bug": bug, "repeat": repeat}
    start = folder / "start"
    work = folder / "work"
    if not mutate(app_dir, mutation, start):
        result["outcome"] = "BAD PATCH"
        (folder / "result.json").write_text(json.dumps(result, indent=2))
        return result
    if not before:
        shutil.rmtree(start, ignore_errors=True)
        result["outcome"] = "NO ORACLE"
        (folder / "result.json").write_text(json.dumps(result, indent=2))
        return result
    usage.check_budget()
    shutil.copytree(start, work)
    began = time.monotonic()
    with usage.stage(bug):
        code, log = model_runner(model, change_message(bug_request(bug), house_rules()), work)
    seconds = time.monotonic() - began
    (folder / "model.log").write_text(log)
    patch, changed, _ = diff_trees(start, work)
    app_files = [c for c in changed if not c.startswith("tests/")]
    if code != 0 and not app_files:
        reason = classify_failure(code, log)
        result.update({"outcome": "LIMIT" if reason in ("limit", "unavailable") else "ERROR", "exit": code, "seconds": round(seconds, 1), "log_tail": log[-300:]})
        (folder / "result.json").write_text(json.dumps(result, indent=2))
        shutil.rmtree(start, ignore_errors=True)
        return result
    after = failing_tests(work, app_dir / "tests", python, folder / "verify", runner)
    app_patch, _, _ = diff_trees(_without_tests(start, folder / "a"), _without_tests(work, folder / "b"))
    result.update({
        "outcome": classify(before, after, bool(app_files)),
        "failing_before": len(before),
        "failing_after": len(after),
        "new_failures": len(after - before),
        "app_files_changed": len(app_files),
        "app_lines_changed": count_changed_lines(app_patch),
        "test_added": any(c.startswith("tests/") for c in changed),
        "seconds": round(seconds, 1),
        "exit": code,
    })
    (folder / "change.patch").write_text(patch)
    shutil.rmtree(start, ignore_errors=True)
    shutil.rmtree(folder / "a", ignore_errors=True)
    shutil.rmtree(folder / "b", ignore_errors=True)
    (folder / "result.json").write_text(json.dumps(result, indent=2))
    return result


def _without_tests(source: Path, dest: Path) -> Path:
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(source, dest, ignore=shutil.ignore_patterns(
        "tests", "__pycache__", "*.pyc", ".pytest_cache", "CHANGE_NOTES.md",
    ))
    return dest


def run_bench(
    model: str,
    app_dir: Path,
    python: str,
    root: Path,
    bugs: list[str] | None = None,
    repeats: int = 1,
    limits: usage.Limits | None = None,
    model_runner: ModelRunner = opencode_model_runner,
    runner: Runner = pytest_runner,
    progress: Callable[[str], None] = lambda text: None,
) -> list[dict]:
    root = root.resolve()
    app_dir = app_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    oracle_file = root / "oracles.json"
    if oracle_file.exists():
        oracles = {k: set(v) for k, v in json.loads(oracle_file.read_text()).items()}
    else:
        oracles = find_oracles(app_dir, python, root / "_oracle", runner)
        oracle_file.write_text(json.dumps({k: sorted(v) for k, v in oracles.items()}, indent=2))
        shutil.rmtree(root / "_oracle", ignore_errors=True)
    chosen = [m for m in MUTATIONS if bugs is None or bug_id(m) in bugs]
    recorder = usage.Recorder(root / model.replace("/", "_") / "usage.jsonl", limits)
    results: list[dict] = []
    with usage.activate(recorder):
        for mutation in chosen:
            for repeat in range(1, repeats + 1):
                bug = bug_id(mutation)
                try:
                    res = run_bug(
                        model, mutation, oracles.get(bug, set()), app_dir, python, root,
                        model_runner, runner, repeat,
                    )
                except usage.BudgetExceeded as err:
                    results.append({"model": model, "bug": bug, "repeat": repeat, "outcome": "STOPPED", "reason": str(err)})
                    progress(f"{bug}: stopped, {err}")
                    return results
                results.append(res)
                progress(f"{bug} r{repeat}: {res['outcome']}")
                if res["outcome"] == "LIMIT":
                    progress("The model is blocked (limit or unavailable). Stopping this model to save calls.")
                    return results
    return results


def load_results(root: Path) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(root.glob("*/*/result.json"))]


def model_table(results: list[dict]) -> str:
    models = sorted({r["model"] for r in results})
    lines = [
        "| Model | Runs | Fixed | Partial | Broke other tests | Not fixed | No change | Fix rate | Regression rate | Test added | Median seconds | Avg app lines changed | Tool errors |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for model in models:
        rows = [r for r in results if r["model"] == model and r["outcome"] in OUTCOMES]
        errors = sum(1 for r in results if r["model"] == model and r["outcome"] in ("ERROR", "LIMIT"))
        if not rows and not errors:
            continue
        if not rows:
            lines.append(f"| {model} | 0 | - | - | - | - | - | - | - | - | - | - | {errors} |")
            continue
        n = len(rows)
        count = {o: sum(1 for r in rows if r["outcome"] == o) for o in OUTCOMES}
        lines.append(
            f"| {model} | {n} | {count['FIXED']} | {count['PARTIAL']} | {count['BROKE']} | "
            f"{count['NOT FIXED']} | {count['NO CHANGE']} | {count['FIXED'] / n:.0%} | "
            f"{count['BROKE'] / n:.0%} | {sum(1 for r in rows if r['test_added']) / n:.0%} | "
            f"{statistics.median(r['seconds'] for r in rows):.0f} | "
            f"{statistics.mean(r['app_lines_changed'] for r in rows):.1f} | {errors} |"
        )
    return "\n".join(lines) + "\n"


def bug_matrix(results: list[dict]) -> str:
    models = sorted({r["model"] for r in results})
    bugs = sorted({r["bug"] for r in results})
    lines = ["| Bug | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]
    for bug in bugs:
        cells = []
        for model in models:
            runs = [r["outcome"] for r in results if r["model"] == model and r["bug"] == bug]
            cells.append(" / ".join(SYMBOLS.get(o, o) for o in runs) or "-")
        lines.append(f"| {bug} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def render_report(root: Path) -> str:
    results = load_results(root)
    skipped = sorted({r["bug"] for r in results if r["outcome"] == "NO ORACLE"})
    parts = ["# Bug-fix bake-off", "", model_table(results), "## By bug", "", bug_matrix(results)]
    if skipped:
        parts += ["", "Skipped because the original tests do not catch them: " + ", ".join(skipped)]
    for model_dir in sorted(p for p in root.iterdir() if p.is_dir() and (p / "usage.jsonl").exists()):
        parts += ["", f"## Usage: {model_dir.name}", "", usage.render_table(usage.load_calls(model_dir)).rstrip()]
    return "\n".join(parts) + "\n"
