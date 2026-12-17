# Rules

## Working rules
1. The product owner decides product and strategy. Everything else is automated or done by the engineer (Claude).
2. Test on real code before handing anything over. No guessing.
3. Never paste secrets into chat. Use env vars or the host's dashboard.
4. One small step at a time; every step ends with a check that passes.
5. Bugs in a generated app are fixed by the fixer loop, driven by a failing test. Bugs in the pipeline are fixed in this repo.
6. Progress of a running fixer is judged by workspace file mtimes, not CPU.
7. Deploy kit is generated only after tests pass. Never edit a product repo's render.yaml by rsync; run `deploy-kit` first.
8. Do not delete files without approval.

## Stage contracts (run folder: runs/<id>/)

| Stage | Reads | Writes |
|---|---|---|
| brief | idea, constraints.md | brief.md, state.json |
| prd | approved brief | PRD.md |
| build | approved PRD, constraints.md | build/ (app + tests) |
| review | build/ | issues.json, verdict |
| test | build/ (Docker, network off) | test-result.json, test log |
| test-fix | failing report | fix workspace ~/pipeline-workspaces/<id>-fix, replaces build/ on success (partial edits kept) |
| deploy-kit | build/ (tests passed, /health exists) | Dockerfile.prod, start.py, .dockerignore, render.yaml, ci.yml in build/ |

## Known gaps (backlog)
- Reviewer and test-writer should be a different model family than the builder.
- PRD must state security and UI requirements, since tests only cover what the PRD says.
- Bake-off harness using the 24 mutations as the answer key.

## Change requests on a live app
- Claude maintains the pipeline. The pipeline makes changes to the app (bugs, small fixes, features) through `pipeline change`. Claude edits the app directly only when the owner says so.
- `pipeline change` never writes into the repo and never pushes. It returns a patch and a report. The owner applies it.
- The change gates mirror CI: clean venv from requirements-dev.txt, pinned ruff, pytest, house rules. Known limit: no browser crawl yet, so frontend changes need a manual check.
- Every model call is logged to the run's usage.jsonl. Costs are never guessed: unknown cost shows n/a.
- The bug-fix bake-off judges with the original tests, never the model's own. Report only runs that finished, and always show the regression rate next to the fix rate.
- Never depend on one free model. A blocked model is skipped and reported, never retried in a loop.
