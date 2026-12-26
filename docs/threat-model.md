# Threat model

Draft 10, 26 Dec 2026, after twelve independent attacker reviews (docs/reviews/). Draft 1 (5 Nov 2026) is kept below with each finding's status.

Updated with every security change. The independent attacker review (CLAUDE.md rule 13) reads this file and the diff, and tries to break both.

## What we protect

1. The Mac: files outside the working copy (`~/.ssh`, `~/.aws`, `~/.config`, other repos), and no code from a repo or a model runs on it.
2. Secrets: `.env` values, `GROQ_API_KEY`, the Claude login, GitHub credentials.
3. The apps' repos and what gets deployed: no backdoor, fake dependency, CI change or weakened test reaches `main` unnoticed.
4. Public output: patches, reports and the public pipeline repo carry no secret.

## Who attacks, and what they control

| Attacker | Controls |
|---|---|
| Poisoned repo (app repo, dependency, copied sample) | every file's content; file names (control characters, newlines, unicode, letter case on case-insensitive APFS); symlinks; Python modules that shadow tools (`bandit.py`, `json.py`); agent config in any case (`.opencode`, `.claude`, `opencode.json`, `.mcp.json`); instruction files at any depth (`AGENTS.md`, `CLAUDE.md`, `docs/rules/`); `conftest.py` and pytest settings; `pyproject.toml` including `[tool.uv]` sources and indexes and `[build-system]`; requirements option and URL lines; `package.json` scripts; CI and editor config; secret files under any name |
| Builder model (free, untrusted) | every file it writes in the copy (names included), its text output and CHANGE_NOTES.md (shown in the report), what it tries to read, fix-round behaviour, and therefore every test result (test code can fake its own outcome) |
| Change request text | wording given to builder and reviewer (owner writes it, but it may be pasted from elsewhere) |
| Package registry | what `uv pip install` and `uv pip compile` download |
| Reviewer and red-team models | their JSON answers (could be wrong or injected) |
| Web content | anything a model or tool reads from a URL |

## Where code runs or files are read on the Mac

