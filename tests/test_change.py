import json
import subprocess
from pathlib import Path

import pytest

from pipeline import change
from pipeline.change import Gate, diff_trees, run_change

GOOD_GATES = [Gate("lint", True), Gate("tests", True)]


class FakeLLM:
    def __init__(self, text='{"issues": []}'):
        self.text = text

    def chat(self, system, user):
        return self.text


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "app"
    (repo / "app").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text("secret")
    (repo / ".venv").mkdir()
    (repo / ".venv" / "x.py").write_text("junk")
    (repo / "app" / "__pycache__").mkdir()
    (repo / "app" / "__pycache__" / "a.pyc").write_bytes(b"\x00")
    (repo / "app" / "main.py").write_text("x = 1\n")
    (repo / "requirements-dev.txt").write_text("pytest==8.0.0\n")
    return repo


def editing_builder(edits):
    def builder(message, cwd):
        for name, body in edits.items():
            path = cwd / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        return 0, "ok"
    return builder


def run(tmp_path, repo, builder, gates=None, **kw):
    seen = gates if gates is not None else [GOOD_GATES]
    calls = iter(seen)

    def fake_gates(workspace, venv, runner=None, before=None):
        return next(calls, seen[-1])

    original = change.run_gates
    change.run_gates = fake_gates
    try:
        return run_change(
            repo, "fix the thing", builder=builder, runs_dir=tmp_path / "runs",
            workspace_root=tmp_path / "ws", **kw,
        )
    finally:
        change.run_gates = original


def test_copy_skips_git_venv_and_pycache(tmp_path):
    repo = make_repo(tmp_path)
    change.copy_repo(repo, tmp_path / "copy")
    assert (tmp_path / "copy" / "app" / "main.py").exists()
    assert not (tmp_path / "copy" / ".git").exists()
    assert not (tmp_path / "copy" / ".venv").exists()
    assert not (tmp_path / "copy" / "app" / "__pycache__").exists()


def git_apply_check(patch: str, target: Path, tmp_path: Path) -> None:
    patch_file = tmp_path / "p.patch"
    patch_file.write_text(patch)
    subprocess.run(["git", "apply", "--check", str(patch_file)], cwd=target, check=True)


def test_diff_applies_with_git_for_edit_add_and_delete(tmp_path):
    before, after = tmp_path / "b", tmp_path / "a"
    for root in (before, after):
        root.mkdir()
    (before / "keep.txt").write_text("one\ntwo\n")
    (before / "gone.txt").write_text("bye\n")
    (before / "nonl.txt").write_text("no newline")
    (after / "keep.txt").write_text("one\nTWO\n")
    (after / "new.txt").write_text("hello\n")
    (after / "nonl.txt").write_text("no newline here")
    (after / "CHANGE_NOTES.md").write_text("notes")
    patch, changed, binary = diff_trees(before, after)
    assert sorted(changed) == ["gone.txt", "keep.txt", "new.txt", "nonl.txt"]
    assert binary == []
    git_apply_check(patch, before, tmp_path)


def test_binary_changes_are_listed_not_patched(tmp_path):
    before, after = tmp_path / "b", tmp_path / "a"
    before.mkdir()
    after.mkdir()
    (after / "logo.png").write_bytes(b"\xff\xfe\x00\x80")
    patch, changed, binary = diff_trees(before, after)
    assert binary == ["logo.png"] and patch == ""


def test_happy_path_leaves_the_repo_untouched(tmp_path):
    repo = make_repo(tmp_path)
    builder = editing_builder({"app/main.py": "x = 2\n", "CHANGE_NOTES.md": "changed x"})
    result = run(tmp_path, repo, builder, llm=FakeLLM())
    assert result.ready and result.changed == ["app/main.py"]
    assert (repo / "app" / "main.py").read_text() == "x = 1\n"
    assert not (repo / "CHANGE_NOTES.md").exists()
    git_apply_check(result.patch_path.read_text(), repo, tmp_path)
    report = result.report_path.read_text()
    assert "READY to apply" in report and "changed x" in report
    saved = json.loads((result.report_path.parent / "result.json").read_text())
    assert saved["ready"] is True


def test_no_change_is_not_ready(tmp_path):
    result = run(tmp_path, make_repo(tmp_path), editing_builder({}), llm=FakeLLM())
    assert not result.ready
    assert any(g.name == "something changed" and not g.ok for g in result.gates)


