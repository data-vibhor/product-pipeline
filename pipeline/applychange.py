"""Apply a READY change to the owner's repo with every git hook switched off.

Review 8: following the report by hand ("commit, then push") ran pre-commit or pre-push
hooks, and a hook can run a file the builder just changed. This command does the git steps
for the owner so no hook runs: git apply, git add of the exact changed files, commit and,
only with --push, push, each with core.hooksPath=/dev/null and --no-verify. It never runs
tests, installs or the app.

Review 9: the file list came from the patch text, which the builder controls, so an added
line could drop a reviewed file from the commit or sweep in a local one. Now the list comes
from the run's own record, must equal what `git apply --numstat` says the patch touches, and
every git step reads paths literally (no pathspec magic). The run carries a fingerprint of
its patch and the gates it passed, so a tampered, stale or other-repo run is refused.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess  # nosec B404: fixed git argv only
from collections.abc import Callable, Sequence
from pathlib import Path

GATES_VERSION = "review-10"
NO_HOOKS = ["git", "--literal-pathspecs", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
Runner = Callable[[Sequence[str], Path], tuple[int, str, str]]


def git_runner(cmd: Sequence[str], cwd: Path) -> tuple[int, str, str]:
    proc = subprocess.run(  # nosec B603: fixed git argv, the owner's own repo
        list(cmd), cwd=cwd, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL, check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def patch_sha256(patch: bytes) -> str:
    return hashlib.sha256(patch).hexdigest()


def run_dir_for(run: str, runs_dir: Path) -> Path:
    path = Path(run)
    return path if path.is_dir() else runs_dir / run


def used_filters(repo: Path) -> list[str]:
    """Filter names the repo's attributes use. The builder cannot change these files: dotfiles
    and .git/ are outside what a builder may change."""
    names: list[str] = []
    for path in (repo / ".gitattributes", repo / ".git" / "info" / "attributes"):
        try:
            text = path.read_text(errors="ignore") if path.is_file() else ""
        except OSError:
            continue
        names += re.findall(r"(?<![\w-])filter=([\w.-]+)", text)
    return sorted(set(names))


def numstat_files(out: str) -> list[str]:
    """Paths from `git apply --numstat -z`: "added<TAB>deleted<TAB>path" records, NUL-ended."""
    files = []
    for record in out.split("\0"):
        parts = record.split("\t", 2)
        if len(parts) == 3:
            files.append(parts[2])
    return files


def show_autorun(repo: Path, changed: list[str], say) -> None:
    """Option A's visibility, at the moment the code lands (review 10). Read from the live repo."""
    from pipeline.change import (
        one_line,  # here, not at the top: change.py imports this module
    )
    from pipeline.changeaudit import autorun_commands, autorun_exposure

    commands = autorun_commands(repo)
    if not commands:
        return
    say("\nYour tools run these commands on their own in this repo:")
    for where, cmd in commands:
        say(f"  {one_line(where)}: {one_line(cmd)}")
    exposed = autorun_exposure(commands, changed)
    if exposed:
        say("They could run these changed files. Read the diff before you open Claude Code or VS Code here:")
        for name in exposed:
            say(f"  {one_line(name)}")
    say("")


def apply_change(run: str, runs_dir: Path = Path("runs"), repo: Path | None = None, push: bool = False,
                 message: str | None = None, unreviewed: bool = False, git: Runner = git_runner, say=print) -> int:
    base = run_dir_for(run, runs_dir)
    result_file = base / "result.json"
    if not result_file.is_file():
        say(f"No run at {base}.")
        return 1
    result = json.loads(result_file.read_text())
    if not result.get("ready"):
        say("This change is NOT READY. Nothing applied.")
        return 1
    if result.get("gates_version") != GATES_VERSION:
        say("This run was made before the current gates (or by another tool). Run the change again. Nothing applied.")
        return 1
    if result.get("review_verdict") != "pass" and not unreviewed:
        say(f"The reviewer verdict for this run is {result.get('review_verdict')!r}, not a pass. "
            "Pass --unreviewed only if you read the whole diff yourself. Nothing applied.")
        return 1
    recorded = Path(result.get("repo") or "")
    repo = Path(repo).expanduser() if repo else recorded
    if repo.resolve() != recorded.resolve():
        say(f"This run was checked against {recorded}, not {repo}. Nothing applied.")
        return 1
    if not (repo / ".git").exists():
        say(f"{repo} is not a git repo. Nothing applied.")
        return 1
    patch_path = (base / "change.patch").resolve()
    patch = patch_path.read_bytes()
    if patch_sha256(patch) != result.get("patch_sha256"):
        say("change.patch is not the patch this run checked (its fingerprint differs). Nothing applied.")
        return 1
    if result.get("binary"):
        say("The run changed files the patch cannot carry (binary or not UTF-8), so applying it would commit "
            f"only part of what was tested: {result['binary']!r}. Nothing applied.")
        return 1
    expected = result.get("changed", [])
    if not expected:
        say("The patch is empty. Nothing to apply.")
        return 1
    code, out, err = git([*NO_HOOKS, "apply", "--numstat", "-z", str(patch_path)], repo)
    touched = numstat_files(out)
    if code != 0 or sorted(touched) != sorted(expected):
        say("The patch does not touch exactly the files this run recorded. Nothing applied.\n"
            f"Recorded: {expected}\nIn the patch: {touched}\n{err.strip()}")
        return 1
    code, out, err = git([*NO_HOOKS, "status", "--porcelain", "-z", "--untracked-files=all", "--", *expected], repo)
    if code != 0 or out:
        say("These files have uncommitted changes in your repo; commit or stash them first:\n"
            + (out.replace("\0", "\n") or err).strip())
        return 1
    filters = used_filters(repo)
    if filters:
        # review 9: git apply and git add run filter drivers from his own config (git-lfs, git-crypt)
        say("Note: this repo uses git filters (" + ", ".join(filters) + "). git apply and git add run the "
            "commands your git config sets for them; they come from your config, not from the builder.")
    if not message:
        request = base / "request.md"
        first = request.read_text(errors="ignore").strip().split("\n")[0][:72] if request.is_file() else ""
        message = "pipeline: " + first if first else f"pipeline change {result.get('run_id', '')}"
    steps = [
        [*NO_HOOKS, "apply", "--check", str(patch_path)],
        [*NO_HOOKS, "apply", str(patch_path)],
        [*NO_HOOKS, "add", "--", *expected],
        [*NO_HOOKS, "commit", "--no-verify", "-m", message, "--", *expected],
    ]
    if push:
        steps.append([*NO_HOOKS, "push", "--no-verify"])
    applied = False
    for number, cmd in enumerate(steps):
        say("$ " + " ".join(cmd))
        code, out, err = git(cmd, repo)
        text = (out + err).strip()
        if text:
            say(text)
        if code != 0:
            if applied and number < 4:
                say("Stopped: that step failed. The patch IS applied to your files but not committed. To undo:\n"
                    + "  cd " + str(repo) + "\n"
                    + "  git --literal-pathspecs -c core.hooksPath=/dev/null apply -R " + str(patch_path))
            elif number == 4:
                say("Stopped: the commit is made but the push failed. Push later with "
                    "git -c core.hooksPath=/dev/null push --no-verify")
            else:
                say("Stopped: that step failed. Nothing was changed.")
            return 1
        if number == 1:
            applied = True
            show_autorun(repo, expected, say)
    say("Applied and committed with hooks off" + (" and pushed." if push else ". Push with: pipeline apply --push, "
                                                   "or git -c core.hooksPath=/dev/null push --no-verify"))
    return 0
