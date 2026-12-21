# Attacker review 12, 21 Dec 2026 (unedited)

Fresh independent Claude Sonnet agent, scoped to the Claude builder's env deny rules. Report below as returned (copied into this file by hand, no content changed on purpose). Claude's responses follow it.

---

**Verdict: I found nothing above low. The fix works for every name it lists.**

**Method (verified):** I ran the real Claude Code CLI 2.1.353 on Linux with the exact `claude_code_command` argv against a local scripted stub of the API. No model was involved; HOME was throwaway and the key fake. I also ran a copy of the repo's tests: 518 passed, 7 skipped.

**What holds (verified)**
- The comma-joined `--disallowedTools` string parses, and Bash and the web tools are absent from the tool list.
- All listed names are refused at the root and nested, for Read, Edit and Write, including creating new files.
- Grep over the folder and Grep with `glob: ".env*"` return nothing from denied files. Grep with a denied file as `path` is refused. Glob does not list them.
- Matching ignores letter case (`.ENV`, `UP.ENV`, `.Env.Production`).
- A symlink `link.txt -> .env` is refused.
- `.env.example` can still be read, edited and created.
- Reader mode also refused Grep on `.env`.

**Findings**

1. **Low (verified): the rules are narrower than `is_secret_file`, and narrower than the OpenCode `.env*` rules.** These stayed readable by Read and Grep:
   - `.env.bak`, `.env.qa`, `.env-prod`, `.env.local.bak`, `.envrc.local`
   - `env.local` (`is_secret_file` misses this one too)
   - `.npmrc` and `secrets.json`, which are not env files
   - `.env.sample`, a template, which is fine

   **Reach (reasoned from code):** change runs are not exposed, because `copy_repo` drops every `.env*` and `*.env` name except `.example`, `.sample` and `.template`. The exposure is `pipeline fix` (`fix.py` copies the build folder, filtering only `.git` and pycache). It needs you to have put a real secret under one of those names in a build folder, with Claude as the last-resort builder.

   **Possible fix (verified in the same harness):** `Read(.env*),Read(*.env),Read(!.env.example),Read(!.env.sample),Read(!.env.template)`. This closes every `.env*` leftover above, and `.env.example` stays editable. Names like `.env.prod.example` would become blocked unless another carve-out is added (not tested). `.env.template` was not tested either.

2. **Low, process (verified from the diff): `docs/threat-model.md` and its review log are not updated.** `CLAUDE.md` rule 13 requires both in the same change. The model currently says the builder has "no `.env`". It should say that for Claude Code this is a list of names.

3. **Info (verified): the new test only checks the argv strings.** `doctor --live` is what proves behaviour, and it probes only a root `.env`.

4. **Info (reasoned): possible side effects.**
   - The builder can no longer create the listed names, such as a new `.env.test` or `.env.development`, or a `sample.env` template. `copy_repo` already drops those from the builder copy, so this also stops it overwriting your real ones.
   - A folder named `.env` or `*.env` would be blocked entirely.

**Outside this diff (reasoned, low):** `fix.py`'s `copytree` follows symlinks, so a link in a build folder would copy its target into the builder's folder, where the deny rules see an ordinary file.

**Not verified:** behaviour on macOS or APFS, the Claude Code version on the Mac (rerun `doctor --live` there), and anything with a real model.

Nothing was edited in `/tmp/review12/repo` or `/home/claude`. Harness files are in `/tmp/attack12/`.

Source: https://code.claude.com/docs/en/permissions

---

# Claude's responses

Not re-run by Claude.

1. Accepted as a known gap: low, and change runs do not copy those files.
2. Accepted and done in this change.
3. Accepted. The owner's `doctor --live` is the proof on the Mac; not yet run.
4. Accepted as intended.
fix.py symlinks: recorded as a known gap.