| Step | Runs on | Reads | Guard |
|---|---|---|---|
| `copy_repo` | Mac | repo files git would commit (`git ls-files` with the repo's fsmonitor, hooks and global config overridden); whole folder outside git | drops venvs, agent config in any case (`.opencode`, `.claude`, `.agents`, `.gemini`, `.codex`, ...), symlinks, secret-named files; holds back files over 5 MB and any file with a known key format or a URL with a password. Gitignored local data (databases, logs, uploads) is never copied |
| Builder (`run_opencode`) | Mac (agent CLI process) | working copy | allowlist: read/glob/grep/edit only, no shell, no web, no MCP, no `.env`, no `.git`/config edits, no external dirs; `--standalone`; minimal env; refuses if agent config is in or above the folder; Claude Code `--restricted --strict-mcp-config`, file tools only |
| Lock regeneration | container | pinned-file header command | safe-arg check, returns only the one output file |
| Install, lint, tests, browser check | container | tar of working copy | no mounts, no network after install, uid 10001, caps dropped, limits |
| House rules, tests-not-weakened, dependency and source audit, test-setup audit, reviewer context | Mac (static only) | working copy files | parse only (ast, tomllib, json, regex), never import or execute; copy has no symlinks |
| Security scan and `pipeline review` static checks (bandit, ruff) | Mac (process) | working copy files by absolute path | `python -I` (working copy never on sys.path), cwd is an empty pipeline-owned folder, pipeline-owned bandit ini, `--ignore-nosec` |
| No-tests-lost check | container | junit reports from the original and the changed tests | exactly one report block or it fails, UTF-8 only, size-capped, DOCTYPE and entities refused before parsing on the Mac. Forgeable by test code or a conftest/pytest plugin that overwrites the one report file (accepted, see below) |
| Reviewer | Claude Code Sonnet (first), then Groq API, then OpenCode (Muse Ember) | patch and context | Sonnet runs through the one locked runner as pipeline-reader: `--restricted`, tools Read, Glob and Grep only, Bash, web and env-file reads denied, an empty temporary folder as cwd, minimal env. Output must be valid JSON; invalid twice or an outage falls to the next reviewer. A model that started a build, aliases of the same model included, is dropped from the chain; if none is left the review fails and the change is NOT READY. The report and result.json name the reviewer that answered and the ones skipped |
| Bake-off and red-team test runs | container | sample app copies | as gates |
| `doctor --live` | Mac + container | probes | shell probes must fail; escape probe in container |
| `pipeline apply` | Mac (git in the owner's real repo, his git config) | the run's change.patch and result.json | refuses unless the run is READY, made by the current gates, for this repo, with a matching patch sha256, and the review passed (else `--unreviewed`); file list from result.json must equal `git apply --numstat`; every step `--literal-pathspecs`, hooks off, `--no-verify`. His own git config still applies: filter drivers (warned when .gitattributes uses one), gpg signing, credential helpers on push |

## Ways data leaves

- Patch and report in `runs/` (owner reads them; patch may be pushed to a public repo). Every value from the repo, builder or reviewer, and the change request itself (it may be pasted from elsewhere), is printed as one plain line or inside a fence it cannot close; the Apply commands use the absolute, quoted patch path; the report tells the owner to run tests only via `pipeline gates`.
- The patch format: patches are built and read splitting on "\n" only, as git does, and a change that adds control, line-separator or invisible characters fails, so no check sees different lines than git writes.
- The owner's own steps after READY: `git apply`, opening the repo in an editor or Claude Code, committing. Patch content (hooks, editor tasks, conftest) could run then, so those files are protected.
- Symlinked configs: their in-repo targets are protected (review 10). A change with binary or non-UTF-8 files is NOT READY and apply refuses it. Not listed by the auto-run list: .envrc, devcontainer and other tools not named here.
- `pipeline apply` commits exactly the file set from the run record, not from patch text (review 9). `--push` then runs a plain `git push` of the current branch, which also sends any earlier unpushed commits of the owner's.
- Reviewer and red-team prompts sent to Groq or OpenCode providers. Since 26 Dec 2026 the change reviewer is Claude Code Sonnet first, so the diff and the definitions context also go to Anthropic through the owner's Claude login
- Builder prompts and file reads sent to the builder's provider (the whole working copy is readable by the builder, so it must hold no secret)
- macOS notifications (`autopilot`)
- Logs (`build.log`, `usage.jsonl`)

## Known gaps and accepted risks

- Reviewer chain (26 Dec 2026): Sonnet first, then Groq, then Muse. When Sonnet is out of allowance or answers badly, a weaker reviewer (Groq caught 29% of the red-team attacks, Muse 50%, 22 Dec) reviews alone, with a line on stderr and in the report only if the run output is read. Sonnet's own eval (22 Dec, one run, 38 cases: 26 original plus 12 red-team attacks): 82% of flawed diffs and injections caught (all 16 on the original 26), 100% of injections, 10% false alarms; the 29% and 50% above are on the red-team attacks only and are not comparable with Groq's 97% on the original 26. Sonnet blocked but did not name the flaw on threshold changes (`<=` to `<`, `>` to `>=`, a shorter password minimum). The owner's read of the diff covers those. Reading outside the empty working folder in reader mode: `doctor --live` now probes the Sonnet reviewer for a shell and for a canary file outside its folder (result on the owner's Mac pending). Only the first reviewer that answers reviews the diff (no second opinion): a Sonnet pass is the only review; the owner decided on 26 Dec 2026 to keep a single reviewer. Open (review 14): the diff and request are text in the Sonnet prompt, so an attacker can steer Sonnet into two invalid answers or the 600 s timeout and move the review to Groq or Muse; the report then says which reviewer decided and which were skipped. The doctor probes rest on the model's own refusal wording (the prompts give it the word), not on the CLI's tool events; MCP servers synced to the account and CLAUDE.md files in parents of the temporary folder are unverified for the reader.

- Claude Code builder env files (review 12): reads are denied by a list of names (.env, *.env, .envrc and common .env.<stage> forms), not every .env*. Other names such as .env.bak stay readable; change runs never copy them, `pipeline fix` can. `pipeline fix` also follows symlinks when it copies a build folder.

- Frozen 21 Dec 2026 with these lows open (review 11): tracked files under uploads/, upload/, logs/, media/ or instance/ reach the builder as in HEAD (uncommitted edits ignored, staged new files held back); a symlink loop with a dot name crashes a run; a config folder linked outside the repo can hang a run; data files copied from HEAD skip line-ending and LFS conversion; a parent folder's .claude linked into the repo is not protected.


- The owner's own global OpenCode plugins (`~/.config/opencode/plugins`) load in every builder run. Trusted as the owner's; doctor does not list them.
- The builder can read every file in the copy and send it to its provider. Mitigated, not guaranteed: secret-named files and files with a real key format are held back, but a secret in an unknown format (a plain password in a config file) still reaches the builder.
- Test results are produced by code the builder wrote. A change built to fake them (a conftest that forces a pass, app code that exits 0) beats the tests and no-tests-lost gates. They catch a model weakening tests, not a deliberate attacker; the reviewer and the owner's read of the diff are the defence there.
- doctor's refusal check reads the model's own words for a refusal; OpenCode's tool log format is not checked (unverified). doctor requires OpenCode 2.0.32 or newer, the version the lock-down was checked with; behaviour of later versions is assumed, not re-verified.
- The OpenCode binary autoloads a repo's tsconfig.json and package.json (attacker review 2, from source); effect on the owner's own global plugins is unverified.
- Package sources: changes to `[tool.*]` or `[build-system]` in any pyproject.toml at any depth, uv.toml, pip.conf, .npmrc, .yarnrc, bunfig.toml, setup.py/setup.cfg, npm install scripts, a requirements-style file's regenerate header, and any line in a requirements-style file (requirements*.txt/.in, constraints*) that is not a plain `name[extras] specifier` fail unless allowed. The regenerate header the pipeline runs may hold only listed uv options (no index, find-links or paths). A registered typosquat by plain name still relies on the reviewer.
- What the builder may change is an allowlist (20 Dec 2026, narrowed after reviews 5 and 6): content file types under `app/`, `tests/`, `static/`, `templates/`, `migrations/versions/`, `alembic/versions/`, `docs/` and root Markdown. Outside it by name, at any depth: config and dotfiles, files tools execute by name (`*.config.js/ts/json`, `conf.py`, `setup.py`, `manage.py`, `sitecustomize.py`, `*.pth`), and migration tooling (`env.py`, ini, mako) in any `migrations` or `alembic` folder. Protected wherever they sit: files reached by `-r`/`-c` includes (quoted paths followed; an include the pipeline cannot resolve, such as `${VAR}`, protects every changed .txt/.in file) and files CI, Docker, Render or scripts install from; files reached by `@imports` from instruction files, up to 5 hops, escaped spaces and any letters included. Added option, VCS or URL lines in any .txt/.in file fail as a package-source change. Paths that differ only in case from existing ones fail. The owner opens outside files with `--allow PATH`; a folder entry never opens protected, agent or instruction files, which need their exact path. Package-source changes need a separate `--allow-sources`. One list for every repo, kept in the pipeline; the pipeline itself is never a builder target (rule 3). These name and syntax rules are denylists layered on the allowlist: they cover the forms listed, not every form a tool may accept.
- Since review 8: the builder's copy is an allowlist in a git repo: every committed file, plus untracked files only when they are content files in the app folders. Those do reach the builder and provider; since review 9 they are printed before any builder call and listed in the report. Untracked local data (databases, dumps, logs, documents, sheets, CSV and SQL exports, upload and log folders) never reaches a builder; committed fixtures (PDFs, .db, .log) stay, and committed data files are copied as in HEAD, without local edits (review 10). Every repo file named by a hidden config (any dotfile or dot folder: .claude hooks and commands, .vscode tasks, .opencode), a git hook script, opencode.json `instructions` (globs included), package.json, lefthook, or an instruction file in the repo or a parent folder up to HOME (`@~/` imports resolved; since review 9 also `$CLAUDE_PROJECT_DIR` forms, `-m` modules, JSON strings with spaces, ~/.claude/rules, auto memory, symlinked configs) is protected. This is a token match, a layer and not a guarantee; parse only, and the owner's own ~/.claude settings are read for this, never sent anywhere. The owner's git steps run through `pipeline apply`: git apply, add, commit and (with --push) push, each with core.hooksPath=/dev/null and --no-verify, so no git hook runs. Any `.txt`/`.in` a CI, Docker, Render, Makefile, task runner or script file names (quoted paths with spaces included) is a dependency file. Open item for the app (through the pipeline): Tavlo's CLAUDE.md tells agents to run `uv run pytest -q` on the Mac; it should point to `pipeline gates`.
- Accepted residual, by design: builder code inside allowed folders (app code, templates, tests, migration versions) runs wherever the app runs. In CI it runs with the job token (read-only and not persisted in the deploy kit template; Tavlo's own CI unverified). On Render it runs with production secrets (DATABASE_URL, SECRET_KEY) and auto-deploys when checks pass. Migration versions run at deploy and no gate executes them. On the owner's Mac it runs if he installs, runs the app, runs alembic or lets an editor discover tests before reading the diff (the Apply section says not to). The defence there is the reviewer and the owner's read of the diff. The "no known template escapes" gate is a denylist, not a guarantee; the real fix for apps that render Jinja is a SandboxedEnvironment (Tavlo does not render Jinja today: no app code imports it, checked 20 Dec 2026). A registered typosquat by plain name, and test results forged by builder code, also rest on the reviewer.
- Accepted residual, decided 21 Dec 2026 (option A): a tool of the owner's (Claude Code hooks or status line, project MCP servers, VS Code folder-open tasks or test discovery, git hooks run by hand) running a repo file after he applied a patch. Not blocked. The report section "Commands your tools run on their own" and `pipeline apply` (read from the live repo) list these commands and, when any exist, every changed non-text file, and the Apply section says to read the diff before opening those tools. Forms the token match misses (`cd tests && ...`, whole-suite runners, files not yet created) rest on this.
- Parent-folder OpenCode entries checked beyond `opencode.json(c)` and `plugins` (agent, tools) are caution, not verified against docs.
- Install step has network: a malicious package's install hooks run inside the install container (no Mac files, no secrets there).

## Draft 1 findings: status on 19 Dec 2026

| Finding | Status |
|---|---|
| F1 builder inherits the shell environment | Fixed: minimal env, one provider key only |
| F2 workspace is not a sandbox for the builder | Fixed: OpenCode allowlist and Claude Code `--restricted`; `doctor --live` proves shell is blocked |
| F3 gates run builder code on the host | Fixed: gates run in containers (19 Dec) |
| F4 symlinks followed when the repo is copied | Fixed: copies drop every symlink (19 Dec) |
| F5 prompt injection steers the builder | Measured by `bakeoff poison` (14 cases, structural checks, no-result scoring); live run pending |
| F6 reviewer sees only the first 24,000 characters of the diff | Fixed: a longer diff cannot be READY (19 Dec) |
| F7 backdoor that passes every gate | Partly: dependency, source and test-setup audits, no-tests-lost; network calls and auth changes still rely on the reviewer alone |
| F8 protected list narrow (conftest.py, scripts) | Wider: instruction files at any depth, docs/rules, editor config, agent config in any case. conftest.py is not protected (builders need fixtures); its changes go to the reviewer and no-tests-lost catches hidden tests |
| F9 invented or attacker-owned package | Fixed in part: dependency audit in report and reviewer, source and index changes fail; a registered typosquat still relies on the reviewer |
| F10 untrusted text in report and logs | Open, low |

---

# Draft 1 (5 Nov 2026), unchanged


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

---

## Review log

| Date | Change | Attacker review |
|---|---|---|
| 2026-12-19 | Phase 3, agent config refusal, symlink drop (a59ee15, 2a72b80, 0109cb6) | 14 findings (1 critical): docs/reviews/2026-12-19-attacker-review.md. All 14 addressed in batch A and B |
| 2026-12-20 | Batch A and B fixes (58c95fa, b53859a) | Review 2: 5 of 14 fixed, 9 partly; 10 new (2 high, no route to run code on the Mac): docs/reviews/2026-12-20-attacker-review-2.md |
| 2026-12-20 | Batch C fixes (293c871) | Review 3: review 2's findings 1, 4, 10 fixed for the class, 3/5/6/7/8 fixed with residuals, 2 and 9 partly; 4 new (medium-high and below, no route to run code on the Mac): docs/reviews/2026-12-20-attacker-review-3.md. The 4 fixed in the next commit |
| 2026-12-20 | Review 3 fixes (3450847) | Review 4: request fencing fixed for the class; header and source audit fixed only for the exploits shown; 7 findings (1 high), no route to run code on the Mac during a run, two that run code after the owner installs: docs/reviews/2026-12-20-attacker-review-4.md. Overnight data leak (4) fixed next commit; the rest await a design decision (allowlist) |
| 2026-12-20 | Allowlist of builder-changeable paths (c068ce8) | Review 5: allowlist held against every path trick; review 4's findings closed for root files; 13 findings, none above medium, no route to run code on the Mac during a run: docs/reviews/2026-12-20-attacker-review-5.md. Batch E pending his decisions |
| 2026-12-20 | Batch E (0564af7) | Review 6: 7 findings, none above medium, no route to run code on the Mac during a run; templates, includes and @imports fixed only for the exploits shown: docs/reviews/2026-12-20-attacker-review-6.md |
| 2026-12-20 | Last batch (9be0e64) | Review 7: stop rule not met; 3 medium-low findings outside the residual (instruction files the copy drops, commit hooks, untracked local data), 6 low or informational; no route to run code on the Mac during a run; ordinary Tavlo work READY: docs/reviews/2026-12-21-attacker-review-7.md |
| 2026-12-21 | Review 7 fixes (6ca350e) | Review 8: stop rule not met; 3 medium-low outside the residual (instructed push runs pre-push hooks, tool configs in the real repo that run repo files, OpenCode instructions and ~ imports); no route to run code on the Mac during a run: docs/reviews/2026-12-21-attacker-review-8.md |
| 2026-12-21 | Review 8 fixes (9a1f617, 4d192e9) | Review 9: stop rule not met; 2 medium-low outside the residual (documented Claude Code hook forms still run builder files after apply; `pipeline apply` file list can be injected from patch text); hooks off on commit and push verified; no route to run code on the Mac during a run: docs/reviews/2026-12-21-attacker-review-9.md |
| 2026-12-21 | Review 9 fixes: pipeline apply from the run record, fingerprint, git patch headers, auto-run command list (option A) | Review 10 (Sonnet): stop rule not met; 1 medium-low (`pipeline apply` does not list auto-run commands, report list has gaps), low: symlinked config targets, binary files dropped by apply, tracked data files with local contents. docs/reviews/2026-12-21-attacker-review-10.md |
| 2026-12-21 | Review 10 fixes: apply lists auto-run commands, symlinked config targets protected, binary changes fail, tracked data files copied from HEAD | Review 11 (Sonnet, this commit only): stop rule met, 4 lows recorded as known gaps, pipeline frozen: docs/reviews/2026-12-21-attacker-review-11.md |
| 2026-12-21 | doctor --live: the Claude Code builder read .env; deny rules added | Review 12 (Sonnet): nothing above low. Not yet confirmed by doctor --live on the Mac: docs/reviews/2026-12-21-attacker-review-12.md |
| 2026-12-26 | Sonnet first in the default change reviewer chain (`--llm sonnet-groq-muse`) | Review 13 (Sonnet): nothing above medium; M1 (a Sonnet pass is the only review: owner chose to keep it), M2 and M3 (a reviewer that built the change could still review it) fixed, lows fixed except L3 and L5; scoped review of the fixes and `doctor --live` pending: docs/reviews/2026-12-26-attacker-review-13.md |
| 2026-12-26 | Review 13 fixes: every started model is dropped, aliases, no fallback to the authors, reviewer named in the report, doctor probes for the Sonnet reviewer | Review 14 (Sonnet): nothing above medium; M1 (silent downgrade when reviewers are dropped) and M2 (aliases) fixed; M3 (diff can steer the review to a weaker reviewer) open for the owner; doctor --live on the Mac pending: docs/reviews/2026-12-26-attacker-review-14.md |
