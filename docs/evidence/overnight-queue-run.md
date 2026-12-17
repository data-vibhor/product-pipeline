# Evidence: the overnight queue change (17 Dec 2026)

This is a real `pipeline change` run, unedited except for the home folder path. The pipeline marked it READY. A review afterwards still found problems, which shows why the pipeline hands back a patch instead of merging it.

## What the review found after the pipeline said READY

1. **Bug:** the report's "Apply in this order" lines printed the patch path inside angle brackets, so pasting them into a shell failed. The builder had copied a placeholder from the request literally.
2. **Gap:** the request said reports are always written, but a crash in the runner skipped them.
3. **Missing test:** nothing tested a patch that does not apply.
4. **Security gate:** the security scan flagged the new subprocess call. The `change` gates do not run that scan, so the pipeline could not catch it. CI does run it.

All four were fixed in commit `cf0a3d6`. The new tests for 1 and 2 fail on the builder's version and pass on the fixed one.

## The run report as the pipeline wrote it


### Request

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

### Verdict

READY to apply

### Checks

- pass: environment
- pass: lock
- pass: install
- pass: lint
- pass: tests

### Review

Verdict: pass


### Builder models

- used: opencode/nemotron-3.5-super-vl-free

### Model usage

| Stage | Model | Calls | Failed | Prompt tokens | Completion tokens | Seconds | Cost (USD) |
|---|---|---|---|---|---|---|---|
| build | opencode/nemotron-3.5-super-vl-free | 1 | 0 | n/a | n/a | 435.9 | 0.0000 |
| fix 1 | opencode/nemotron-3.5-super-vl-free | 1 | 0 | n/a | n/a | 259.1 | 0.0000 |
| review | groq/openai/gpt-oss-120b | 1 | 0 | 5277 | 2956 | 6.9 | n/a |

### Files changed

- pipeline/overnight.py
- tests/test_overnight.py

### Builder notes

# Change notes

### What changed
- Created pipeline/overnight.py: overnight task queue core with pending_tasks, filter_builders, apply_patch, QueueReport, and run_queue. Standard library only; no imports from other pipeline modules.
- Created tests/test_overnight.py: tests covering two ready tasks in order, blocked-then-ready on retry, blocked until the deadline with later tasks skipped, a not-ready result with a builder used failing the queue, pending_tasks ordering and skipping, filter_builders, empty patch handling, and report file writing.

### Why
The change request asks for this task queue core as new files only; no other file is touched.

### Which test covers it
tests/test_overnight.py covers every function in pipeline/overnight.py, including all seven behaviours from the change request.

### Unsure
- apply_patch runs `git apply` on the staging copy, which is copied without its .git directory, so it relies on git apply working on a plain working tree. The task design (staging excludes .git) implies that, but I could not verify it because commands are not allowed in this session.
- The exact wording of report.stopped sentences is my choice; the spec only requires one sentence explaining why the queue stopped.

### Apply

```
cd ~/projects/product-pipeline
git apply --check runs/change-20261217-123003-1634/change.patch && git apply runs/change-20261217-123003-1634/change.patch
```

Then review the changes, run the tests, and commit and push yourself. The pipeline never pushes.
