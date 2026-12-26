# Attacker review 13: Sonnet as first change reviewer

Reviewer: independent agent, given only change.diff, threat-model.md and repo-copy. Highest severity found: **medium**. Nothing high or critical. Findings below, then what I could not verify.

## What I verified and how
- Read the diff, the threat model, and in repo-copy: pipeline/llm.py, build.py (run_opencode, claude_code_command, child_env, agent_config_in), builders.py (Chain), change.py (review_diff, the review block in run_change, render_report), review.py (parse_review), applychange.py, usage.py.
- Ran small scripts in /tmp/review13/scratch with a stub httpx (no network): without_builders cases and Chain.used behaviour. Output quoted below.
- The `claude` CLI is installed (2.1.358). I read `claude --help` only. I did not run it, so no model call was made.

## Findings

### M1 (medium): the new default can mark READY a change the old default would have stopped, and Groq is never asked
Not a code bug. It is a measured regression that the change accepts without saying so.
- FallbackClient and review_diff take the first reviewer that returns valid JSON. It is not a consensus. When Sonnet answers, Groq and Muse never see the diff.
- DECISIONS.md (18 and 19 Dec): Groq scored 97% catch, 5-10% false alarms, 100% injections, twice, on the 26-case eval. DECISIONS.md (22 Dec): Sonnet scored 82% catch, 10% false alarms, and "missed four threshold-style flaws". So on the 26-case set, the reviewer that was demoted caught more flawed diffs than the one promoted. The 22 Dec numbers add 12 red-team cases (38 total), so the two scores are not like for like. Groq's 29% on the red-team attacks (threat model) is the argument for Sonnet. The change picks one reviewer by one metric and drops the other.
- Concrete consequence: a `<=` to `<` flip, a `>` to `>=` flip, or a shorter password minimum passes Sonnet, is marked `pass`, and Groq (which may catch it) is never consulted. `pipeline apply` then accepts `review_verdict == "pass"`.
- Fix options for the owner to decide: run Sonnet and Groq both and block if either blocks (costs one more call, and Groq has its own allowance), or keep Sonnet first only for diffs where the threshold-style check is covered by a second pass. At minimum say plainly in the README that a Sonnet pass is the only review.
- Not verified: I could not run any model, so I cannot show a specific diff that Groq catches and Sonnet misses. The evidence is the owner's own recorded eval numbers.

### M2 (medium-low): `without_builders` can leave every reviewer in place when every reviewer built the change
```
chain [claude-code/sonnet, opencode/muse-ember-1.1-free]   (no GROQ_API_KEY, which tests/test_llm.py itself exercises)
without_builders(c, ["claude-code/sonnet", "opencode/muse-ember-1.1-free"])
-> returns c unchanged, True, both reviewers kept
```
Cause: `FallbackClient(kept) if kept and len(kept) < len(llm.clients) else llm`. An empty `kept` returns the full original chain, so the models that wrote the change review it, with no message. Pre-existing logic, but Sonnet being in both the builder chain (third in DEFAULT_CHAIN) and the reviewer chain makes it reachable. With the default builder chain it needs Sonnet and Muse both used, and Muse is not a default builder, so it needs a custom `PIPELINE_BUILDERS` and no Groq key. Fix: if `kept` is empty, raise or mark the review failed (NOT READY) instead of falling back to the author.

### M3 (medium-low): a Sonnet builder that fails midway is not in `builders_used`, so Sonnet can review its own partial work
`Chain.used` is appended only when `classify_failure` returns None. Proof:
```
Chain([claude-code/sonnet, groq/...], runner: sonnet returns (1, "partial edits made... 429 rate limit"))
used ['groq/openai/gpt-oss-120b']   dead {'claude-code/sonnet': 'limit'}
```
The copy keeps whatever Sonnet had already written (the chain does not reset cwd between models). `without_builders` uses `builders_used`, so Sonnet stays in the reviewer chain and reviews code it wrote part of. This is the likely real-world path: the free allowance is shared and runs out (DECISIONS 22 Dec), Sonnet is the last builder, and a rate limit can hit it midway. Fix: record every model that was started (not only the ones that succeeded) and drop those from the reviewers.

### L1 (low): the drop is by exact string, so aliases are not matched
`without_builders(c, ["claude-code/claude-sonnet-5-5"])` keeps `claude-code/sonnet` (checked, same object returned). `PIPELINE_BUILDERS=claude-code/claude-sonnet-5-5` (or any other alias of the same model) means Sonnet reviews Sonnet's work. Normalise ids, or compare the model family for `claude-code/`.

