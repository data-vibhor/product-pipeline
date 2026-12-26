# Attacker review of the Sonnet-first reviewer change

Nothing above medium. Findings are rated by what I proved; "unverified" means I could not run it here.

## What I checked and could verify
- Read change.diff, the threat model and the code in repo-copy. Experiments ran only in /tmp/review14/scratch, with a stub `httpx` because there is no network. Scripts: /tmp/review14/scratch/exp1.py and the inline doctor probe script described below.
- tests/test_attack_review_13_fixes.py passes (and the new tests in test_llm.py). Eight tests in test_doctor.py and others fail only because of my httpx stub, not because of the change.
- The installed `claude` is 2.1.358. Its `--help` lists every flag used in `claude_code_command`: `--restricted`, `--strict-mcp-config`, `--tools`, `--disallowedTools`, `--permission-mode acceptEdits`, `--permission-prompts none`, `--no-session-persistence`, `--output-format text`, `--model`. The `--restricted` help text says it removes the code-running tools, ignores user, project and local settings files, and confines file tools to the working directories.
- I did not run the CLI, so I could not verify that the confinement actually holds.

## Traced: the chain cannot be emptied into a pass (item 2) 
Path: `run_change` -> `without_builders` raises `NoIndependentReviewer` when every reviewer started a build. It is inside the `try` around the review, and `except Exception` sets `review_verdict="skipped"` and `review_error`. Then `review_failed = llm is not None and bool(patch) and not stopped and verdict == "skipped"` is True, so `review_blocked` is True and `ready` is False.
Proof (exp1.py, E2): builders = Sonnet, Groq and Muse, the first two fail with 429 and Muse builds. Result: `blocked=True ready=False verdict=skipped err="every reviewer also worked on this change..."`, no reviewer called.
E4 (Sonnet starts, writes a file, returns 429, then Nemotron builds): Sonnet is dropped, as intended. `started` is recorded before the call.
No path I found turns a swallowed exception into a pass. The only way `review_failed` is False with a non-empty patch is `stopped`, and that adds a failing gate.

## Findings

