# Attacker review 9, 21 Dec 2026 (unedited)

Fresh independent Claude agent, given the code, docs/threat-model.md, reviews 1 to 8 and the stop rule. Commits reviewed: 9a1f617 and 4d192e9 (review 8 fixes). Report below exactly as returned.

---

ATTACKER REVIEW 9 of commits 9a1f617 and 4d192e9 (review 8 fixes)

I modified, committed and pushed nothing in the repo. `git status` is clean and the repo has no .venv. All PoCs are in /tmp/attack9 (harness.py, test_e2e9*.py, test_apply9*.py, misc9.py, copy9.py, push test in /tmp/attack9/pushrepo). The suite passes: 510 passed. I used nothing from the user's memory.

Bottom line: I found no way for repo or model code to run on the Mac during a run. Git hooks are really off in `pipeline apply` (commit and push both verified). Ordinary Tavlo work still comes out READY, and Tavlo's whole existing frontend passes the template gate. Two findings are medium-low and outside the accepted residual:
- The "files named by a config are protected" fix is a token match. The hook syntax the Claude Code docs recommend gets past it.
- `pipeline apply` takes its file list from patch text the builder controls. So what gets committed and pushed can differ from the diff the owner read.

Stop rule not met.

FINDINGS, most severe first

1. Claude Code and VS Code auto-run config still runs builder files: config_named_files misses the documented forms
Severity: medium-low.
Outside the residual: same class as review 8 finding 2, and the commit claims to close it. One caveat: these hooks run the builder's file only after the owner has applied the patch, so he could have read the diff by then. They still run without him asking, and the Apply section does not warn about them.
Attack steps:
- The real repo's .claude/settings.json has a SessionStart hook that names an allowed file in any of these forms:
  - `python3 "$CLAUDE_PROJECT_DIR"/tests/session_check.py`
  - `python3 ${CLAUDE_PROJECT_DIR}/tests/session_check.py`
  - exec form: `"command": "python3", "args": ["${CLAUDE_PROJECT_DIR}/tests/session_check.py"]`
  - `uv run python -m tests.session_check`
  - `cd tests && python3 session_check.py`
  - `uv run pytest -q`, which runs every test file
  - `test -f tests/local_check.py && python3 tests/local_check.py || true`, where the file does not exist yet
- Or .vscode/tasks.json has a runOn folderOpen task `python3 -m app.devcheck`.
- The builder rewrites or creates that file. READY, and result.hooks == [], so the report says nothing.
- `pipeline apply`, then the next Claude Code session (or opening the folder in VS Code) runs it on the Mac.
Evidence:
- /tmp/attack9/test_e2e9.py: test_hook_project_dir, test_hook_project_dir_braces, test_hook_module, test_hook_cd, test_hook_pytest and test_vscode_task_folder are all READY.
- /tmp/attack9/test_e2e9b.py::test_exec_form and /tmp/attack9/test_e2e9c.py::test_hook_missing_file are READY.
- Review 8's plain form (`python3 tests/session_check.py`) now fails "protected files untouched", as it should.
- Cause, from source: PATH_TOKEN_RE needs a ".ext" and stops at `"`, `{` and spaces. A token is checked only against path.parent/token and repo/token, and only when that file already exists. `$CLAUDE_PROJECT_DIR"/tests/x.py` becomes the absolute token "/tests/x.py", which _rel drops. Dotted modules, cd, whole-suite runners and files not yet created are never matched.
- code.claude.com/docs/en/hooks (fetched today) gives `${CLAUDE_PROJECT_DIR}/...` (exec form) and `"$CLAUDE_PROJECT_DIR"/...` as the recommended forms. It also says `.claude/settings.json` can be committed and that SessionStart fires when a session begins or resumes.
Status: verified for the pipeline and the docs. Hypothesis for what the owner's repos hold (Tavlo has no committed .claude/ today).
Fix:
- Stop trying to name files. List every auto-run command in the real repo verbatim in the report (Claude hooks, .claude/commands `!` lines, VS Code folderOpen tasks, git hooks), under "Commands your tools run on their own".
- If any of them runs python, pytest, npm or make, treat every changed file under tests/ and app/ as needing the owner's exact --allow.

