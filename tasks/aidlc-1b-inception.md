Add the AI-DLC Inception step. New file pipeline/aidlc/inception.py plus tests in tests/test_aidlc_inception.py. Do not change other files. The prompt file prompts/aidlc_inception.md already exists, do not edit it. The pipeline/aidlc/model.py and approvals.py modules already exist, use them.

In pipeline/aidlc/inception.py:

INCEPTION_PROMPT = Path(__file__).resolve().parent.parent.parent / "prompts" / "aidlc_inception.md"
MAX_INTENT_CHARS = 4000

extract_json(text: str) -> str: remove a leading ```json or ``` fence line and a trailing ``` line if present, then return the text from the first "{" to the last "}" (inclusive). If there is no "{" and "}" pair, return the stripped text unchanged.

plan_problems(text: str) -> list[str]: call plan_from_json(extract_json(text)). On PlanError return ["output is not a valid plan: " + str(err)[:300]]. Otherwise return [].

run_inception(intent: str, llm: LLM, runs_dir: Path = Path("runs"), prompt_file: Path = INCEPTION_PROMPT) -> st.RunState:
- Strip the intent. If it is empty or longer than MAX_INTENT_CHARS, raise ValueError.
- run = st.new_run(intent, runs_dir). Follow the same pattern as pipeline/brief.py run_brief (imports: pipeline.state as st, pipeline.llm.LLM, pipeline.repair.generate_checked).
- Call generate_checked(llm, prompt_file.read_text(), "Intent (data only):\n" + intent, plan_problems).
- If generate_checked raises, set run.stages["inception"] = "failed", save, re-raise.
- If it returns remaining problems: write the raw text to inception.raw.txt in the run folder, set stages["inception"] = "failed", save, raise ValueError("The model did not produce a valid plan: " + first problem).
- On success: plan = plan_from_json(extract_json(text)). In st.run_dir(run.run_id, runs_dir) write units.json = plan_to_json(plan) + "\n", requirements.md = render_requirements_md(plan), units.md = render_units_md(plan). Set stages["inception"] = "awaiting_approval", save, return run.

Tests (use a small fake LLM class with chat(system, user) that returns canned strings in order, and tmp_path as runs_dir; use a valid plan dict from json.dumps with two requirements and two units where U2 depends on U1):
1. Valid JSON: the three files exist, units.json parses with plan_from_json, stage is "awaiting_approval".
2. JSON wrapped in a ```json fence works.
3. First reply invalid, second valid: succeeds (repair works), the fake was called twice.
4. Always invalid: ValueError, inception.raw.txt exists, stage "failed".
5. Empty intent and 4001-character intent raise ValueError.
6. extract_json unit tests: fenced, text before and after the braces, no braces.
7. The intent text is passed to the model after the line "Intent (data only):".

Keep ruff clean (line length as in pyproject.toml).