def test_protected_file_edit_blocks_unless_allowed(tmp_path):
    repo = make_repo(tmp_path)
    builder = editing_builder({".github/workflows/ci.yml": "x", "app/main.py": "x = 3\n"})
    assert not run(tmp_path, repo, builder).ready
    assert not run(tmp_path, repo, builder, allow=("app/main.py",)).ready  # naming another file is not enough
    assert run(tmp_path, repo, builder, allow=(".github/workflows/ci.yml",)).ready


def test_failing_gate_gets_a_fix_round(tmp_path):
    repo = make_repo(tmp_path)
    messages = []

    def builder(message, cwd):
        messages.append(message)
        (cwd / "app" / "main.py").write_text("x = 5\n")
        return 0, "ok"

    result = run(tmp_path, repo, builder, gates=[[Gate("tests", False, "boom")], GOOD_GATES])
    assert result.ready and len(messages) == 2 and "boom" in messages[1]


def test_persistent_failure_is_not_ready(tmp_path):
    builder = editing_builder({"app/main.py": "x = 9\n"})
    result = run(tmp_path, make_repo(tmp_path), builder, gates=[[Gate("tests", False, "boom")]])
    assert not result.ready
    assert "NOT READY" in result.report_path.read_text()


def test_critical_review_issue_blocks(tmp_path):
    bad = '{"issues": [{"severity": "critical", "file": "app/main.py", "problem": "leaks data"}]}'
    builder = editing_builder({"app/main.py": "x = 2\n"})
    result = run(tmp_path, make_repo(tmp_path), builder, llm=FakeLLM(bad))
    assert not result.ready and result.review_verdict == "block"


def finish_review_with_error(tmp_path, monkeypatch, error, gates=None):
    def broken_review(*args, **kwargs):
        raise error

    monkeypatch.setattr(change, "review_diff", broken_review)
    builder = editing_builder({"app/main.py": "x = 2\n"})
    result = run(tmp_path, make_repo(tmp_path), builder, gates=gates, llm=FakeLLM())
    folder = result.report_path.parent
    assert result.patch_path.exists()
    assert result.report_path.exists()
    assert (folder / "result.json").exists()
    assert result.review_verdict == "skipped"
    assert str(error) in result.review_error
    report = result.report_path.read_text()
    assert "Verdict: skipped" in report
    assert f"Review skipped: {error}" in report
    saved = json.loads((folder / "result.json").read_text())
    assert saved["review_verdict"] == "skipped"
    assert str(error) in saved["review_error"]
    return result


def test_review_runtime_error_is_not_fatal(tmp_path, monkeypatch):
    result = finish_review_with_error(tmp_path, monkeypatch, RuntimeError("boom"))
    assert not result.ready and result.review_blocked
    assert "The review failed" in result.report_path.read_text()


def test_review_invalid_output_is_not_fatal(tmp_path, monkeypatch):
    result = finish_review_with_error(tmp_path, monkeypatch, ValueError("boom"))
    assert not result.ready


def test_major_review_issue_blocks(tmp_path):
    major = '{"issues": [{"severity": "major", "file": "app/main.py", "problem": "off by one"}]}'
    builder = editing_builder({"app/main.py": "x = 2\n"})
    result = run(tmp_path, make_repo(tmp_path), builder, llm=FakeLLM(major))
    assert result.review_verdict == "fix" and not result.ready
    assert "major issue" in result.report_path.read_text()


def test_minor_review_issue_does_not_block(tmp_path):
    minor = '{"issues": [{"severity": "minor", "file": "app/main.py", "problem": "naming"}]}'
    builder = editing_builder({"app/main.py": "x = 2\n"})
    result = run(tmp_path, make_repo(tmp_path), builder, llm=FakeLLM(minor))
    assert result.review_verdict == "pass" and result.ready


def test_no_review_requested_can_still_be_ready(tmp_path):
    builder = editing_builder({"app/main.py": "x = 2\n"})
    result = run(tmp_path, make_repo(tmp_path), builder)
    assert result.review_verdict == "skipped" and result.ready


def test_review_error_is_cut_to_300_characters(tmp_path, monkeypatch):
    def broken_review(*args, **kwargs):
        raise RuntimeError("x" * 400)

    monkeypatch.setattr(change, "review_diff", broken_review)
    builder = editing_builder({"app/main.py": "x = 2\n"})
    result = run(tmp_path, make_repo(tmp_path), builder, llm=FakeLLM())
    assert result.review_verdict == "skipped"
    assert result.review_error == "x" * 300
    assert "Review skipped: " + "x" * 300 in result.report_path.read_text()