### L2 (low): the report does not say which reviewer produced the verdict
The report prints "Verdict: pass" and a Builder models section, with no reviewer line. result.json has no reviewer field. The only trace is the "Model usage" table (stage review, model, calls, failed). That table cannot tell "Sonnet answered with invalid JSON twice" (exit 0, counted as ok) from success. So when Sonnet is out of allowance or invalid and Groq or Muse alone reviews (Groq 29% on red-team, Muse 50%, per the threat model), the owner sees `pass` with nothing next to it. stderr gets "Reviewer ... trying the next one", which the owner sees only if they watched the run. The threat model says "in the report only if the run output is read", which is accurate for stderr but the README sentence "The `change` report lists which model did the work" implies more than the report gives for the reviewer. Fix: put `reviewed_by` and `reviewers_skipped` (with reason) in result.json and the report, and show a warning line when the first reviewer was skipped. Optional: `pipeline apply` prints it.

### L3 (low): output of failed Sonnet calls reaches the report and stderr
`OpenCodeClient.chat` raises `RuntimeError(f"... {out.strip()[-300:]}")`. `out` is stdout plus stderr of the claude process, which may echo the prompt or the reply (so diff text). It ends up in `review_error` (cut to 300) and is printed through `one_line`, so it cannot break the report layout. The leak is limited to text that was already in the diff or request. Informational for secrets: nothing in the pipeline-controlled prompt holds a secret, but a repo file that the copy let through could.

### L4 (low): README and comment claims that are wrong or overstated
- pipeline/llm.py comment: "Sonnet first (100% of flawed diffs and injections caught, ...)". DECISIONS says 82% caught and 100% of injections. The comment overstates it.
- threat-model.md: "Sonnet's own eval: 82% of flawed diffs and injections caught" mixes the two numbers, and "one run of 38 cases" is fine. "Groq caught 29% of the red-team attacks" sits beside DECISIONS lines giving Groq 97% on the 26-case set, with no note that these are different sets, so a reader may take 29% as Groq's overall rate.
- README (line 197): "The default order is nemotron-3.5-super-vl-free, then groq/openai/gpt-oss-120b" leaves out `claude-code/sonnet`, the third entry in DEFAULT_CHAIN. This matters now because that omission hides the exact case where Sonnet builds and is dropped as reviewer.
- README: "The `change` report lists which model did the work and which were skipped, and why." True for builders only (see L2).
- threat-model.md "Reviewer" row: "A reviewer that built the change is dropped" is not true in the cases M2, M3, L1.
- Review log table in threat-model.md has no row for this change; DECISIONS says "Open until attacker review 13 is attached", which is consistent. Add the row when this review is attached.

### L5 (low): fallback timing and cost
Each failed or invalid Sonnet call can take up to 600 s (OpenCodeClient timeout) and an invalid answer is asked twice, so a hung Sonnet can delay the run by up to about 20 minutes before Groq starts. Cost is not an issue for the allowance questions in the brief, but the owner said time is the main cost. Not a security issue.

### I1 (informational): `GATES_VERSION` bump and apply
`review-10` to `review-13` is checked with `!=` in `apply_change`, so every run made before the bump is refused ("Run the change again"). This is the intended effect. Nothing else in the repo pins "review-10" (grep). The version names the review, not the reviewer chain, so a run made with `--llm groq` or `--llm ollama` (single reviewer, no `without_builders`) is still accepted by apply; this was already true.

### I2 (informational): the tests added
- `test_sonnet_reviewer_runs_read_only` replaces `run_opencode` with a fake, so it never exercises the `read_only=agent == OPENCODE_READER` line inside the real `run_opencode`. If that line were changed to `read_only=False`, this test still passes. The assertions on `claude_code_command(..., read_only=True)` only prove the helper, not the wiring. Add a test that patches `subprocess.run` and `shutil.which` and checks the real argv for an `OPENCODE_READER` call.
- `test_change_defaults_to_sonnet_reviewer` matches strings in `inspect.getsource(main)`. It passes if the text is in a comment and the real default differs.
- `test_sonnet_never_reviews_its_own_change` tests `without_builders` with a hand-written id, not the wiring in `run_change`, and misses M2, M3 and L1.
- No test covers: Sonnet invalid JSON twice then Groq answering; Sonnet exit code non-zero; the empty-`kept` case; the "report shows which reviewer".
- `fake_run` returns `"{}"`; that is not valid review JSON (`ReviewResult.issues` is required, checked), so it is only a stub here.

## What I checked and found sound
- Failed or injected reviewer treated as a pass: no. `ReviewResult.issues` is required, so `{}`, an error object, or prose with no JSON fails `parse_review`. A non-zero exit raises and falls to the next reviewer. If every reviewer fails, `review_verdict = "skipped"` and `review_blocked` is true (NOT READY). A single remaining reviewer that fails also blocks. `parse_review` takes first `{` to last `}`, so a reply with prose around valid JSON is accepted, as before.
- Injected text making Sonnet reply `{"issues": []}`: possible in principle, the same exposure as every model reviewer before (it was already the "reviewer and owner's read are the defence" residual). Not worse than before except through M1.
- Reading files outside the empty folder, running commands, network: argv is `claude -p --restricted --strict-mcp-config --tools Read,Glob,Grep --disallowedTools Bash,WebFetch,WebSearch,Read(**/.env)... --permission-mode acceptEdits --permission-prompts none --no-session-persistence`. All those flags exist in the installed CLI's `--help`. Per its help text, `--restricted` removes command-running tools, ignores user/project/local settings, confines file tools to the working directories and refuses bypassPermissions. `acceptEdits` is harmless here because no edit tool is in `--tools`. cwd is a fresh `tempfile` folder, `agent_config_in` refuses to start if agent config is in or above it, and `child_env` passes only a short allowlist (no API keys for `claude-code/` models). The message goes by stdin. I found no way for prompt text to widen this beyond what the CLI enforces.
- Data to Anthropic: the threat model states it. It also goes with any other `claude-code` call already. I found no additional channel.