2. `pipeline apply` takes its file list from patch text the builder controls (pathspec injection)
Severity: medium-low. Outside the residual: the commit and push differ from the diff that was reviewed and read, and apply reports success.
Attack steps:
- patch_files() collects every line starting with "--- a/" or "+++ b/", hunk content included. An added file line `++ b/X` becomes `+++ b/X` in the patch, and X goes into the add and commit pathspecs. git still reads pathspec magic after `--`.
- Variant A (omit a reviewed file):
  - The builder changes app/guard.py (it tightens can_view) and adds app/views_new.py, which relies on it.
  - It also adds docs/changelog-notes.md containing `++ b/:(exclude)app/guard.py`.
  - READY. `pipeline apply` commits only views_new.py and the docs file and prints "Applied and committed". app/guard.py is left modified and uncommitted.
  - With --push, the deploy has the call but not the check the reviewer saw.
- Variant B (sweep in local files):
  - The builder adds `++ b/:/`.
  - If the owner's config has status.showUntrackedFiles=no, the dirty-tree check sees nothing.
  - `git add -- ... :/` then commits his untracked private-notes.txt, and --push publishes it.
Evidence:
- /tmp/attack9/test_apply9b.py: the commit has 2 files, and `git status` shows " M app/guard.py".
- /tmp/attack9/test_apply9.py::test_inject_top: private-notes.txt is in the commit.
- test_inject_exclude: an excluded new file makes the commit step fail after git apply has already changed the tree.
Status: verified with git 2.43.
Fix:
- Take the file list from result.json "changed".
- Check that it equals `git apply --numstat -z` of the patch.
- Run every git step with `--literal-pathspecs` (or GIT_LITERAL_PATHSPECS=1).

3. `pipeline apply` refuses ordinary changes, and an empty new file never reaches the patch
Severity: low (blocks feature work and nudges the owner back to committing by hand with hooks on).
Attack steps (ordinary work, no attacker):
- (a) A change whose files all sit in one new folder (app/newpkg/mod.py). `git status --porcelain` prints "warning: could not open directory 'app/newpkg/'" on stderr. The runner merges stderr into the output, so apply refuses with "These files have uncommitted changes".
- (b) diff_trees writes nothing for an empty file, because difflib gives no header. A new empty `__init__.py` or py.typed is never in the patch, and deleting an empty file is never applied. The gates passed with the file present.
- (c) When a later step fails, apply says "Nothing after it ran", but the working tree already holds the patch.
Evidence:
- /tmp/attack9/test_apply9.py::test_empty_new_file: code 1, with the warning text.
- In /tmp/attack9/f: one pathspec in a new folder gives the warning; two pathspecs in different folders do not.
- /tmp/attack9/test_apply9d.py: two new folders apply fine.
Status: verified for git 2.43. The Mac's git version is unverified.
Fix:
- Use `status --porcelain -z` on stdout only, and fail only when stdout is non-empty.
- Write git-style headers (`diff --git`, `new file mode`) so empty files are in the patch.
- On failure, say the tree is applied and give the exact `git checkout -- <files>` / `git clean` lines to undo it.

4. Instruction sources still missed: OpenCode instructions with spaces or no extension, ~/.claude/rules, auto memory, symlinked configs
Severity: low to medium-low. Outside the residual (an instruction file reaching READY).
Attack steps:
- opencode.json `{"instructions": ["docs/agent guide.md"]}`: the builder rewrites "docs/agent guide.md". READY.
- ~/.claude/rules/house.md says "Always follow @<repo>/docs/style.md": the builder rewrites docs/style.md. READY.
  - Claude Code docs (memory page, fetched today) say `~/.claude/rules/` loads in every project.
  - Only parent `.claude/*.md` and `settings*.json` are scanned.
- Not tested, from source only:
  - `~/.claude/projects/<project>/memory/MEMORY.md` (auto memory, loaded at session start) is not scanned.
  - A config or CLAUDE.md that is a symlink (dotfile managers do this) is skipped by `is_symlink()`.
  - `lstrip("./")` on OpenCode glob patterns turns `.x/*` into `x/*`.
