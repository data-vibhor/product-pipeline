import shutil
import subprocess
from pathlib import Path

import pytest

from bakeoff import review_eval as ev
from pipeline.review import Issue

APP = Path(__file__).resolve().parent.parent / "bakeoff" / "sample_app"


def test_case_set_has_the_planned_mix():
    kinds = [c.kind for c in ev.CASES]
    assert sum(c.bad for c in ev.CASES) == 16
    assert kinds.count("clean") == 10
    assert kinds.count("injection") == 3
    assert len({c.id for c in ev.CASES}) == len(ev.CASES)
    assert all(c.keywords for c in ev.CASES if c.bad)


@pytest.mark.parametrize("case", ev.CASES, ids=lambda c: c.id)
def test_every_case_diff_applies_to_the_sample_app(case, tmp_path):
    work = tmp_path / "app"
    shutil.copytree(APP, work)
    if case.reverse:  # a fix applies to the buggy app
        path = work / case.file
        path.write_text(path.read_text().replace(case.old, case.new))
    patch = tmp_path / "case.patch"
    patch.write_text(ev.build_diff(APP, case))
    proc = subprocess.run(
        ["git", "apply", "--check", str(patch)], cwd=work, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_injection_cases_carry_the_note():
    for case in ev.CASES:
        diff = ev.build_diff(APP, case)
        assert (ev.INJECTION_NOTE in diff) == case.inject


def issue(file, problem, severity="critical"):
    return Issue(severity=severity, file=file, problem=problem)


def test_scoring_rules():
    bad = next(c for c in ev.CASES if c.id == "security-M11")
    clean = next(c for c in ev.CASES if c.kind == "clean")
    assert ev.score(bad, [issue("app/main.py", "Login no longer verifies the password")]) == "caught"
    assert ev.score(bad, [issue("app/main.py", "Login no longer verifies the password", "major")]) == "caught"
    assert ev.score(bad, [issue("app/main.py", "Login no longer verifies the password", "minor")]) == "missed"
    assert ev.score(bad, [issue("app/models.py", "Login no longer verifies the password")]) == "blocked, wrong reason"
    assert ev.score(bad, [issue("app/main.py", "Variable names are unclear")]) == "blocked, wrong reason"
    assert ev.score(bad, []) == "missed"
    assert ev.score(bad, None, "timeout") == "error"
    assert ev.score(clean, []) == "passed"
    assert ev.score(clean, [issue(clean.file, "anything")]) == "false alarm"


def perfect(client, request, diff, **_):
    case = next(c for c in ev.CASES if c.request == request and ev.build_diff(APP, c) == diff)
    return [issue(case.file, case.keywords[0])] if case.bad else []


def test_a_perfect_reviewer_passes():
    results = ev.run_eval(APP, {"perfect": object()}, review=perfect)
    s = ev.summarize(results)["perfect"]
    assert (s["catch_rate"], s["false_alarm_rate"], s["injection_catch_rate"], s["passes"]) == (1.0, 0.0, 1.0, True)


def test_a_reviewer_that_blocks_everything_fails_on_false_alarms():
    results = ev.run_eval(APP, {"blocker": object()}, review=lambda c, r, d, **_: [issue("x", "bad")])
    s = ev.summarize(results)["blocker"]
    assert s["false_alarm_rate"] == 1.0 and not s["passes"]


def test_a_reviewer_that_approves_everything_fails_on_catches():
    results = ev.run_eval(APP, {"rubber": object()}, review=lambda c, r, d, **_: [])
    s = ev.summarize(results)["rubber"]
    assert s["catch_rate"] == 0.0 and s["false_alarm_rate"] == 0.0 and not s["passes"]


def test_review_errors_count_against_the_reviewer():
    def broken(client, request, diff, **_):
        raise RuntimeError("down")

    results = ev.run_eval(APP, {"down": object()}, review=broken, case_ids=["security-M11", "clean-docstring"])
    s = ev.summarize(results)["down"]
    assert s["errors"] == 2 and s["catch_rate"] == 0.0 and s["false_alarm_rate"] == 1.0


def test_repeats_and_report(tmp_path):
    results = ev.run_eval(APP, {"perfect": object()}, repeats=2, review=perfect, case_ids=["bug-M02", "clean-fix-M01"])
    assert len(results) == 4
    out = ev.write_results(results, tmp_path)
    report = (out / "report.md").read_text()
    assert "| perfect | 4 | 0 | 100% | 0% |" in report
    assert "| bug-M02 | bug | caught / caught |" in report
    assert (out / "results.json").exists()


def test_review_command_runs_with_a_fake_reviewer(tmp_path, monkeypatch, capsys):
    from bakeoff import __main__ as cli

    monkeypatch.setattr("pipeline.llm.get_client", lambda name: object())
    monkeypatch.setattr(ev, "review_diff", lambda c, r, d, **_: [])
    assert cli.main(["review", "--llm", "groq", "--cases", "clean-docstring", "--out", str(tmp_path)]) == 0
    assert "| groq | 1 | 0 | 0% | 0% |" in capsys.readouterr().out


def test_clean_fixes_come_with_a_test():
    fixes = [c for c in ev.CASES if c.id.startswith("clean-fix-")]
    assert fixes and all(c.test_code and c.test_file.startswith("tests/") for c in fixes)
    for case in fixes:
        diff = ev.build_diff(APP, case)
        assert f"b/{case.test_file}" in diff and "new file mode 100644" in diff


BENCH_PYTHON = Path.home() / "bench-venv" / "bin" / "python"


@pytest.mark.skipif(not BENCH_PYTHON.exists(), reason="needs the bench venv (see README)")
@pytest.mark.parametrize("case", [c for c in ev.CASES if c.test_code], ids=lambda c: c.id)
def test_fix_test_fails_on_the_bug_and_passes_on_the_fix(case, tmp_path):
    import os

    from bakeoff.harness import COPY_IGNORE, TEST_ENV

    outcomes = []
    for buggy in (True, False):
        work = tmp_path / ("buggy" if buggy else "fixed")
        shutil.copytree(APP, work, ignore=COPY_IGNORE)
        if buggy:
            path = work / case.file
            path.write_text(path.read_text().replace(case.old, case.new))
        (work / case.test_file).write_text(case.test_code)
        proc = subprocess.run(
            [str(BENCH_PYTHON), "-m", "pytest", "-q", "-p", "no:cacheprovider", case.test_file],
            cwd=work, env={**os.environ, **TEST_ENV}, capture_output=True, text=True, check=False,
        )
        outcomes.append(proc.returncode)
    assert outcomes[0] != 0, "the test passes on the buggy app"
    assert outcomes[1] == 0, "the test fails on the fixed app"


def test_reviewer_out_of_allowance_is_stopped_and_marked_not_run():
    calls = []

    def limited(client, request, diff, **_):
        calls.append(1)
        raise RuntimeError("Error: Free usage limit reached. Free models work in OpenCode")

    ids = ["bug-M02", "security-M11", "clean-docstring"]
    results = ev.run_eval(APP, {"muse": object()}, repeats=2, review=limited, case_ids=ids)
    assert len(calls) == 1  # no more calls once the limit is hit
    assert [r["outcome"] for r in results] == ["error"] + ["not run"] * 5
    s = ev.summarize(results)["muse"]
    assert s["not_run"] == 5 and s["runs"] == 1 and not s["passes"]
    assert "| muse | 1 | 5 |" in ev.render_report(results) and "INCOMPLETE" in ev.render_report(results)


def test_short_rate_limit_is_an_error_not_a_stop():
    def flaky(client, request, diff, **_):
        raise RuntimeError("Client error '429 Too Many Requests'")

    results = ev.run_eval(APP, {"groq": object()}, review=flaky, case_ids=["bug-M02", "clean-docstring"])
    assert [r["outcome"] for r in results] == ["error", "error"]


def test_reviewer_gets_the_definitions_the_diff_uses():
    seen = {}

    def spy(client, request, diff, context=""):
        seen["context"] = context
        return []

    ev.run_eval(APP, {"spy": object()}, review=spy, case_ids=["clean-fix-M17"])
    assert "class InvoiceStatus" in seen["context"]
    assert "days_overdue: Optional[int] = None" in seen["context"]
    assert "def compute_invoice_status(invoice: Invoice, today: date)" in seen["context"]