def test_normal_review_has_no_review_error(tmp_path):
    builder = editing_builder({"app/main.py": "x = 2\n"})
    result = run(tmp_path, make_repo(tmp_path), builder, llm=FakeLLM())
    assert result.review_verdict == "pass"
    assert result.review_error == ""
    report = result.report_path.read_text()
    assert "Verdict: pass" in report
    assert "Review skipped:" not in report
    saved = json.loads((result.report_path.parent / "result.json").read_text())
    assert saved["review_error"] == ""


def test_no_review_keeps_skipped_with_no_error(tmp_path):
    builder = editing_builder({"app/main.py": "x = 2\n"})
    result = run(tmp_path, make_repo(tmp_path), builder)
    assert result.review_verdict == "skipped"
    assert result.review_error == ""
    saved = json.loads((result.report_path.parent / "result.json").read_text())
    assert saved["review_error"] == ""


def test_failed_gates_and_skipped_review_is_not_ready(tmp_path, monkeypatch):
    result = finish_review_with_error(
        tmp_path, monkeypatch, RuntimeError("boom"), gates=[[Gate("tests", False, "gate broke")]],
    )
    assert not result.ready
    assert "NOT READY" in result.report_path.read_text()


def test_bad_inputs_are_refused(tmp_path):
    repo = make_repo(tmp_path)
    with pytest.raises(ValueError):
        run_change(tmp_path / "missing", "x", runs_dir=tmp_path / "r", workspace_root=tmp_path / "ws")
    with pytest.raises(ValueError):
        run_change(repo, "   ", runs_dir=tmp_path / "r", workspace_root=tmp_path / "ws")
    with pytest.raises(ValueError):
        run_change(repo, "x" * 10001, runs_dir=tmp_path / "r", workspace_root=tmp_path / "ws")


def test_workspace_inside_a_git_repo_is_refused(tmp_path):
    repo = make_repo(tmp_path)
    inside = tmp_path / "gitroot"
    inside.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=inside, check=True)
    with pytest.raises(RuntimeError):
        run_change(repo, "x", runs_dir=tmp_path / "r", workspace_root=inside / "ws")


def test_ruff_pin_reads_ci_file(tmp_path):
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("pip install ruff==0.17.2\n")
    assert change.ruff_pin(tmp_path) == "ruff==0.17.2"
    assert change.ruff_pin(tmp_path / "none") == "ruff"


def test_change_run_logs_usage_and_reports_it(tmp_path):
    from pipeline import usage

    def builder(message, cwd):
        with usage.tracked("opencode", "opencode/x-free"):
            (cwd / "app" / "main.py").write_text("x = 7\n")
        return 0, "ok"

    result = run(tmp_path, make_repo(tmp_path), builder, llm=FakeLLM())
    folder = result.report_path.parent
    assert result.usage_totals["calls"] >= 1
    assert (folder / "usage.jsonl").exists()
    assert "## Model usage" in result.report_path.read_text()
    assert json.loads((folder / "result.json").read_text())["usage"]["calls"] >= 1


def test_budget_stops_the_run_and_marks_it_not_ready(tmp_path):
    from pipeline import usage

    def builder(message, cwd):
        with usage.tracked("opencode", "opencode/x-free"):
            (cwd / "app" / "main.py").write_text("x = 8\n")
        return 0, "ok"

    result = run(
        tmp_path, make_repo(tmp_path), builder,
        gates=[[Gate("tests", False, "boom")]], limits=usage.Limits(max_calls=1),
    )
    assert not result.ready
    assert any(g.name == "budget" and not g.ok for g in result.gates)


def test_change_falls_back_when_the_first_model_is_blocked(tmp_path):
    def runner(model, message, cwd):
        if model == "first":
            return 1, "Error: Free usage limit reached."
        (cwd / "app" / "main.py").write_text("x = 11\n")
        return 0, "ok"

    result = run(
        tmp_path, make_repo(tmp_path), None,
        builders=["first", "second"], model_runner=runner, llm=FakeLLM(),
    )
    assert result.ready
    assert result.builders_used == ["second"] and result.builders_blocked == {"first": "limit"}
    report = result.report_path.read_text()
    assert "used: second" in report and "skipped: first (limit)" in report


