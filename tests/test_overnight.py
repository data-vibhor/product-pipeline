"""Tests for pipeline/overnight.py: the overnight task queue core."""

import json
from pathlib import Path

from pipeline.overnight import apply_patch, filter_builders, pending_tasks, run_queue


class RunResult:
    """A fake builder result with the attributes run_queue reads."""

    def __init__(self, ready, run_id, patch_path, builders_used, builders_blocked):
        self.ready = ready
        self.run_id = run_id
        self.patch_path = patch_path
        self.builders_used = list(builders_used)
        self.builders_blocked = dict(builders_blocked)


class Clock:
    """A controllable clock: sleep() advances now() by the same amount."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self):
        return self.now


FIRST_PATCH = """diff --git a/first-created.txt b/first-created.txt
new file mode 100644
--- /dev/null
+++ b/first-created.txt
@@ -0,0 +1 @@
+created by first task
"""

SECOND_PATCH = """diff --git a/second-created.txt b/second-created.txt
new file mode 100644
--- /dev/null
+++ b/second-created.txt
@@ -0,0 +1 @@
+created by second task
"""


def test_two_ready_tasks_apply_patches_in_order(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / "b.md").write_text("second task\n")
    (folder / "a.md").write_text("first task\n")

    seen_first_file = []

    def runner(staging_dir, request, builders):
        seen_first_file.append((staging_dir / "first-created.txt").exists())
        patch_path = tmp_path / f"patch-{len(seen_first_file)}.patch"
        patch_path.write_text(FIRST_PATCH if len(seen_first_file) == 1 else SECOND_PATCH)
        return RunResult(True, f"run-{len(seen_first_file)}", patch_path, [], {})

    report = run_queue(repo, folder, runner, ["groq/openai/gpt-oss-120b"], 3600, tmp_path / "reports")

    assert [item["status"] for item in report.items] == ["done", "done"]
    assert [item["task"] for item in report.items] == ["a.md", "b.md"]
    assert report.patches == [str(tmp_path / "patch-1.patch"), str(tmp_path / "patch-2.patch")]
    assert seen_first_file == [False, True]


def test_blocked_once_then_ready_on_retry(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / "a.md").write_text("task\n")

    clock = Clock()
    run_1 = tmp_path / "run-1.patch"
    run_2 = tmp_path / "run-2.patch"
    outcomes = [
        RunResult(False, "run-1", run_1, [], {"groq/openai/gpt-oss-120b": "limit"}),
        RunResult(True, "run-2", run_2, ["groq/openai/gpt-oss-120b"], {}),
    ]

    def runner(staging, request, builders):
        result = outcomes.pop(0)
        if result.ready:
            result.patch_path.write_text("")
        return result

    report = run_queue(
        repo,
        folder,
        runner,
        ["groq/openai/gpt-oss-120b"],
        3600,
        tmp_path / "reports",
        retry_seconds=1200,
        sleep=clock.sleep,
        now=clock,
    )

    assert len(report.items) == 1
    assert report.items[0]["status"] == "done"
    assert report.items[0]["attempts"] == 2
    assert report.items[0]["run_id"] == "run-2"
    assert report.patches == [str(run_2)]
    assert report.stopped == ""
    assert clock.sleeps == [1200]


def test_blocked_until_deadline_skips_later_tasks(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / "a.md").write_text("first\n")
    (folder / "b.md").write_text("second\n")

    clock = Clock()

    def runner(staging, request, builders):
        return RunResult(False, "run-1", Path("x.patch"), [], {"groq/x": "limit"})

    report = run_queue(
        repo,
        folder,
        runner,
        ["groq/x"],
        10,
        tmp_path / "reports",
        retry_seconds=1200,
        sleep=clock.sleep,
        now=clock,
    )

    assert report.items[0]["status"] == "blocked"
    assert report.items[0]["attempts"] == 1
    assert report.items[0]["note"] == "no builder available before the time budget ended"
    assert report.items[1]["status"] == "skipped"
    assert report.items[1]["attempts"] == 0
    assert report.items[1]["run_id"] == ""
    assert report.stopped == "Stopped early: no builder available before the time budget ended."
    assert clock.sleeps == []


def test_not_ready_with_a_builder_used_fails_and_stops(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / "a.md").write_text("first\n")
    (folder / "b.md").write_text("second\n")

    def runner(staging, request, builders):
        return RunResult(False, "run-1", Path("x.patch"), ["groq/x"], {})

    report = run_queue(repo, folder, runner, ["groq/x"], 3600, tmp_path / "reports")

    assert report.items[0]["status"] == "failed"
    assert report.items[0]["attempts"] == 1
    assert report.items[0]["note"] == "gates or builder failed, see the run report"
    assert report.items[1]["status"] == "skipped"
    assert report.stopped == "Stopped early: gates or builder failed, see the run report."


def test_pending_tasks_order_and_skips(tmp_path):
    folder = tmp_path / "tasks"
    folder.mkdir()
    for name in ["z.md", "a.md", "_hidden.md", "README.md", "notes.txt"]:
        (folder / name).write_text("x\n")
    assert [path.name for path in pending_tasks(folder)] == ["a.md", "z.md"]
    assert pending_tasks(tmp_path / "nope") == []


def test_filter_builders_keeps_groq_and_listed_opencode():
    kept, dropped = filter_builders(
        ["groq/openai/gpt-oss-120b", "opencode/beam-free", "opencode/missing-model"],
        {"opencode/beam-free"},
    )
    assert kept == ["groq/openai/gpt-oss-120b", "opencode/beam-free"]
    assert dropped == {"opencode/missing-model": "not in opencode models"}


def test_apply_patch_empty_patch_applies_without_git(tmp_path):
    patch = tmp_path / "empty.patch"
    patch.write_text("")
    assert apply_patch(patch, tmp_path) is True


def test_queue_reports_are_written(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / "a.md").write_text("task\n")

    patch_path = tmp_path / "out.patch"
    patch_path.write_text("")

    def runner(staging, request, builders):
        return RunResult(True, "run-1", patch_path, [], {})

    run_queue(repo, folder, runner, ["groq/x"], 3600, tmp_path / "reports")

    report_dir = tmp_path / "reports"
    assert (report_dir / "queue-report.json").is_file()
    assert (report_dir / "queue-report.md").is_file()
    data = json.loads((report_dir / "queue-report.json").read_text())
    assert data == {
        "items": [
            {"task": "a.md", "status": "done", "run_id": "run-1", "attempts": 1, "note": ""}
        ],
        "patches": [str(patch_path)],
        "stopped": "",
    }
    md = (report_dir / "queue-report.md").read_text()
    assert "uv run python -m pipeline apply run-1" in md and "git apply" not in md
    assert "a.md" in md and "done" in md and "run-1" in md


def test_patch_that_does_not_apply_fails_and_stops(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / "a.md").write_text("first\n")
    (folder / "b.md").write_text("second\n")

    bad_patch = tmp_path / "bad.patch"
    bad_patch.write_text(
        "diff --git a/missing.txt b/missing.txt\n"
        "--- a/missing.txt\n"
        "+++ b/missing.txt\n"
        "@@ -1 +1 @@\n"
        "-this line is not there\n"
        "+replacement\n"
    )

    def runner(staging, request, builders):
        return RunResult(True, "run-1", bad_patch, ["groq/x"], {})

    report = run_queue(repo, folder, runner, ["groq/x"], 3600, tmp_path / "reports")

    assert report.items[0]["status"] == "failed"
    assert report.items[0]["note"] == "patch did not apply to the staging copy"
    assert report.items[1]["status"] == "skipped"
    assert report.patches == []
    assert report.stopped == "Stopped early: the patch did not apply to the staging copy."


def test_runner_crash_still_writes_reports(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    folder = tmp_path / "tasks"
    folder.mkdir()
    for name in ["a.md", "b.md", "c.md"]:
        (folder / name).write_text("task\n")

    patch_path = tmp_path / "ok.patch"
    patch_path.write_text("")
    calls = []

    def runner(staging, request, builders):
        calls.append(request)
        if len(calls) == 2:
            raise RuntimeError("network down")
        return RunResult(True, f"run-{len(calls)}", patch_path, ["groq/x"], {})

    report_dir = tmp_path / "reports"
    try:
        run_queue(repo, folder, runner, ["groq/x"], 3600, report_dir)
    except RuntimeError as error:
        assert str(error) == "network down"
    else:
        raise AssertionError("run_queue should re-raise the runner's error")

    data = json.loads((report_dir / "queue-report.json").read_text())
    assert [item["status"] for item in data["items"]] == ["done", "failed", "skipped"]
    assert [item["task"] for item in data["items"]] == ["a.md", "b.md", "c.md"]
    assert data["items"][1]["attempts"] == 1
    assert data["items"][1]["note"] == "runner raised RuntimeError: network down"
    assert data["stopped"] == "Stopped early: the runner raised an error."
    assert data["patches"] == [str(patch_path)]
    assert (report_dir / "queue-report.md").is_file()


def test_report_markdown_apply_lines_are_runnable_and_cells_escaped(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / "a.md").write_text("task\n")
    (folder / "b.md").write_text("task\n")

    patch_path = tmp_path / "out.patch"
    patch_path.write_text("")
    results = [
        RunResult(True, "run-1", patch_path, ["groq/x"], {}),
        RunResult(False, "run|2", Path("x.patch"), ["groq/x"], {}),
    ]

    def runner(staging, request, builders):
        return results.pop(0)

    run_queue(repo, folder, runner, ["groq/x"], 3600, tmp_path / "reports")

    md = (tmp_path / "reports" / "queue-report.md").read_text()
    assert f"- {patch_path}\n" in md and "pipeline apply run-1" in md
    assert "<" not in md and ">" not in md
    assert "run\\|2" in md
