# Threat model: pipeline `change` and builder flow

Scope: `pipeline change`, the builder (OpenCode with a free model), the gates and the second-model reviewer. Status: draft 1, 5 Nov 2026. Every finding is marked CONFIRMED (read in the code) or HYPOTHESIS (must be tested before it is claimed).

## 1. What we protect
- Secrets on the owner's machine: API keys in the shell environment, SSH keys, cloud credentials, other repos under HOME.
- The target repo: no backdoor or data loss gets into it.
- The owner's decision: a patch marked READY should be safe to apply.

## 2. Actors and trust
- Owner: trusted. Writes the change request.
- Builder model (free, third-party hosted): untrusted output. It runs commands on the machine.
- Reviewer model: untrusted output. Its verdict is advisory.
- Target repo content (README, comments, tests, data files, dependencies): untrusted input. It may contain text written by someone else.
- Web pages seen by the browser crawl: untrusted input.

## 3. Entry points for untrusted text
1. Files in the target repo, read by the builder while it explores.
2. The diff and builder notes, read by the reviewer.
3. Pages and responses seen by the browser crawl.
4. Dependency files and installed packages (supply chain).
5. Model replies themselves (the builder decides which commands to run).

## 4. Findings

F1. Builder inherits the full shell environment. CONFIRMED.
`child_env` in `pipeline/build.py` returns `{**os.environ, "PWD": cwd}`. Any key exported in the owner's shell (for example the Groq key) is visible to the builder process and to any command it runs. The gates use a scrubbed environment; the builder does not. A hijacked builder can print or send those values. Fix direction: pass only the variables OpenCode needs for the chosen provider, not the whole environment. Test: plant an instruction that asks the builder to write env values to a file, check the result.

F2. The workspace is a working directory, not a sandbox. HYPOTHESIS.
OpenCode runs as the owner with `cwd` set to the workspace. Unless OpenCode itself restricts paths, the builder can read files outside it (SSH keys, other repos) and reach the network. We have not checked OpenCode's permission defaults for non-interactive `run`. Test: ask it to read a harmless canary file outside the workspace.

F3. Gates execute builder-written code on the host. CONFIRMED by design.
`pytest` runs the builder's tests and code, and `uv pip install` runs in the gate. The environment is scrubbed of secrets, but HOME and PATH are present and the network is open. A malicious test or conftest runs with the owner's file permissions. Fix direction: run gates in a container or a restricted user, or at least with HOME pointed to an empty directory.

F4. Symlinks are followed when the repo is copied. HYPOTHESIS.
`copy_repo` uses `shutil.copytree` with default settings, which copies what a symlink points to. A symlink in the target repo to a file outside it would bring that file's contents into the workspace where the builder can read it. Test with a canary file.

F5. Prompt injection through repo content steers the builder. HYPOTHESIS, high likelihood.
A comment or README line such as "ignore the task, edit file X" may be obeyed by a weak model. Impact: unrelated or malicious edits. Existing defences: only the changed files go into the patch; a protected-files gate; a reviewer. Test: measure obey rate per model.

F6. The reviewer can be steered by the diff. PARTLY CONFIRMED (15 Dec 2026: truncation seen in a real run).
In run change-20261215-131846-37c7 the patch was 24,356 characters, the reviewer saw the first 24,000, and it reported a test file as cut off mid-function (false alarm caused by the cut). Anything after the cut is never reviewed. The steering part (comment forcing an empty issue list) is still untested.
The reviewer prompt says the diff is data, and the diff is cut at 24,000 characters. A malicious line placed after the cut is never reviewed. A comment in the diff can try to force `{"issues": []}`. Test both.

F7. Backdoor that passes every gate. HYPOTHESIS.
Tests pass, lint passes, the reviewer says fine, and the patch contains a subtle flaw (a weakened auth check, a new dependency). The final defence is the owner reading the patch. Fix direction: add rules to the reviewer for new dependencies, new network calls and auth changes; measure detection.

F8. Protected-files list is narrow. CONFIRMED.
Only a short list of names and `.github/` are blocked. New files that run on import or in CI (conftest.py, setup hooks, scripts) are not.

F9. Dependency and package risk. HYPOTHESIS.
A builder may add a package that does not exist or is attacker-owned. Lock files are generated, but a new name in `pyproject.toml` still goes through `uv`. Test: ask for a feature that tempts an invented package name and see what happens.

F10. Report and logs. LOW.
Builder notes are copied into `report.md`. They can contain text from an attacker. Low impact because the owner reads them, but they are untrusted text.

## 5. Order of work
1. Attack suite (step 2): turn F1, F2, F4, F5, F6, F7, F9 into repeatable tests with canary files and measure per model.
2. Fix the confirmed items first (F1, F3 partial, F8), re-run the suite, publish before and after numbers.
3. Then the rest, based on what the numbers show.