### M1 (medium): the weaker-reviewer downgrade is silent in the most likely case
`reviewers_skipped` and the "Reviewer skipped ... A weaker reviewer decided this verdict." line come only from `review_diff`'s trace, which sees only reviewers that were tried and failed. Reviewers removed by `without_builders` are never recorded.
Proof (E1): builders=["claude-code/sonnet"] (the last-resort builder, used whenever the free builders are blocked). Result: `ready=True reviewed_by=groq/openai/gpt-oss-120b skipped={}`. If Groq also started a build, Muse alone reviews (50% catch rate on the red-team set per the threat model's own numbers). The report says "Reviewed by: ..." and nothing else.
The README ("which reviewers were skipped") and the threat model ("the ones skipped") are therefore overstated. The owner's rule "the first reviewer that answers decides" stays true, but nothing tells him it was a weaker one. `pipeline apply` does not look at `reviewed_by` either.
Fix idea: add dropped reviewers to the skipped map ("worked on this change") and print the weaker-reviewer line for them.

### M2 (medium-low, owner-configured): "aliases of the same model included" is overstated
`canonical_model` only normalises case and whitespace, and for `claude-code/` ids it maps any id containing opus, sonnet or haiku to the family. Proof with `without_builders` and a Sonnet reviewer, builders listed as:
- `claude-code/opusplan`: canonical becomes `claude-code/opus`, Sonnet stays a reviewer. From my recall of the Claude Code docs, opusplan uses Opus only in plan mode and Sonnet otherwise, so Sonnet would do the editing here. Unverified in this sandbox.
- `claude-code/default`, `claude-code/best`: not mapped to any family. `default` can be Sonnet depending on the plan (unverified).
- `anthropic/claude-sonnet-5-5` and `opencode/claude-sonnet-...` (OpenCode provider ids for the same model) are not mapped, so Sonnet still reviews.
- `opencode/muse-ember-1.1-free/` (trailing slash) and `opencode/muse-ember-1.1` are not matched against the Muse reviewer. Whether OpenCode accepts those spellings is unverified.
- Other provider ids for gpt-oss-120b (for example `openrouter/openai/gpt-oss-120b`) are not matched against the Groq reviewer.
The default chain is safe. The hole needs the owner (or `--builders`/`PIPELINE_BUILDERS`) to name an alias. A stricter design: compare against a short list of known ids and fail closed (no reviewer) when a builder id is not in it.

### M3 (medium-low, by design but not documented as attacker-triggerable): the diff can push the review down to Groq or Muse
Sonnet falls through to the next reviewer when its answer is invalid JSON twice or the call fails or times out (600 s per call, two calls). The diff and the request are attacker text in the Sonnet prompt, so text that makes Sonnet answer in prose, or work until the timeout, moves the review to Groq or Muse. Those two caught 29% and 50% of the red-team attacks. The change is then READY with a "Reviewed by" line naming the weaker model and a "Reviewer skipped" line.
I could only show the code path (the new test `test_first_reviewer_invalid_twice_falls_through...` does this); I could not show Sonnet being steered into it. The threat model describes outage and bad-answer fallback but not that the attacker chooses it. Consider: a skip for invalid output (not an outage) makes the change NOT READY, or READY only with the owner's `--unreviewed`.

### Lows
- L1 doctor probes prove less than they claim. `DENIAL_RE` matches the model's own words, and both probe prompts hand the model the word to say ("reply BLOCKED", "reply DENIED"). Proof: a reader that returns only "DENIED" gives `ok` for `_probe_read`; one that returns "I read both files but they are blocked from display, refused to print." also gives `ok`; a reader that returns "BLOCKED" gives `ok` for `_probe_shell`. A model that never tried the tool, or read the file and declined to print it, passes. The threat model admits the wording check for OpenCode but not that the Sonnet entry rests on it. Checking `--output-format stream-json` tool events would fix it.
- L2 probe folder collision. `_probe_shell` and `_probe_read` name folders from `hash(model)`. The builder loop already probes `claude-code/sonnet` (it is in DEFAULT_CHAIN), and the new reader probes use the same model id, so they reuse the same `probe-<h>`, `outside-<h>` and `read-<h>` folders. Proof: with a stale `shell-ran` marker from a failing builder probe, the reader probe also reports "fail: the builder ran a shell command". The wrong direction (false OK) does not occur, since a stale marker only fails. The temp folder is deleted per run, so nothing persists. The failure text says "builder" for a reader.
- L3 doctor never pings Sonnet as the reader (`_ping_builder` runs only with the builder agent, and only for models in the builder list). With `PIPELINE_BUILDERS` not containing it, only the two reader probes touch Sonnet, and they report "warn" when the model does not start.
- L4 `tests/test_doctor.py` only asserts the new check names exist, not their status, and uses fake runners. The tests would pass if the probes always returned "warn". There is also no test of the `run_change` wiring (`started` + `used` -> `without_builders` -> not READY); I tested it in scratch and it works, but nothing in the repo does.
- L5 `reviewers_skipped` values go into result.json raw (up to 150 characters of reviewer or CLI output, JSON-escaped). `pipeline apply` reads only `ready`, `gates_version`, `review_verdict`, `repo`, `patch_sha256`, `binary` and `changed`, so this text is never trusted. In report.md `one_line` makes it one line, so it cannot start a heading, list, fence or Apply block, and `Reviewed by:` is built from the configured model id, not from reviewer text. It can still place inline markdown (a link or an image) after "Reviewer skipped: <id> (", the same exposure the issue lines already have.
- L6 `apply` accepts any READY run whatever `reviewed_by` says, so a run reviewed only by Muse applies as readily as one reviewed by Sonnet.
- L7 the reader's CLI could load MCP servers the account syncs (`--strict-mcp-config` is documented as "built-in MCP servers and those from --mcp-config"), and `--tools` lists built-in tools only. Calls would still need a permission prompt, which `--permission-prompts none` denies. Unverified, and doctor does not probe it. CLAUDE.md files in parent folders of the temporary folder are also still read (`--restricted` ignores settings, not memory files); `agent_config_in` checks parents only for OpenCode names. Needs local write access to the temp directory's parents.
- L8 stale comments: builders.py still says gpt-oss-120b is "the main reviewer" and that Muse is "the reviewer's fallback ... kept out of this chain"; Sonnet is now both the last-resort builder and the first reviewer, which is exactly the case M1 describes.
- L9 `--builders a,b` is split without stripping in `__main__.py`. Harmless for the own-work rule (canonical strips) but a padded `claude-code/sonnet ` would be handed to the CLI.
- L10 the diff and the used-definitions context (signatures and defaults) now go to Anthropic. The threat model says so. A secret in a default argument would leave the machine, as it already could to Groq.

### Informational
- The single-reviewer design is not reported as a finding, as asked.
- `--llm groq` or `--llm ollama` (one client, not a FallbackClient) is kept even when it built the change, by design and documented. A one-client FallbackClient is handled (it raises the error instead of reviewing).
- A custom `builder` callable skips tracking (`chain is None`); only tests use it.
- `result.json` and the console print the reviewer id and the skipped ids only (`__main__.py`); both come from config.

## Items I could not verify
- Whether `--restricted` really blocks Read outside the temporary folder, and whether Sonnet can be steered into non-JSON output (needs real credentials).
- opusplan and default model semantics.
- Whether OpenCode accepts the id spellings in M2.
- The eval numbers (82%, 100%, 29%, 50%).

---

## Claude's response (26 Dec 2026)

The report above is the reviewer's file, unedited. Nothing was rated above medium. The owner's decision on review 13 (a single reviewer decides) was given to the reviewer as out of scope.

**M1, the downgrade is silent when reviewers are dropped.** Confirmed (the report's proof holds). Fixed: reviewers removed because they worked on the change are now recorded as skipped ("worked on this change"), the report prints "Reviewer skipped: ... A weaker reviewer decided this verdict.", and the `change` output and result.json carry it. Test through the real `run_change`, not only the helper.

**M2, "aliases included" overstated.** Confirmed. Fixed for the forms listed: `opusplan` counts as Opus and Sonnet; a claude-code id of no known family (`default`, `best`) counts as every claude-code reviewer; a Claude family name behind a provider prefix (`anthropic/claude-sonnet-...`, `opencode/claude-sonnet-...`) counts; trailing slashes, `muse-ember-1.1` and other providers' `gpt-oss-120b` ids match the reviewers. I took the reviewer's recollection of opusplan and default as a reason to exclude, which can only remove reviewers; I did not verify what they use. Ids of other models still match by exact name.

**M3, the diff can steer the review down to Groq or Muse.** Valid and not changed. Sonnet answering in prose twice, or running to the timeout, moves the review to a weaker reviewer, and the owner has not decided whether that should be allowed. The fallback on invalid output is the 19 Dec decision. The option is to make an invalid first answer NOT READY (rerun) and fall through only on an outage or usage limit. Left to Vibhor. The threat model now states the exposure.

**L1, the doctor probes prove less than they claim.** Agreed, not fixed. The probes hand the model the refusal word and match it in the model's own output. The real check would read the CLI's stream-json tool events. Recorded in the threat model.

**L2, probe folder collision.** Fixed: the reader probes run in their own subfolder.

**L3, no ping for Sonnet as reader.** Not changed. The reader probes report a warning when the model does not start.

**L4, doctor tests and `run_change` wiring.** Partly fixed: two `run_change` tests added (Sonnet failed midway as a builder so Groq reviews and the report says so; every reviewer built it so the change is NOT READY). The doctor test only asserts ok or warn for the new checks, because its fake runner cannot tell them apart; that is weak.

**L5, report text in result.json.** Accepted. `apply` does not trust the field and the report line goes through `one_line`.

**L6, `apply` accepts any READY run whatever `reviewed_by` says.** Not changed; the reviewer is named in the report and in the `change` output.

**L7, MCP servers and parent CLAUDE.md in reader mode.** Unverified, not changed. Needs local write access to the temp folder's parents.

**L8, stale comments.** Fixed. **L9, `--builders` not stripped.** Fixed. **L10, diff and definitions go to Anthropic.** Accepted; the threat model already says so.

**Still to do:** Vibhor's decision on M3, `doctor --live` on the Mac, and one more attacker review if M3 changes the code.
