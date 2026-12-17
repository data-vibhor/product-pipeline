import json
from pathlib import Path

from bakeoff import fixbench
from bakeoff.bugs import SYMPTOMS
from bakeoff.fixbench import bug_id, classify, failing_tests, mutate, run_bench, run_bug
from bakeoff.mutations import MUTATIONS
from pipeline import usage

MUT = ("M01 fake bug", "app/x.py", "VALUE = 1", "VALUE = 2")


def make_app(root: Path) -> Path:
    app = root / "app0"
    (app / "app").mkdir(parents=True)
    (app / "app" / "x.py").write_text("VALUE = 1\nOTHER = 1\n")
    (app / "tests").mkdir()
    (app / "tests" / "test_x.py").write_text("def test_x():\n    pass\n")
    return app


def fake_runner(cmd, cwd, timeout):
    """Fails test_value when VALUE is 2 and test_other when OTHER is 2."""
    text = (cwd / "app" / "x.py").read_text()
    failed = []
    if "VALUE = 2" in text:
        failed.append("FAILED tests/test_x.py::test_value - assert")
    if "OTHER = 2" in text:
        failed.append("FAILED tests/test_x.py::test_other - assert")
    return (1, "\n".join(failed)) if failed else (0, "ok")


def editor(old, new):
    def model(name, message, cwd):
        path = cwd / "app" / "x.py"
        path.write_text(path.read_text().replace(old, new))
        return 0, "log"
    return model


def do_nothing(name, message, cwd):
    return 0, "log"


def test_every_seeded_bug_has_a_bug_report():
    assert {bug_id(m) for m in MUTATIONS} == set(SYMPTOMS)


def test_classify():
    before = {"a", "b"}
    assert classify(before, set(), True) == "FIXED"
    assert classify(before, {"a"}, True) == "PARTIAL"
    assert classify(before, {"a", "b"}, True) == "NOT FIXED"
    assert classify(before, {"c"}, True) == "BROKE"
    assert classify(before, {"a", "c"}, True) == "BROKE"
    assert classify(before, set(), False) == "NO CHANGE"


def test_mutate_plants_the_bug_or_reports_a_bad_patch(tmp_path):
    app = make_app(tmp_path)
    assert mutate(app, MUT, tmp_path / "m")
    assert "VALUE = 2" in (tmp_path / "m" / "app" / "x.py").read_text()
    assert "VALUE = 1" in (app / "app" / "x.py").read_text()
    assert not mutate(app, ("M02 x", "app/x.py", "NOT THERE", "y"), tmp_path / "n")


def test_failing_tests_are_parsed_and_use_the_original_tests(tmp_path):
    app = make_app(tmp_path)
    mutate(app, MUT, tmp_path / "m")
    (tmp_path / "m" / "tests" / "test_x.py").write_text("def test_x():\n    assert False\n")
    found = failing_tests(tmp_path / "m", app / "tests", "python", tmp_path / "v", fake_runner)
    assert found == {"tests/test_x.py::test_value"}


def test_a_crashed_test_run_counts_as_failing(tmp_path):
    app = make_app(tmp_path)
    found = failing_tests(app, app / "tests", "python", tmp_path / "v", lambda c, d, t: (2, "Traceback"))
    assert found == {"<test run failed>"}


def run(tmp_path, model, before=None):
    app = make_app(tmp_path)
    before = {"tests/test_x.py::test_value"} if before is None else before
    return run_bug("m/x", MUT, before, app, "python", tmp_path / "out", model, fake_runner)


def test_a_correct_fix_is_fixed(tmp_path):
    res = run(tmp_path, editor("VALUE = 2", "VALUE = 1"))
    assert res["outcome"] == "FIXED"
    assert res["app_files_changed"] == 1 and res["app_lines_changed"] == 2
    assert res["test_added"] is False


def test_adding_a_test_is_recorded(tmp_path):
    def model(name, message, cwd):
        editor("VALUE = 2", "VALUE = 1")(name, message, cwd)
        (cwd / "tests" / "test_new.py").write_text("def test_new():\n    pass\n")
        return 0, "log"

    res = run(tmp_path, model)
    assert res["outcome"] == "FIXED" and res["test_added"] is True