def test_change_reports_when_every_builder_is_blocked(tmp_path):
    from pipeline.builders import AllBuildersBlocked

    def blocked(message, cwd):
        raise AllBuildersBlocked("No builder model is available: a (limit)")

    result = run(tmp_path, make_repo(tmp_path), blocked)
    assert not result.ready
    assert any(g.name == "builder" and not g.ok for g in result.gates)


def test_gates_use_uv_lock_when_no_requirements_dev(tmp_path):
    workspace = tmp_path / "w"
    workspace.mkdir()
    (workspace / "uv.lock").write_text("")
    seen = []

    def fake_run(cmd, cwd, timeout):
        seen.append(cmd)
        return 0, ""

    gates = change.run_gates(workspace, tmp_path / "venv", fake_run)
    assert [g.name for g in gates] == ["environment", "lock", "install", "lint", "tests"]
    assert all(g.ok for g in gates)
    assert any(cmd[:3] == ["uv", "export", "--frozen"] for cmd in seen)
    assert not any("house rules" == g.name for g in gates)


def test_gates_fail_clearly_with_no_dependency_files(tmp_path):
    gates = change.run_gates(tmp_path, tmp_path / "venv", lambda *a: (0, ""))
    assert len(gates) == 1 and not gates[0].ok
    assert "uv.lock" in gates[0].detail


def test_uv_gates_stop_at_first_failure(tmp_path):
    workspace = tmp_path / "w"
    workspace.mkdir()
    (workspace / "uv.lock").write_text("")
    gates = change.run_gates(workspace, tmp_path / "venv", lambda cmd, cwd, t: (1, "boom"))
    assert [g.name for g in gates] == ["environment"]


def test_copy_skips_run_output_and_backup_folders(tmp_path):
    repo = make_repo(tmp_path)
    for name in ("runs", "bakeoff-results", ".backup-before-evals"):
        (repo / name).mkdir()
        (repo / name / "x.txt").write_text("junk")
    change.copy_repo(repo, tmp_path / "copy")
    assert (tmp_path / "copy" / "app" / "main.py").exists()
    for name in ("runs", "bakeoff-results", ".backup-before-evals"):
        assert not (tmp_path / "copy" / name).exists()


class SpyLLM(FakeLLM):
    def chat(self, system, user):
        self.user = user
        return self.text


def test_review_gets_the_definitions_the_change_uses(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "app" / "__init__.py").write_text("")
    (repo / "app" / "services.py").write_text("def total(items: list, tax: float = 0.18) -> float:\n    return 0\n")
    builder = editing_builder({"app/main.py": "from app.services import total\n\nx = total([])\n"})
    llm = SpyLLM()
    result = run(tmp_path, repo, builder, llm=llm)
    assert result.ready
    assert "Definitions the changed code uses" in llm.user
    assert "def total(items: list, tax: float = 0.18) -> float:" in llm.user


class Flaky(FakeLLM):
    def __init__(self, answers):
        self.answers, self.calls = list(answers), 0

    def chat(self, system, user):
        self.calls += 1
        return self.answers.pop(0)


def test_review_asks_again_once_after_invalid_json():
    llm = Flaky(["not json at all", '{"issues": []}'])
    assert change.review_diff(llm, "req", "diff --git a/x b/x\n") == []
    assert llm.calls == 2
    import pytest

    llm = Flaky(["nope", "still nope"])
    with pytest.raises(ValueError, match="twice"):
        change.review_diff(llm, "req", "diff --git a/x b/x\n")
    assert llm.calls == 2


def test_pin_bump_is_regenerated_by_the_pipeline_and_the_reviewer_is_told(tmp_path):
    repo = make_repo(tmp_path)
    header = "# Pinned. Regenerate with: uv pip compile pyproject.toml -o requirements.txt --no-header"
    (repo / "requirements.txt").write_text(header + "\npypdf==6.21.2\n")
    builder = editing_builder({"requirements.txt": header + "\npypdf==6.21.4\n"})
    uv_calls = []

    def gate_runner(cmd, cwd, timeout):
        uv_calls.append(cmd)
        (cwd / "requirements.txt").write_text("pypdf==6.21.4\n")  # uv drops the header
        return 0, ""

    llm = SpyLLM()
    result = run(tmp_path, repo, builder, llm=llm, gate_runner=gate_runner, allow=("requirements.txt", "requirements-dev.txt", "pyproject.toml"))  # a pin bump is outside app files
    assert result.ready
    assert uv_calls and uv_calls[0][-2:] == ["--upgrade-package", "pypdf==6.21.4"]
    assert any(g.name == "pinned files regenerated" and g.ok for g in result.gates)
    assert "regenerated by the pipeline with uv pip compile" in llm.user
    report = result.report_path.read_text()
    assert "## Pinned files" in report and "upgraded pypdf==6.21.4" in report
    patch = result.patch_path.read_text()
    assert " " + header + "\n-pypdf==6.21.2\n+pypdf==6.21.4\n" in patch  # header kept, one pin changed


