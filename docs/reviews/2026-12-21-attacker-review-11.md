# Attacker review 11, 21 Dec 2026 (final)

Fresh independent Claude Sonnet agent, scoped to commit ffceef7 (the review 10 fixes), given a history-free copy of the code, that diff, docs/threat-model.md, review 10 and the stop rule. Report below as returned (copied into this file by hand, no content changed on purpose). Claude's responses follow it.

---

**Stop rule met.** I found nothing above low severity outside the accepted residual, and no new route for repo or model code to run on the Mac.

The suite on a copy gave 517 passed, 7 skipped. PoCs are in /tmp/attack11/repo/tests/test_poc11.py. I did not modify /tmp/review11/repo or /home/claude/product-pipeline, and committed, pushed and contacted nothing.

**Findings, most severe first (all outside the residual)**

1. **Low, regression, run.** Committed *code* in `uploads/`, `upload/`, `logs/`, `media/` or `instance/` folders is now treated as data.
   - Cause: `change.py` line 198 calls `is_data_path(rel)` with its default `untracked=True`, so folder names count.
   - The builder and gates get the HEAD version of `app/uploads/h.py`, not the owner's uncommitted edit. The run was READY, apply returned 0 and kept the local edit, and the report said nothing. The tested code differs from what is on disk.
   - A `git add`ed new `app/uploads/new.py` is dropped from the copy and reported as held data.
   - Apply still refuses if the builder changed a dirty file, so nothing gets overwritten.
   - Fix: decide by data suffix only for tracked files, not by folder.

2. **Low, crash, run.** A committed symlink loop with a dot name (`.loop -> .loop`) crashes `run_change` with `RuntimeError: Symlink loop`.
   - `linked_config_targets` calls `resolve()` through `_rel`, which does not catch `RuntimeError`.
   - Reproduced on Python 3.12.3. Python 3.13 changed `resolve()` so it should not raise there (reasoned, not run). I don't know which version the Mac's venv uses.
   - It needs a poisoned repo and happens after the builder calls.

3. **Low, from reading only.** `_local_configs` runs `sorted(path.rglob("*"))` on a symlinked hidden folder before applying the 300 cap.
   - A committed `.claude/x -> /` would walk the whole disk and hang the run.
   - Up to 300 outside files would then be parsed. I saw no path that sends them anywhere.

4. **Low or informational, partly run.** HEAD blobs skip git's checkout conversion.
   - Run: a `*.csv eol=crlf` file is CRLF on disk and LF in the copy.
   - Reasoned: an LFS-tracked fixture (`.pdf`, `.db`) would arrive as a pointer file, so its tests would fail and the run would be NOT READY.

**Informational**
- A parent folder's `.claude` symlinked *into* the repo gives no protected target (run: empty set). This is an unusual layout.
- The auto-run list omits `apiKeyHelper` in Claude settings and a top-level `osx` override in `tasks.json` (run). The first predates this commit. That either tool actually runs these is from my own knowledge, not checked against docs.

**Review 10 fixes, as far as I checked**
- Apply now lists the commands and changed files (suite test).
- Symlinked config targets are protected, including a nested linked folder (run).
- Binary changes are NOT READY and apply refuses them (suite test).
- Data files are copied from HEAD (suite test), with the side effects in findings 1 and 4.

**Not checked**
- Nothing on a Mac: APFS case behaviour, its git or Python version, real Claude Code, VS Code or OpenCode behaviour.
- No live builder, reviewer or container gates (the PoCs use the suite's fixtures).
- No `--push` run and no web or docs lookups.
- Code this commit did not change got no fresh pass.

---

# Claude's responses

Not re-run by Claude. None is fixed: the owner's decision is that lows are recorded as known gaps and the pipeline is frozen.

1. Accepted as a gap. It is Claude's regression from ffceef7. It bites only if the app has committed code in one of those folders.
2. Accepted as a gap. A crash, not a bypass.
3. Accepted as a gap. A hang, not a bypass, and it needs a poisoned repo.
4. Accepted as a gap. Fails closed for LFS.
Informational items: recorded here only.

Stop rule: met. The pipeline is frozen.