def test_editing_only_tests_is_no_change_and_cannot_pass(tmp_path):
    def model(name, message, cwd):
        (cwd / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n")
        return 0, "log"

    assert run(tmp_path, model)["outcome"] == "NO CHANGE"


def test_a_tool_failure_is_an_error_not_a_failed_fix(tmp_path):
    res = run(tmp_path, lambda name, message, cwd: (1, "Error: cannot start"))
    assert res["outcome"] == "ERROR" and "cannot start" in res["log_tail"]


def test_relative_paths_are_made_absolute(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "oracles.json").write_text(json.dumps({"M01": ["t"]}))
    seen = {}

    def model(name, message, cwd):
        seen["cwd"] = cwd
        return 0, "log"

    saved = fixbench.MUTATIONS
    fixbench.MUTATIONS = [MUT]
    try:
        run_bench("m/x", Path("app0"), "python", Path("out"), None, 1, None, model, fake_runner)
    finally:
        fixbench.MUTATIONS = saved
    assert seen["cwd"].is_absolute() and app.exists()


def test_no_edit_is_no_change(tmp_path):
    assert run(tmp_path, do_nothing)["outcome"] == "NO CHANGE"


def test_an_irrelevant_edit_is_not_fixed(tmp_path):
    assert run(tmp_path, editor("OTHER = 1", "OTHER = 1  # note"))["outcome"] == "NOT FIXED"


def test_breaking_something_else_is_broke(tmp_path):
    def model(name, message, cwd):
        editor("VALUE = 2", "VALUE = 1")(name, message, cwd)
        editor("OTHER = 1", "OTHER = 2")(name, message, cwd)
        return 0, "log"

    res = run(tmp_path, model)
    assert res["outcome"] == "BROKE" and res["new_failures"] == 1


def test_a_bug_the_tests_do_not_catch_is_skipped(tmp_path):
    assert run(tmp_path, editor("VALUE = 2", "VALUE = 1"), before=set())["outcome"] == "NO ORACLE"


def test_skipped_bugs_are_written_down_for_the_report(tmp_path):
    run(tmp_path, do_nothing, before=set())
    saved = json.loads(next((tmp_path / "out").rglob("result.json")).read_text())
    assert saved["outcome"] == "NO ORACLE"


def test_the_model_sees_the_bug_report_and_not_the_test_answers(tmp_path):
    seen = {}

    def model(name, message, cwd):
        seen["message"] = message
        seen["files"] = sorted(p.name for p in (cwd / "tests").iterdir())
        return 0, "log"

    run(tmp_path, model)
    assert SYMPTOMS["M01"] in seen["message"]
    assert "VALUE = 2" not in seen["message"]


def test_bench_stops_when_the_budget_runs_out(tmp_path):
    app = make_app(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "oracles.json").write_text(json.dumps({"M01": ["tests/test_x.py::test_value"], "M02": ["tests/test_x.py::test_other"]}))

    def model(name, message, cwd):
        with usage.tracked("opencode", name):
            editor("VALUE = 2", "VALUE = 1")(name, message, cwd)
        return 0, "log"

    saved = fixbench.MUTATIONS
    fixbench.MUTATIONS = [MUT, ("M02 fake", "app/x.py", "OTHER = 1", "OTHER = 3")]
    try:
        results = run_bench("m/x", app, "python", out, None, 1, usage.Limits(max_calls=1), model, fake_runner)
    finally:
        fixbench.MUTATIONS = saved
    assert [r["outcome"] for r in results] == ["FIXED", "STOPPED"]


def test_report_tables_count_outcomes(tmp_path):
    for i, (model, outcome) in enumerate([("a/x", "FIXED"), ("a/x", "BROKE"), ("b/y", "NOT FIXED"), ("b/y", "NO ORACLE")]):
        folder = tmp_path / model.replace("/", "_") / f"M0{i}-r1"
        folder.mkdir(parents=True)
        row = {"model": model, "bug": f"M0{i}", "repeat": 1, "outcome": outcome}
        if outcome != "NO ORACLE":
            row |= {"test_added": True, "seconds": 10.0, "app_lines_changed": 4}
        (folder / "result.json").write_text(json.dumps(row))
    report = fixbench.render_report(tmp_path)
    assert "| a/x | 2 | 1 | 0 | 1 | 0 | 0 | 50% | 50% |" in report
    assert "| b/y | 1 | 0 | 0 | 0 | 1 | 0 | 0% | 0% |" in report
    assert "Skipped because the original tests do not catch them: M03" in report


def test_a_blocked_model_is_marked_limit_and_the_bench_stops(tmp_path):
    app = make_app(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "oracles.json").write_text(json.dumps({"M01": ["t"], "M02": ["t"]}))
    calls = []

    def model(name, message, cwd):
        calls.append(name)
        return 1, "Error: Free usage limit reached."

    saved = fixbench.MUTATIONS
    fixbench.MUTATIONS = [MUT, ("M02 fake", "app/x.py", "OTHER = 1", "OTHER = 3")]
    try:
        results = run_bench("m/x", app, "python", out, None, 1, None, model, fake_runner)
    finally:
        fixbench.MUTATIONS = saved
    assert [r["outcome"] for r in results] == ["LIMIT"]
    assert len(calls) == 1