def test_builder_is_told_to_keep_notes_in_its_own_file():
    message = change.change_message("x", "")
    assert "Write your notes only in " + change.NOTES_FILE in message
    assert "edit only that one pin line" in message


def test_change_that_adds_a_secret_is_not_ready(tmp_path):
    repo = make_repo(tmp_path)
    builder = editing_builder({"app/settings.py": 'GROQ = "gsk_' + "Ab12Cd34" * 4 + '"\n'})
    result = run(tmp_path, repo, builder)
    scan = next(g for g in result.gates if g.name == "security scan")
    assert not scan.ok and "Groq key" in scan.detail and "Ab12Cd34" not in scan.detail
    assert not result.ready


class Answers:
    def __init__(self, model, answers):
        self.model, self.answers, self.calls = model, list(answers), 0

    def chat(self, system, user):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_invalid_json_twice_hands_the_review_to_the_fallback():
    from pipeline.llm import FallbackClient

    groq = Answers("groq", ["not json", "still not json"])
    muse = Answers("muse", ['{"issues": [{"severity": "minor", "file": "x", "problem": "p", "fix": "f"}]}'])
    issues = change.review_diff(FallbackClient([groq, muse]), "req", "diff --git a/x b/x\n")
    assert groq.calls == 2 and muse.calls == 1
    assert [i.severity for i in issues] == ["minor"]


def test_every_reviewer_invalid_or_down_fails_with_both_reasons():
    import pytest

    from pipeline.llm import FallbackClient

    groq = Answers("groq", ["nope", "nope"])
    muse = Answers("muse", [RuntimeError("Free usage limit reached")])
    with pytest.raises(RuntimeError, match="groq: invalid output twice.*muse: Free usage limit"):
        change.review_diff(FallbackClient([groq, muse]), "req", "diff --git a/x b/x\n")


def test_budget_stop_is_never_skipped():
    import pytest

    from pipeline import usage
    from pipeline.llm import FallbackClient

    groq = Answers("groq", [usage.BudgetExceeded("daily budget")])
    muse = Answers("muse", ['{"issues": []}'])
    with pytest.raises(usage.BudgetExceeded):
        change.review_diff(FallbackClient([groq, muse]), "req", "diff --git a/x b/x\n")
    assert muse.calls == 0


def test_report_lists_dependencies_and_shows_allowed_protected_files(tmp_path):
    repo = make_repo(tmp_path)
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "ci.yml").write_text("runs-on: ubuntu-latest\n")
    (repo / "pyproject.toml").write_text('[project]\nname = "app"\ndependencies = ["fastapi"]\n')
    builder = editing_builder({
        ".github/workflows/ci.yml": "runs-on: ubuntu-24.04\n",
        "pyproject.toml": '[project]\nname = "app"\ndependencies = ["fastapi", "reqeusts"]\n',
    })
    llm = SpyLLM()
    # protected files need their exact path: a folder entry such as ".github/" does not open them
    assert not run(tmp_path, repo, builder, llm=SpyLLM(), allow=(".github/", "pyproject.toml")).ready
    result = run(tmp_path, repo, builder, llm=llm, allow=(".github/workflows/ci.yml", "pyproject.toml"))
    report = result.report_path.read_text()
    assert "## Dependencies changed" in report and "added to pyproject.toml: reqeusts" in report
    assert "## Protected files changed: read every line" in report and "+runs-on: ubuntu-24.04" in report
    assert "Dependency changes in this patch" in llm.user and "reqeusts" in llm.user


def test_weakened_tests_fail_the_change(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_keep.py").write_text("def test_a():\n    assert 1\n\n\ndef test_b():\n    assert 1\n")
    builder = editing_builder({"tests/test_keep.py": "def test_a():\n    assert 1\n"})
    result = run(tmp_path, repo, builder)
    gate = next(g for g in result.gates if g.name == "tests not weakened")
    assert not gate.ok and "2 before, 1 after" in gate.detail and not result.ready
