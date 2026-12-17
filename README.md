# product-pipeline

Idea to deployed app, driven by free and open-source LLMs. A human approves the brief and PRD; everything after is automated and gated by tests.

## Flow

brief -> PRD -> build -> review -> test -> test-fix -> deploy-kit -> push to a separate product repo -> CI -> Render.

## Commands

Run with `uv run python -m pipeline <command> <run_id>`:

brief, prd, revise, build, review, issues, test, test-fix, deploy-kit, fix, run-all, approve, status.

Change an existing app: `uv run python -m pipeline change <repo-path> "<request>"`. It copies the repo, lets the builder make the change, runs lint, tests and house rules in a clean env, has a second model review the diff, and writes `runs/change-*/change.patch` and `report.md`. It never touches the repo or pushes.

## Checks before any commit

    uv run ruff check .
    uv run bandit -q -r pipeline
    uv run pytest -q

See RULES.md for the working rules and what each stage reads and writes.

## Usage log and cost caps

Every Ollama, Groq and OpenCode call is written to `runs/<run_id>/usage.jsonl` with the stage, model, seconds, tokens and cost. Show it with `uv run python -m pipeline usage <run_id>`. OpenCode does not report tokens, so those show as n/a. Ollama and `-free` OpenCode models cost zero. For any other model, put its prices in `prices.json` (USD per million tokens), for example `{"groq/openai/gpt-oss-120b": {"input_per_million": 0.0, "output_per_million": 0.0}}` with the real numbers from the provider. Without an entry the cost shows n/a, never a guess. `change` accepts `--max-calls` and `--max-tokens` and stops the run when a cap is hit.

## Bug-fix bake-off

`bakeoff/sample_app` is a small invoice app with 97 tests. 24 seeded bugs (`bakeoff/mutations.py`) each have a user-style bug report (`bakeoff/bugs.py`). The tests catch 17 of them, so 17 can be judged. The other 7 (M08, M14, M19, M20, M22, M23, M24) are skipped as NO ORACLE.

A model gets one bug report and the buggy app, and must fix it. The app's original tests judge the result, so editing tests cannot pass. Outcomes: FIXED, PARTIAL, BROKE (a passing test now fails), NOT FIXED, NO CHANGE.

```
uv venv ~/bench-venv --python 3.12
uv pip install --python ~/bench-venv/bin/python -r bakeoff/sample_app/requirements-bench.txt
uv run python -m bakeoff oracles bakeoff/sample_app --python ~/bench-venv/bin/python
uv run python -m bakeoff fix opencode/nemotron-3-ultra-free bakeoff/sample_app --python ~/bench-venv/bin/python --bugs M01,M05
uv run python -m bakeoff report
```

Drop `--bugs` to run all 17. `--repeats 3` repeats each bug, because models vary between runs. Results go to `bakeoff-results/fix/report.md`. A model name is any OpenCode model id.

## Builder fallback

`change`, `build`, `fix`, `complete` and `autopilot` all try builder models in order and move on when one is blocked (usage limit, unavailable, not found, or an error within seconds). The default order is nemotron-3.5-super-vl-free, nemotron-3-ultra-free, beam-free, groq/openai/gpt-oss-120b. Change it with `--builders a,b,c` (on `change`) or the `PIPELINE_BUILDERS` environment variable. A blocked model stays skipped for the rest of the process. The `change` report lists which model did the work and which were skipped, and why. If all are blocked the command stops with a clear message.

The OpenCode free models appear to share one allowance. Beam-free was tested in the bake-off, and Groq answered a test prompt through OpenCode. Ollama is not in the default list: OpenCode needs an Ollama provider in its config and a context of 64k or more, which is heavy on a 16 GB Mac. To try it, set up the provider and run `opencode run --model ollama/<model> "reply with the word ok"` before adding it to `PIPELINE_BUILDERS`.

The bake-off stops a model as soon as it is blocked, so it does not waste calls. See how many calls were made each day with `uv run python -m pipeline usage-days`.
