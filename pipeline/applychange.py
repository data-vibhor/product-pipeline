"""Apply a READY change to the owner's repo with every git hook switched off.

Review 8: following the report by hand ("commit, then push") ran pre-commit or pre-push
hooks, and a hook can run a file the builder just changed. This command does the git steps
for the owner so no hook runs: git apply, git add of the exact changed files, commit and,
only with --push, push, each with core.hooksPath=/dev/null and --no-verify. It never runs
tests, installs or the app.
"""

from __future__ import annotations

import json
import subprocess  # nosec B404: fixed git argv only
from collections.abc import Callable, Sequence
from pathlib import Path

NO_HOOKS = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
Runner = Callable[[Sequence[str], Path], tuple[int, str]]


def git_runner(cmd: Sequence[str], cwd: Path) -> tuple[int, str]:
    proc = subprocess.run(  # nosec B603: fixed git argv, the owner's own repo
        list(cmd), cwd=cwd, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL, check=False,
    )
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def patch_files(patch: str) -> list[str]:
    """Paths a patch touches, as the pipeline wrote it ("--- a/x" and "+++ b/x" headers)."""
    files: list[str] = []
    for line in patch.split("\n"):
        for prefix in ("--- a/", "+++ b/"):
            if line.startswith(prefix):
                name = line[len(prefix):]
                if name not in files:
                    files.append(name)
    return files


def run_dir_for(run: str, runs_dir: Path) -> Path:
    path = Path(run)
    return path if path.is_dir() else runs_dir / run


def apply_change(run: str, runs_dir: Path = Path("runs"), repo: Path | None = None, push: bool = False,
                 message: str | None = None, git: Runner = git_runner, say=print) -> int:
    base = run_dir_for(run, runs_dir)
    result_file = base / "result.json"
    if not result_file.is_file():
        say(f"No run at {base}.")
        return 1
    result = json.loads(result_file.read_text())
    if not result.get("ready"):
        say("This change is NOT READY. Nothing applied.")
        return 1
    repo = Path(repo or result.get("repo") or "").expanduser()
    if not (repo / ".git").exists():
        say(f"{repo} is not a git repo. Pass --repo.")
        return 1
    patch_path = (base / "change.patch").resolve()
    files = patch_files(patch_path.read_text())
    if not files:
        say("The patch is empty. Nothing to apply.")
        return 1
    code, out = git([*NO_HOOKS, "status", "--porcelain", "--", *files], repo)
    if code != 0 or out:
        say("These files have uncommitted changes in your repo; commit or stash them first:\n" + out)
        return 1
    message = message or "pipeline: " + (base / "request.md").read_text(errors="ignore").strip().split("\n")[0][:72] \
        if (base / "request.md").is_file() else message or f"pipeline change {result.get('run_id', '')}"
    steps = [
        [*NO_HOOKS, "apply", "--check", str(patch_path)],
        [*NO_HOOKS, "apply", str(patch_path)],
        [*NO_HOOKS, "add", "--", *files],
        [*NO_HOOKS, "commit", "--no-verify", "-m", message, "--", *files],
    ]
    if push:
        steps.append([*NO_HOOKS, "push", "--no-verify"])
    for cmd in steps:
        say("$ " + " ".join(cmd))
        code, out = git(cmd, repo)
        if out:
            say(out)
        if code != 0:
            say("Stopped: that step failed. Nothing after it ran.")
            return 1
    say("Applied and committed with hooks off" + (" and pushed." if push else ". Push with: pipeline apply --push, "
                                                   "or git -c core.hooksPath=/dev/null push --no-verify"))
    return 0
