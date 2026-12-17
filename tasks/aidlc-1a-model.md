Add the foundation of an AI-DLC style spec-driven flow: a plan data model and human approval gates. Part 1a. No model calls. Create only the files named here and do not change any existing file. No new dependencies (standard library only, Python 3.12). Code must pass `ruff check .` (sorted imports, no unused imports or variables, no dead code).

Create pipeline/aidlc/__init__.py (empty), pipeline/aidlc/model.py, pipeline/aidlc/approvals.py, tests/test_aidlc.py.

model.py
- Dataclasses: Requirement(id, text, acceptance: list[str]); Unit(id, title, requirement_ids: list[str], depends_on: list[str], acceptance: list[str], status: str = "planned"); Plan(intent: str, requirements: list[Requirement], units: list[Unit], questions: list[str]).
- Allowed unit statuses: planned, building, done, blocked. Ids look like R1, R2 for requirements and U1, U2 for units.
- class PlanError(ValueError) with a readable message.
- plan_from_json(text: str) -> Plan. Input shape: {"intent": str, "questions": [str], "requirements": [{"id","text","acceptance":[...]}], "units": [{"id","title","requirement_ids":[...],"depends_on":[...],"acceptance":[...]}]}. Raise PlanError for: invalid JSON, missing keys, duplicate ids, a unit that names an unknown requirement or unknown dependency, a dependency cycle, a requirement not covered by any unit, a unit with no acceptance items. If questions is not empty, skip the coverage and acceptance checks (the plan is not final yet).
- plan_to_json(plan) -> str (indent 2, stable order).
- unit_order(plan) -> list[str]: unit ids in dependency order; ties broken by the order the units appear.
- render_requirements_md(plan) and render_units_md(plan): readable markdown, one block per item, acceptance items as a checklist.

approvals.py
- ARTIFACT_FILES = {"requirements": "requirements.md", "units": "units.json"}.
- class NotApproved(Exception).
- approve(run_dir: Path, artifact: str, approver: str | None = None, note: str = "") -> None. Writes run_dir/approvals.json: for the artifact, {"status": "approved", "at": ISO 8601 UTC, "approver": approver or $USER or "unknown", "note": note, "sha256": hash of the artifact file}. Unknown artifact name raises ValueError. Missing artifact file raises FileNotFoundError.
- reject(run_dir, artifact, approver=None, note="") records status "rejected" the same way.
- is_approved(run_dir, artifact) -> bool: true only if status is approved AND the file's current sha256 equals the stored one.
- require_approved(run_dir, artifact): raise NotApproved with a clear message: "not approved yet", "was rejected", or "<file> changed after approval, approve it again".
- status(run_dir) -> dict of artifact -> "approved", "rejected", "changed", or "pending".
- Write approvals.json atomically (temp file in the same folder, then rename). Never log or store file contents, only hashes.

tests/test_aidlc.py (tmp_path, no network)
- A valid plan round-trips through plan_from_json and plan_to_json.
- Each PlanError case above, including a cycle and an uncovered requirement.
- A plan with open questions skips the coverage and acceptance checks.
- unit_order respects dependencies and the original order for ties.
- Approve, then is_approved is True; edit the file, then it is False and require_approved says it changed; approve again, True.
- Reject; unknown artifact; missing file; status shows pending, approved, rejected and changed states.
- approvals.json is valid JSON after each call and contains no file contents.
