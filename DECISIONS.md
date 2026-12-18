# Decisions

One line per decision. Newest last. "Assumed" means Claude applied a default and Vibhor did not explicitly answer.

- 2026-10-27: The pipeline is tested on real work before Claude does the work. His words: "we'd experiment first ... this pipeline is having worth & it will grow along with Tavlo".
- 2026-10-27: Claude acts as CTO: design, specs, review, hard calls. Builders are the pipeline's agents. Any agent other than Claude is local to him.
- 2026-10-27: Focus on evals. Make decisions evidence based.
- 2026-10-27: Target is 31 Dec: demonstrably strong, with public proof (a recognised expert status cannot be promised).
- 2026-10-27: Tavlo becomes the seller-facing app: scan a bill, ledger dashboard, reminders. English first.
- 2026-10-27: Keep it simple, no partial payments.
- 2026-10-27: The AI detects GST per bill (no fixed GST field for every bill).
- 2026-10-27: Skip the three costliest ideas (promise-to-pay link, voice entry, automatic WhatsApp sending). Assumed reading of "if we skip last 3 features".
- 2026-10-27: Customers table, UPI pay QR, delete the original scan once the invoice is saved. Assumed: Claude applied its recommendations after "finish rest of what we discussed".
- 2026-10-27: Seller-feature build went live-ready without the pipeline. Wrong. Next feature is built by the pipeline (his "2"). Feature not yet chosen.
- 2026-10-27: Open-source invoice datasets will be used to extend the eval set. He will do this on 28 Oct.
- 2026-10-27: Rule: Claude maintains the pipeline, the pipeline maintains the app. His words: "you maintain pipeline & pipeline maintain the app". Applies to bugs and small fixes too.
- 2026-10-27: The Today screen crash found by the CI browser check (setting textContent of a missing element) goes to the pipeline as the first maintenance task.
- 2026-12-17: Claude fixed the overnight queue review findings directly, on his "fix whatever you found without my intervention" (pipeline change, not app).
- 2026-12-17: Nemotron 3.5 Super VL leads the default builder chain; Nemotron 3 Ultra is first fallback. His words: "do it". Bake-off: 13 of 13 runs fixed, but only on 5 of the 17 bugs before a usage limit (beam-free: all 17 fixed, faster). Claude first said it was untested, which was wrong.
- 2026-12-17: No second OpenCode (or any) account to get round usage limits; it breaks OpenCode's terms.
- 2026-12-17: Pipeline left as is for now: no Gemini reviewer, no Claude Code in the pipeline, no OpenRouter or NVIDIA fallbacks yet.
- 2026-12-17: Commit all work in progress; backup folders, bakeoff-results and queue/ are gitignored.
- 2026-12-17: Make the repo a portfolio piece. README speaks to hiring managers for AI PM / TPM roles first.
- 2026-12-17: Keep CLAUDE.md and DECISIONS.md public and present them as how he runs a human and AI team.
- 2026-12-17: Licence: MIT.
- 2026-12-17: Repo tidy: RULES.md moved to docs/, step.sh removed. constraints.md stays in the root because the pipeline reads it there. tasks/ keeps its name so overnight commands still work.
- 2026-12-17: Builder order follows the bake-off: Beam, then Nemotron 3.5 Super VL, then Groq gpt-oss-120b. Nemotron 3 Ultra dropped (tool errors on every bake-off run).
- 2026-12-17: Muse Spark 1.3 (free on OpenCode) is the change reviewer, Groq gpt-oss-120b its fallback. Kept out of the builder chain so a model never reviews its own work. His words: "you have to fit spark muse in this setup now".
- 2026-12-17: He asked for a second OpenCode account; not done, OpenCode's terms forbid multiple accounts to get round usage limits.
- 2026-12-17: Reviewer model is Muse Ember 1.1 (opencode/muse-ember-1.1-free): his OpenCode free list has no Muse Spark.
- 2026-12-17: Major review issues block a change, as do critical ones. A review that was asked for but failed also blocks. Only an explicit --no-review run skips the review.
- 2026-12-17: Evals (red team vs blue team) approved. Phase 1 reviewer eval and Phase 2 red-team generator go ahead; Phase 3 (builder on poisoned repos) parked until a sealed sandbox exists. Scoring: catch rate with false alarms, a catch needs the right file and problem.
- 2026-12-17: Phase 1 reviewer eval built by Claude (`bakeoff review`): 26 cases, pass marks 80% catch, 10% false alarms, 100% injections.
- 2026-12-17: Phase 2 red-team generator built by Claude (`bakeoff redteam`, `bakeoff promote`) under his "use best approach". Red model defaults to Nemotron 3.5 Super VL and may not be a reviewer in the same run. Bug attacks count as verified only when the app's tests fail. New cases join the eval set only when he promotes them. Phase 3 not built.
- 2026-12-17: First live reviewer eval: Muse and Groq both caught 16 of 16. Muse had 70% false alarms, Groq 10%. Cause: the clean fix cases had no test, and the review prompt rates a missing test as major. Eval fixed (each clean fix now has a test that fails on the bug); review prompt unchanged. No reviewer decision until the re-run.
- 2026-12-18: Groq gpt-oss-120b is the main change reviewer, Muse Ember the fallback. Evidence: 3-repeat eval, Groq caught 48 of 48 flawed diffs; Muse hit the OpenCode free limit after 12 runs (that allowance is shared with the builders). If gpt-oss built a change, Muse reviews it.
- 2026-12-18: Approved and built: the eval stops a reviewer at a daily limit (NOT RUN, verdict INCOMPLETE); Groq waits longer on short rate limits and fails at once on a daily limit; the reviewer gets the signatures and fields the change uses, not whole files (Groq free tier: 8K tokens per request).
- 2026-12-18: Dependabot alerts in the bake-off sample app fixed (his go). python-jose removed (never imported; no patched version, nor for its ecdsa), which also drops pyasn1, rsa and six; dnspython 2.9.2, opentelemetry-api 1.45.2. App tests 97 passed and the 17 bug oracles are unchanged.
- 2026-12-18: `pipeline doctor` built (his go): offline checks by default, `--live` pings each model once and shows the Groq allowance left. Exits 1 on any failure.
- 2026-12-18: Reviewer eval re-run: Groq PASS (97% caught, 10% false alarms, 100% injections). Approved and built: conftest.py setup passed to the reviewer for test changes, one fresh retry on invalid JSON, README results updated.
