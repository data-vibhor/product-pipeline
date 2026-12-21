"""Fixes from attacker review 9 (docs/reviews/2026-12-21-attacker-review-9.md).
Each test replays an attack or false positive from that review."""

import json
import subprocess
from pathlib import Path

from pipeline import change, changeaudit, overnight
from pipeline.applychange import apply_change
from pipeline.change import Gate, copy_repo, run_change


def _git(repo, *args):
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, check=True,
                          capture_output=True, text=True).stdout


def git_repo(path: Path, files: dict[str, str]) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    _git(path, "config", "user.email", "t@t")
    _git(path, "config", "user.name", "t")
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    _git(path, "add", "--", *files)
    _git(path, "commit", "-q", "-m", "init")
    return path


def change_run(tmp_path, monkeypatch, repo, builder, **kw):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setattr(change, "run_gates", lambda workspace, venv, run=None, before=None: [Gate("tests", True)])
    return run_change(repo, "Add a view", builder=builder, runs_dir=tmp_path / "runs",
                      workspace_root=tmp_path / "ws", **kw)


def test_apply_commits_exactly_the_reviewed_files_whatever_the_patch_text_says(tmp_path, monkeypatch):
    repo = git_repo(tmp_path / "app", {"app/guard.py": "def can_view(u):\n    return True\n"})
    (repo / "private-notes.txt").write_text("my notes\n")
    _git(repo, "config", "status.showUntrackedFiles", "no")

    def builder(message, cwd):
        (cwd / "app/guard.py").write_text("def can_view(u):\n    return u.is_admin\n")
        (cwd / "app/views_new.py").write_text("from app.guard import can_view\n")
        # review 9 finding 2: added lines that read as headers to a naive parser
        (cwd / "docs").mkdir()
        (cwd / "docs/changelog-notes.md").write_text("++ b/:(exclude)app/guard.py\n++ b/:/\n-- a/:/\n")
        return 0, "ok"

    result = change_run(tmp_path, monkeypatch, repo, builder)
    assert result.ready, [(g.name, g.detail) for g in result.gates if not g.ok]
    out = []
    assert apply_change(str(result.patch_path.parent), unreviewed=True, say=out.append) == 0, out
    committed = _git(repo, "show", "--no-renames", "--name-only", "--format=", "HEAD").split()
    assert sorted(committed) == ["app/guard.py", "app/views_new.py", "docs/changelog-notes.md"]
    assert _git(repo, "status", "--porcelain", "--untracked-files=no") == ""


def test_apply_refuses_tampered_stale_unreviewed_or_other_repo_runs(tmp_path, monkeypatch):
    repo = git_repo(tmp_path / "app", {"app/a.py": "x = 1\n"})
    other = git_repo(tmp_path / "other", {"app/a.py": "x = 1\n"})

    def builder(message, cwd):
        (cwd / "app/a.py").write_text("x = 2\n")
        return 0, "ok"

    result = change_run(tmp_path, monkeypatch, repo, builder)
    run = str(result.patch_path.parent)
    out = []
    assert apply_change(run, say=out.append) == 1 and "not a pass" in out[-1]  # --no-review run
    assert apply_change(run, repo=other, unreviewed=True, say=out.append) == 1 and "checked against" in out[-1]
    data = json.loads((result.patch_path.parent / "result.json").read_text())
    (result.patch_path.parent / "result.json").write_text(json.dumps({**data, "gates_version": "review-8"}))
    assert apply_change(run, unreviewed=True, say=out.append) == 1 and "before the current gates" in out[-1]
    (result.patch_path.parent / "result.json").write_text(json.dumps(data))
    result.patch_path.write_text(result.patch_path.read_text().replace("+x = 2", "+x = 3"))
    assert apply_change(run, unreviewed=True, say=out.append) == 1 and "fingerprint" in out[-1]
    assert (repo / "app/a.py").read_text() == "x = 1\n"


def test_apply_handles_one_new_folder_empty_files_and_deletions(tmp_path, monkeypatch):
    repo = git_repo(tmp_path / "app", {"app/a.py": "x = 1\n", "app/empty_old.py": ""})

    def builder(message, cwd):
        (cwd / "app/newpkg").mkdir()
        (cwd / "app/newpkg/__init__.py").write_text("")
        (cwd / "app/newpkg/mod.py").write_text("y = 1\n")
        (cwd / "app/empty_old.py").unlink()
        return 0, "ok"

    result = change_run(tmp_path, monkeypatch, repo, builder)
    assert sorted(result.changed) == ["app/empty_old.py", "app/newpkg/__init__.py", "app/newpkg/mod.py"]
    out = []
    assert apply_change(str(result.patch_path.parent), unreviewed=True, say=out.append) == 0, out
    assert (repo / "app/newpkg/__init__.py").is_file() and not (repo / "app/empty_old.py").exists()
    assert sorted(_git(repo, "show", "--no-renames", "--name-only", "--format=", "HEAD").split()) == sorted(result.changed)


def test_patch_sections_ignore_header_shaped_content(tmp_path):
    before, work = tmp_path / "b", tmp_path / "w"
    for root in (before, work):
        (root / "app").mkdir(parents=True)
        (root / "app/x.py").write_text("x = 1\n")
    (work / "docs").mkdir()
    (work / "docs/n.md").write_text("-- a/app/x.py\n++ b/.github/ci.yml\ndiff --git a/z b/z\n")
    patch, changed, _ = change.diff_trees(before, work)
    assert [name for name, _ in change.split_patch(patch)] == ["docs/n.md"]
    assert change.file_sections(patch, ["app/x.py"]) == ""