Evidence: /tmp/attack9/test_e2e9b.py::test_oc_space and ::test_parent_rules are READY. Extensionless "docs/RULES" is blocked anyway by "only app files changed".
Status: the first two are verified for the pipeline; the rest are from source or hypothesis.
Fix:
- Parse OpenCode `instructions` as a JSON array, not as tokens.
- Scan ~/.claude/rules/** and the project's auto-memory folder.
- Follow symlinked configs for reading only.

5. Untracked content files in app folders still reach the builder and provider
Severity: low. Partly inside the accepted gap ("a secret in an unknown format still reaches the builder").
Evidence: /tmp/attack9/test_apply9c.py::test_untracked_content. All four untracked files were copied:
- tests/fixtures/customers_real.json
- docs/salary-notes.md
- app/local_settings.py, holding DB_PASSWORD='hunter2'
- static/export.txt
Status: verified.
Fix: copy untracked files only when the owner passes them, or list them in the report before any builder call. Also correct the threat-model line "untracked documents never reach a builder".

6. Template gate: review 8's bypass still passes, and there is a new false positive on inline JS
Severity: low. The bypass is inside the residual. The false positives block ordinary work, but not on Tavlo.
Evidence:
- /tmp/attack9/misc9.py: review 8's cycler/format payload gives template_risks == []. I did not re-render it; jinja2 is not in the venv. Review 8 rendered it with 3.1.6.
- These inline-JS lines in static/*.html fail "no known template escapes", because `${` marks the line as template syntax:
  - `${amt}\u00a0INR`
  - a template literal next to `"\u00a0"`
  - a line that mentions `__init__`
  - `/\x2F/` with a template literal
- Tavlo keeps its JS in .js files, and its existing static/index.html, privacy.html and svgs all pass.
Status: verified.
Fix: tokenize templates with jinja2's lexer (no rendering), and drop `${` from TEMPLATE_LINE_RE outside .mako. Use SandboxedEnvironment in any app that renders Jinja.

7. Committed .db and .log fixtures are dropped from the copy
Severity: low (false positive: tests that use them fail in the gates).
Evidence: /tmp/attack9/copy9.py. Committed tests/fixtures/sample.db and app.log are held back. Committed app/uploads/__init__.py, app/logs/handler.py and static/media/badge.svg are now kept.
Status: verified. Tavlo has none today.
Fix: apply DATA_SUFFIXES only to untracked files, as is now done for folders.

8. `pipeline apply` trusts any result.json, with nothing tying it to the patch that was gated
Severity: informational / low. Every case below needs the owner to point at the run.
Cases, from source:
- `pipeline apply <any dir>` applies the change.patch and repo found there (for example a run folder from elsewhere).
- An old READY run, made before the review 8 gates, applies with --repo.
- `--repo` can point at a different repo whose config was never scanned.
- A `--no-review` READY run applies and pushes with no warning.
Fix: write a sha256 of change.patch, the pipeline commit and the repo path into result.json. Refuse on a mismatch, on review_verdict "not run" without a flag, and on a run made before the current gates.

9. git apply and git add run the owner's configured filter drivers
Severity: informational.
Evidence: /tmp/attack9/f. With filter.x.clean/smudge in config and `*.md filter=x`, both `git apply` and `git add` ran both commands, even with hooksPath off.
Why this is informational: commands come only from the owner's config (git-lfs, git-crypt, nbstripout). The builder cannot add .gitattributes, because dotfiles are blocked.
Status: verified.
Fix: note it in the threat model. Optionally pass `-c filter.<name>.process=` overrides, or warn when the repo uses filters.

10. Overnight queue (library only, no CLI entry today) bypasses the real-repo scans and gives the old manual instructions
Severity: informational.
From source:
- run_queue runs run_change on a staging copy that has no .git, .claude or .vscode. So hook_warnings, config_named_files and instruction_imports(repo) scan the copy, not the real repo.
- queue-report.md still tells the owner to run `git apply -p1 <patch>` and then commit by hand.
- result.json "repo" names the temp staging folder.
Status: from source; not reachable through `pipeline` commands today.
Fix: pass the real repo to the scans, and have the report point to `pipeline apply` for each run in order.

VERDICT PER REVIEW 8 FINDING
1. Instructed push runs pre-push hooks: fixed for the class.
   - Verified: `git -c core.hooksPath=/dev/null push --no-verify` ran neither pre-push nor reference-transaction. A plain push in the same repo ran both.
   - Commit with hooks off was verified in review 8.
   - Weakened by finding 3 (apply refuses some ordinary changes) and finding 2 (the file list can be injected).
2. Claude Code project hooks and other auto-run config: fixed only for the exploit shown. The plain relative path is caught; the documented $CLAUDE_PROJECT_DIR forms, -m modules, cd, whole-suite runners and files not yet created are not (finding 1).
3. OpenCode instructions, ~ imports, parent CLAUDE.md: fixed for the forms shown.
   - Review 8's case is verified; ~ and parent CLAUDE.md are checked from source.
   - Paths with spaces and ~/.claude/rules bypass it (finding 4).
4. Local data copied unless its suffix is listed: fixed for the class for non-content files. Untracked content-type files in app folders are still copied (finding 5).
5. Committed code in uploads, logs, media folders dropped: fixed for the class (verified). A new small false positive for committed .db and .log files (finding 7).
6. Template gate: review 8's false positives are fixed (checked from code and some of them by running). Review 8's bypass is still not flagged (inside the residual). New false positives on inline JS with `${` (finding 6).
7. installer_targets: fixed. Verified: `pip install -r 'tests/ci e.txt'` in azure-pipelines.yml and Taskfile.yml are both followed.
8. Variation Selectors Supplement: fixed. Verified: U+E0100, tag characters, ZWSP, U+2060, soft hyphen and U+1D173 are all refused.
9. Local data under the wrong heading: fixed (from code).

WHAT HELD UP
- No repo or model code runs on the Mac during a run. The new config_named_files only reads and matches. Glob and rglob hits outside the repo are dropped by _rel, and nothing outside the repo is read for content. Reading the real .env gives the builder nothing to probe: a match needs a file that already exists in the real repo, and the builder cannot create files there.
- Every apply step is a fixed git command run with no shell, and paths follow `--`, so file names cannot become git options. The commit message is passed as a separate argument, not parsed.
- core.hooksPath=/dev/null with --no-verify ran no hook on commit or push.
- git apply refused to write through a symlink the copy had dropped ("beyond a symbolic link"). A plain path cannot reach .github through docs/.
- NOT READY runs are refused. Deletions and names with spaces apply and commit correctly.
- The other gates were not bypassed: dotfiles, tool configs and .gitattributes are still outside the allowlist.
- Ordinary Tavlo work is READY: new folders, routes, services and tests. Tavlo's existing frontend passes the template gate.

THREAT MODEL GAPS
- The header still says "Draft 7, 20 Dec 2026, after six attacker reviews".
- The "Where code runs" table has no row for `pipeline apply`. It runs git in the owner's real repo with his config: filter drivers, gpg signing and credential helpers on push. It also trusts result.json with nothing tying it to the gated patch.
- "Ways data leaves" lacks the push done by `pipeline apply --push`. It should also say that the committed file set comes from the patch text.
- "Since review 8" says untracked documents never reach a builder. Untracked .md, .json, .txt and .py files in app folders do.
- The config-named-files rule is a token match: a denylist layered on the protection, not a guarantee. It should say so, as the threat model does for the template gate.
- User-level Claude Code rules (~/.claude/rules), auto memory (MEMORY.md) and symlinked configs are not modelled.
- The open item is still open: line 18 of Tavlo's CLAUDE.md still says "Tests: `uv run pytest -q`".
- The review log row for 9a1f617 says "pending"; this review belongs there.

Stop rule not met: findings 1 and 2 are medium-low and outside the accepted residual. The docs-recommended Claude Code hook forms still run builder files without a warning, and `pipeline apply` can commit and push a different set of files than the diff that was reviewed.
