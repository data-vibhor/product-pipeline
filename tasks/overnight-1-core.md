Add an overnight task queue core. New file pipeline/overnight.py and tests in tests/test_overnight.py. Do not change other files. Do not name any module queue.py.

pipeline/overnight.py (standard library only, plus nothing from other pipeline modules):

pending_tasks(folder: Path) -> list[Path]: the .md files directly inside folder, sorted by name, skipping names that start with "_" or "README". Missing folder returns [].

filter_builders(models: list[str], listed: set[str]) -> tuple[list[str], dict[str, str]]: keep a model unless it starts with "opencode/" and is not in listed. Dropped models go in the dict as {model: "not in opencode models"}.

apply_patch(patch: Path, folder: Path) -> bool: if the patch file is empty return True. Else run subprocess ["git", "apply", "-p1", "--whitespace=nowarn", str(patch)] with cwd=folder, return returncode == 0.

@dataclass QueueReport: items: list[dict]; patches: list[str]; stopped: str = "". Each item has task (file name), status ("done", "failed", "blocked", "skipped"), run_id, attempts (int), note (str).

run_queue(repo, folder, runner, builders, max_wait_seconds, report_dir, retry_seconds=1200, sleep=time.sleep, now=time.monotonic, staging_root=None) -> QueueReport:
- staging_root defaults to a new tempfile.mkdtemp(prefix="queue-"). Copy repo to staging_root/repo with shutil.copytree and ignore_patterns(".venv", ".git", "runs", "bakeoff-results", "__pycache__", ".backup-before-*", "queue").
- deadline = now() + max_wait_seconds.
- For each task from pending_tasks(folder), in order: request = task.read_text(). attempts = 0. Loop: attempts += 1; result = runner(staging, request, builders). The runner returns an object with attributes ready, run_id, patch_path, builders_used (list), builders_blocked (dict).
  - If result.ready: apply_patch(result.patch_path, staging). If applying fails, status "failed" with note "patch did not apply to the staging copy" and stop. Otherwise status "done", append str(result.patch_path) to report.patches, go to the next task.
  - If not ready and not result.builders_used and result.builders_blocked (no builder worked): if now() + retry_seconds > deadline, status "blocked" with note "no builder available before the time budget ended" and stop. Else sleep(retry_seconds) and loop again.
  - Any other not ready result: status "failed", note "gates or builder failed, see the run report", stop.
- When stopping early, every remaining task gets status "skipped" and report.stopped says why (one sentence).
- Always write report_dir/queue-report.json (items, patches, stopped) and report_dir/queue-report.md before returning. The markdown lists each task with status, run id and attempts, and an "Apply in this order" section with one line per patch: git apply -p1 <patch path>. Create report_dir if missing.

Tests (fake runner, fake sleep that records calls, fake now that advances by the sleep amounts, tmp_path):
1. Two tasks both READY: patches list has two entries in order. The second task's runner call sees a file created by the first task's patch in the staging copy (use a small hand-written patch that adds a new file; the fake runner writes the patch file).
2. Blocked once, then READY on retry: sleep called once with retry_seconds, status "done", attempts 2.
3. Blocked until the deadline: status "blocked", the later task is "skipped", stopped is not empty.
4. A not ready result with builders_used non-empty: status "failed", queue stops, later tasks "skipped".
5. pending_tasks ordering and skipping of README and underscore names, and a missing folder.
6. filter_builders keeps groq models, drops a missing opencode model.
7. queue-report.json and queue-report.md are written and the md contains "git apply -p1".
Keep ruff clean.