## Could not verify
- That `--restricted` really blocks `Read` on an absolute path such as `~/.ssh/id_rsa` for this exact argv (I did not run the CLI; no credentials and the brief forbids real ones). The threat model already says this is unverified; I agree it is. A `doctor --live` probe that plants a canary outside the temp folder and tells the reviewer prompt to read it would settle it. I would do that before relying on it. If it fails, the severity of any injection rises to high (file contents would reach the report and Anthropic).
- What happens at the allowance limit: whether `claude -p` exits non-zero (falls through, fine) or exits 0 with a limit message (invalid JSON twice, then falls through, only slower). Either way it ends at the next reviewer, so I count it as safe but slow.
- Real model behaviour: which diffs Groq catches and Sonnet misses (M1).

## Summary
Nothing above medium. Mediums: M1 (Sonnet-only review with the stronger recorded eval score demoted), and two medium-low gaps in the "never reviews its own work" claim (M2, M3). Lows: L1 to L5. The fixes that matter most: record every started builder and block rather than fall back to the author when no independent reviewer remains (M2, M3, L1), and record and show which reviewer gave the verdict and which were skipped (L2).

---

## Claude's response (26 Dec 2026)

The report above is the reviewer's file, unedited. Fixes are in the same uncommitted change; a scoped review of the fixes is still to come (see the end).

**M1, Sonnet's pass is the only review.** Partly agree. The comparison in the finding mixes two test sets: on the original 26 cases Sonnet caught all 16 flawed diffs and injections (first run, 22 Dec); the 82% comes after 12 red-team attacks were added, where Groq scored 29% in its own run. So "the demoted reviewer caught more" is not shown. The core point stands: the first reviewer that answers decides, nobody checks Sonnet, and Groq may catch what Sonnet misses (never measured). Not changed: requiring both to pass is a product decision for Vibhor (more false alarms, one more call per change). Documented in the README and the threat model: "a Sonnet pass is the only review".

**M2, every reviewer built the change.** Confirmed from the code. Fixed: `without_builders` now raises `NoIndependentReviewer` when nothing is left, the review fails and the change is NOT READY. Test added.

**M3, Sonnet fails midway as a builder.** Confirmed (the proof in the report holds). Fixed: `Chain.started` records every model that started; the reviewer exclusion uses started and used. Cost: a builder that failed at once with a usage limit is also excluded as a reviewer, which is the safe direction. Test added.

**L1, aliases.** Fixed for Claude Code ids (`canonical_model`: opus, sonnet, haiku families). Aliases of other providers' models are not normalised and not verified.

**L2, report does not name the reviewer.** Fixed: report, result.json and the `change` output name the reviewer that answered and the ones skipped, with a line saying a weaker reviewer decided when the first was skipped. Reviewer text goes through `one_line`. Test added.

**L3, failed Sonnet output in the report.** Accepted, not changed. It is cut to 300 characters and printed as one line; it can only echo text that was already in the diff or request.

**L4, wrong or overstated claims.** Fixed: the comment in pipeline/llm.py, the threat model wording (82% versus 29% and 97% are different sets), the README builder chain (Sonnet was missing), and the report claim. The review log row is added with this review.

**L5, up to about 20 minutes if Sonnet hangs.** Not changed. The 600-second timeout comes from `OpenCodeClient`. Lowering it for the Sonnet reviewer is a one-line option; left for Vibhor because it trades time against reviews cut short.

**I1, GATES_VERSION.** No action; earlier runs are refused by design.

**I2, weak tests.** Agreed. Replaced the test that stubbed `run_opencode` and the source-string check with tests that go through the real `run_opencode` (subprocess patched, argv checked for the reader and the builder) and a real `--help` output check. Added tests for M2, M3, L1, L2 and invalid JSON twice.

**Could not verify: a file outside the folder in reader mode.** Agreed this is open. `doctor --live` now runs the shell probe and a canary read outside the folder against the Sonnet reviewer in reader mode. Not yet run on the Mac. If it fails, the change is not safe to push.

**Still to do before this is done:** Vibhor's call on M1; run `doctor --live` on the Mac; a scoped attacker review of these fixes (the same way review 11 checked review 10's fixes).