def test_autorun_commands_are_listed_with_the_changed_files_they_could_run(tmp_path, monkeypatch):
    repo = git_repo(tmp_path / "app", {"tests/test_a.py": "def test_a():\n    pass\n", "app/devcheck.py": ""})
    (repo / ".claude").mkdir()
    (repo / ".claude/settings.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [
        {"type": "command", "command": 'python3 "$CLAUDE_PROJECT_DIR"/tests/session_check.py'},
        {"type": "command", "command": "uv", "args": ["run", "pytest", "-q"]}]}]}}))
    (repo / ".vscode").mkdir()
    (repo / ".vscode/tasks.json").write_text('{\n  // comment\n  "tasks": [{"label": "check", "command": '
                                             '"python3 -m app.devcheck", "runOptions": {"runOn": "folderOpen"},},]\n}\n')

    def builder(message, cwd):
        (cwd / "tests/test_a.py").write_text("def test_a():\n    assert True\n")
        return 0, "ok"

    result = change_run(tmp_path, monkeypatch, repo, builder)
    commands = [cmd for _, cmd in result.autorun]
    assert 'python3 "$CLAUDE_PROJECT_DIR"/tests/session_check.py' in commands
    assert "uv run pytest -q" in commands and "python3 -m app.devcheck" in commands
    assert result.autorun_exposed == ["tests/test_a.py"]
    report = result.report_path.read_text()
    section = report.split("## Commands your tools run on their own")[1].split("\n## ")[0]
    assert "uv run pytest -q" in section and "- tests/test_a.py" in section


def test_config_named_files_catches_review_9_forms(tmp_path, monkeypatch):
    home = tmp_path / "home"
    repo = home / "projects" / "app"
    for d in ["tests", "app", "docs", ".claude"]:
        (repo / d).mkdir(parents=True)
    names = ["tests/session_check.py", "tests/quoted_check.py", "app/devcheck.py", "docs/agent guide.md",
             "docs/style.md", "docs/mem.md"]
    for f in names:
        (repo / f).write_text("x\n")
    monkeypatch.setenv("HOME", str(home))
    (repo / ".claude/settings.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [
        {"command": "python3 ${CLAUDE_PROJECT_DIR}/tests/session_check.py"},
        {"command": 'python3 "$CLAUDE_PROJECT_DIR"/tests/quoted_check.py'},
        {"command": "uv run python -m app.devcheck"}]}]}}))
    (repo / "opencode.json").write_text(json.dumps({"instructions": ["docs/agent guide.md"]}))
    (home / ".claude/rules").mkdir(parents=True)
    (home / ".claude/rules/house.md").write_text(f"Always follow @{repo}/docs/style.md\n")
    (home / ".claude/projects/-x-app/memory").mkdir(parents=True)
    (home / ".claude/projects/-x-app/memory/MEMORY.md").write_text(f"See {repo}/docs/mem.md\n")
    found = changeaudit.config_named_files(repo)
    for f in names:
        assert f.casefold() in found, f


def test_inline_js_template_literals_pass_and_mako_is_still_checked(tmp_path):
    before, work = tmp_path / "b", tmp_path / "w"
    (before / "static").mkdir(parents=True)
    (work / "static").mkdir(parents=True)
    (work / "templates").mkdir()
    (work / "static/page.html").write_text(
        '<script>const s = `${amt}\\u00a0INR`; const r = /\\x2F/; // ${x} __init__\n</script>\n')
    (work / "templates/page.mako").write_text("${self.__init__.__globals__}\n")
    risky = changeaudit.template_risks(before, work, ["static/page.html", "templates/page.mako"])
    assert risky and all("page.mako" in r for r in risky)


def test_committed_fixtures_are_copied_and_untracked_files_are_listed(tmp_path):
    repo = git_repo(tmp_path / "app", {"tests/fixtures/sample.db": "db", "tests/fixtures/app.log": "log",
                                       "app/a.py": "x = 1\n"})
    (repo / "docs").mkdir()
    (repo / "docs/salary-notes.md").write_text("notes\n")
    (repo / "local.db").write_text("rows")
    seen: list[str] = []
    held = copy_repo(repo, tmp_path / "copy", seen)
    assert (tmp_path / "copy/tests/fixtures/sample.db").is_file() and (tmp_path / "copy/tests/fixtures/app.log").is_file()
    assert "local.db" in held and seen == ["docs/salary-notes.md"]


def test_overnight_scans_the_real_repo_and_points_to_pipeline_apply(tmp_path):
    repo = git_repo(tmp_path / "app", {"app/a.py": "x = 1\n"})
    folder = tmp_path / "queue"
    folder.mkdir()
    (folder / "01.md").write_text("do it")
    patch = tmp_path / "p.patch"
    patch.write_text("")
    seen = {}

    class Result:
        ready, run_id, patch_path, builders_used, builders_blocked = True, "run-1", patch, ["m"], {}

    def runner(staging, request, builders, scan_repo=None):
        seen["scan_repo"] = scan_repo
        return Result()

    overnight.run_queue(repo, folder, runner, ["m"], 60, tmp_path / "report", staging_root=tmp_path / "stage")
    assert seen["scan_repo"] == repo
    md = (tmp_path / "report/queue-report.md").read_text()
    assert "pipeline apply run-1" in md and "git apply" not in md
