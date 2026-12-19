"""Overnight task queue core.

Runs .md task files through a builder runner against a staged copy of a repo,
with retries, a time budget, and JSON and markdown reports. Standard library
only: nothing here imports from other pipeline modules.
"""

import json
import os
import shlex
import shutil
import subprocess  # nosec B404
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# Names ignored when a repo is copied to its staging area.
IGNORE_NAMES = (
    ".venv",
    ".git",
    "runs",
    "bakeoff-results",
    "__pycache__",
    ".backup-before-*",
    "queue",
)


def _ignore(folder: str, names: list[str]) -> set[str]:
    from pipeline.change import is_agent_config, is_secret_file

    skip = {n for n in names if is_secret_file(n) or is_agent_config(n) or os.path.islink(os.path.join(folder, n))}
    return set(shutil.ignore_patterns(*IGNORE_NAMES)(folder, names)) | skip


def pending_tasks(folder: Path) -> list[Path]:
    """The .md task files directly inside folder, sorted by name.

    Names starting with "_" or "README" are skipped. A missing folder returns [].
    """
    folder = Path(folder)
    if not folder.is_dir():
        return []
    tasks: list[Path] = []
    for path in folder.iterdir():
        if not path.is_file():
            continue
        if path.suffix != ".md":
            continue
        if path.name.startswith("_") or path.name.startswith("README"):
            continue
        tasks.append(path)
    tasks.sort(key=lambda path: path.name)
    return tasks


def filter_builders(models: list[str], listed: set[str]) -> tuple[list[str], dict[str, str]]:
    """Keep a model unless it is an unlisted opencode/ model.

    Dropped models are returned as {model: "not in opencode models"}.
    """
    kept: list[str] = []
    dropped: dict[str, str] = {}
    for model in models:
        if model.startswith("opencode/") and model not in listed:
            dropped[model] = "not in opencode models"
        else:
            kept.append(model)
    return kept, dropped


def apply_patch(patch: Path, folder: Path) -> bool:
    """Apply a git patch inside folder. An empty patch applies trivially."""
    if patch.stat().st_size == 0:
        return True
    proc = subprocess.run(  # nosec B603 B607
        ["git", "apply", "-p1", "--whitespace=nowarn", str(patch)],
        check=False,
        cwd=folder,
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


@dataclass
class QueueReport:
    items: list[dict]
    patches: list[str]
    stopped: str = ""


def _cell(value: object) -> str:
    """One markdown table cell: pipes escaped and newlines flattened."""
    return str(value).replace("|", "\\|").replace("\n", " ")


def write_reports(report: QueueReport, report_dir: Path) -> None:
    """Write queue-report.json and queue-report.md into report_dir."""
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "queue-report.json").write_text(
        json.dumps(
            {"items": report.items, "patches": report.patches, "stopped": report.stopped},
            indent=2,
        )
        + "\n"
    )
    lines = [
        "# Queue report",
        "",
        "| Task | Status | Run id | Attempts | Note |",
        "|----|--------|--------|----------|------|",
    ]
    for item in report.items:
        cells = [item["task"], item["status"], item["run_id"], item["attempts"], item["note"]]
        lines.append("| " + " | ".join(_cell(value) for value in cells) + " |")
    lines += ["", "## Apply in this order", "", "From the app folder, after reading each patch:", "", "```"]
    for patch in report.patches:
        lines.append(f"git apply -p1 {shlex.quote(str(Path(patch).resolve()))}")
    lines.append("```")
    (report_dir / "queue-report.md").write_text("\n".join(lines).rstrip() + "\n")


def run_queue(
    repo: Path,
    folder: Path,
    runner: Callable[[Path, str, list[str]], object],
    builders: list[str],
    max_wait_seconds: float,
    report_dir: Path,
    retry_seconds: float = 1200,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
    staging_root: Path | None = None,
) -> QueueReport:
    """Run every task in folder through runner on a staged copy of repo."""
    repo = Path(repo)
    folder = Path(folder)
    report_dir = Path(report_dir)
    if staging_root is None:
        staging_root = Path(tempfile.mkdtemp(prefix="queue-"))
    else:
        staging_root = Path(staging_root)
    staging = staging_root / "repo"
    shutil.copytree(repo, staging, ignore=_ignore, symlinks=True)
    deadline = now() + max_wait_seconds
    report = QueueReport(items=[], patches=[])

    def mark_rest_skipped(start: int, reason: str) -> None:
        report.stopped = reason
        for task in tasks[start:]:
            report.items.append(
                {
                    "task": task.name,
                    "status": "skipped",
                    "run_id": "",
                    "attempts": 0,
                    "note": "",
                }
            )

    tasks = pending_tasks(folder)
    current: tuple[int, Path, int] | None = None
    try:
        for index, task in enumerate(tasks):
            current = (index, task, 0)
            request = task.read_text()
            attempts = 0
            while True:
                attempts += 1
                current = (index, task, attempts)
                result = runner(staging, request, builders)
                if result.ready:
                    if apply_patch(result.patch_path, staging):
                        report.items.append(
                            {
                                "task": task.name,
                                "status": "done",
                                "run_id": result.run_id,
                                "attempts": attempts,
                                "note": "",
                            }
                        )
                        report.patches.append(str(result.patch_path))
                        break
                    report.items.append(
                        {
                            "task": task.name,
                            "status": "failed",
                            "run_id": result.run_id,
                            "attempts": attempts,
                            "note": "patch did not apply to the staging copy",
                        }
                    )
                    mark_rest_skipped(index + 1, "Stopped early: the patch did not apply to the staging copy.")
                    write_reports(report, report_dir)
                    return report
                if not result.builders_used and result.builders_blocked:
                    if now() + retry_seconds > deadline:
                        report.items.append(
                            {
                                "task": task.name,
                                "status": "blocked",
                                "run_id": result.run_id,
                                "attempts": attempts,
                                "note": "no builder available before the time budget ended",
                            }
                        )
                        mark_rest_skipped(
                            index + 1,
                            "Stopped early: no builder available before the time budget ended.",
                        )
                        write_reports(report, report_dir)
                        return report
                    sleep(retry_seconds)
                    continue
                report.items.append(
                    {
                        "task": task.name,
                        "status": "failed",
                        "run_id": result.run_id,
                        "attempts": attempts,
                        "note": "gates or builder failed, see the run report",
                    }
                )
                mark_rest_skipped(index + 1, "Stopped early: gates or builder failed, see the run report.")
                write_reports(report, report_dir)
                return report
    except Exception as error:
        # A crash in the runner, or anywhere in the loop, must still leave a report behind.
        if current is not None:
            index, task, attempts = current
            # Add a row for the crashed task only if it does not have one yet.
            if len(report.items) == index:
                report.items.append(
                    {
                        "task": task.name,
                        "status": "failed",
                        "run_id": "",
                        "attempts": attempts,
                        "note": f"runner raised {type(error).__name__}: {error}",
                    }
                )
            if not report.stopped:
                mark_rest_skipped(index + 1, "Stopped early: the runner raised an error.")
        else:
            report.stopped = "Stopped early: an error was raised before any task ran."
        write_reports(report, report_dir)
        raise

    write_reports(report, report_dir)
    return report
