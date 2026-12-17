import hashlib
import json
from pathlib import Path

import pytest

from pipeline.aidlc.approvals import (
    ARTIFACT_FILES,
    NotApproved,
    approve,
    is_approved,
    reject,
    require_approved,
    status,
)
from pipeline.aidlc.model import (
    PlanError,
    plan_from_json,
    plan_to_json,
    render_requirements_md,
    render_units_md,
    unit_order,
)


def plan_data() -> dict:
    return {
        "intent": "Track invoices",
        "questions": [],
        "requirements": [
            {
                "id": "R1",
                "text": "Create an invoice",
                "acceptance": ["The invoice is saved"],
            },
            {
                "id": "R2",
                "text": "List invoices",
                "acceptance": ["Saved invoices appear"],
            },
        ],
        "units": [
            {
                "id": "U1",
                "title": "Invoice store",
                "requirement_ids": ["R1"],
                "depends_on": [],
                "acceptance": ["An invoice can be saved"],
            },
            {
                "id": "U2",
                "title": "Invoice list",
                "requirement_ids": ["R2"],
                "depends_on": ["U1"],
                "acceptance": ["Saved invoices are listed"],
            },
        ],
    }


def parse(data: dict):
    return plan_from_json(json.dumps(data))


def test_valid_plan_round_trips():
    plan = parse(plan_data())
    assert plan.intent == "Track invoices"
    assert plan.units[0].status == "planned"
    again = plan_from_json(plan_to_json(plan))
    assert again == plan
    assert plan_to_json(plan) == plan_to_json(again)


def test_invalid_json_is_a_plan_error():
    with pytest.raises(PlanError, match="Invalid JSON"):
        plan_from_json("{not json")


def test_missing_top_level_key_is_a_plan_error():
    data = plan_data()
    del data["intent"]
    with pytest.raises(PlanError, match="Missing key"):
        parse(data)


def test_missing_item_key_is_a_plan_error():
    data = plan_data()
    del data["requirements"][0]["text"]
    with pytest.raises(PlanError, match="Missing key"):
        parse(data)


def test_duplicate_requirement_id_is_a_plan_error():
    data = plan_data()
    data["requirements"][1]["id"] = "R1"
    with pytest.raises(PlanError, match="Duplicate requirement id"):
        parse(data)


def test_duplicate_unit_id_is_a_plan_error():
    data = plan_data()
    data["units"][1]["id"] = "U1"
    with pytest.raises(PlanError, match="Duplicate unit id"):
        parse(data)


def test_unknown_requirement_is_a_plan_error():
    data = plan_data()
    data["units"][0]["requirement_ids"] = ["R9"]
    with pytest.raises(PlanError, match="unknown requirement"):
        parse(data)


def test_unknown_dependency_is_a_plan_error():
    data = plan_data()
    data["units"][1]["depends_on"] = ["U9"]
    with pytest.raises(PlanError, match="unknown unit"):
        parse(data)


def test_dependency_cycle_is_a_plan_error():
    data = plan_data()
    data["units"][0]["depends_on"] = ["U2"]
    with pytest.raises(PlanError, match="cycle"):
        parse(data)


def test_uncovered_requirement_is_a_plan_error():
    data = plan_data()
    data["units"] = data["units"][:1]
    with pytest.raises(PlanError, match="not covered"):
        parse(data)


def test_unit_without_acceptance_is_a_plan_error():
    data = plan_data()
    data["units"][0]["acceptance"] = []
    with pytest.raises(PlanError, match="no acceptance"):
        parse(data)


def test_unknown_status_is_a_plan_error():
    data = plan_data()
    data["units"][0]["status"] = "draft"
    with pytest.raises(PlanError, match="invalid status"):
        parse(data)


def test_open_questions_skip_coverage_and_acceptance_checks():
    data = plan_data()
    data["questions"] = ["Which currency?"]
    data["requirements"].append(
        {"id": "R3", "text": "Export invoices", "acceptance": []}
    )
    data["units"][0]["acceptance"] = []
    plan = parse(data)
    assert plan.questions == ["Which currency?"]
    assert plan.units[0].acceptance == []


def test_unit_order_respects_dependencies_and_original_order_for_ties():
    data = plan_data()
    data["units"] = [
        {
            "id": "U1",
            "title": "First",
            "requirement_ids": ["R1"],
            "depends_on": [],
            "acceptance": ["done"],
        },
        {
            "id": "U2",
            "title": "Second",
            "requirement_ids": ["R1"],
            "depends_on": ["U1"],
            "acceptance": ["done"],
        },
        {
            "id": "U3",
            "title": "Third",
            "requirement_ids": ["R2"],
            "depends_on": [],
            "acceptance": ["done"],
        },
    ]
    plan = parse(data)
    assert unit_order(plan) == ["U1", "U2", "U3"]


def test_markdown_rendering_lists_each_item_and_acceptance():
    plan = parse(plan_data())
    requirements_md = render_requirements_md(plan)
    assert "## R1" in requirements_md
    assert "Create an invoice" in requirements_md
    assert "- [ ] The invoice is saved" in requirements_md
    units_md = render_units_md(plan)
    assert "## U1: Invoice store" in units_md
    assert "Status: planned" in units_md
    assert "- [ ] An invoice can be saved" in units_md


def make_run(tmp_path: Path, content: str = "# Requirements\n") -> Path:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / ARTIFACT_FILES["requirements"]).write_text(content, encoding="utf-8")
    (run_dir / ARTIFACT_FILES["units"]).write_text('{"units": []}\n', encoding="utf-8")
    return run_dir


def load_approvals(run_dir: Path) -> dict:
    return json.loads((run_dir / "approvals.json").read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_approve_then_change_then_approve_again(tmp_path):
    run_dir = make_run(tmp_path, "# Requirements\nSecret text\n")
    assert not is_approved(run_dir, "requirements")
    with pytest.raises(NotApproved, match="not approved yet"):
        require_approved(run_dir, "requirements")

    approve(run_dir, "requirements", approver="Asha", note="read it")
    assert is_approved(run_dir, "requirements")
    require_approved(run_dir, "requirements")
    saved = load_approvals(run_dir)
    record = saved["requirements"]
    assert record["status"] == "approved"
    assert record["approver"] == "Asha"
    assert record["note"] == "read it"
    assert record["sha256"] == sha256(run_dir / ARTIFACT_FILES["requirements"])
    assert "Secret text" not in (run_dir / "approvals.json").read_text(encoding="utf-8")

    (run_dir / ARTIFACT_FILES["requirements"]).write_text(
        "# Requirements\nEdited\n", encoding="utf-8"
    )
    assert not is_approved(run_dir, "requirements")
    assert status(run_dir)["requirements"] == "changed"
    with pytest.raises(NotApproved, match="changed after approval"):
        require_approved(run_dir, "requirements")

    approve(run_dir, "requirements")
    assert is_approved(run_dir, "requirements")
    require_approved(run_dir, "requirements")


def test_reject_records_a_rejection(tmp_path):
    run_dir = make_run(tmp_path)
    reject(run_dir, "units", approver="Bo", note="missing detail")
    assert status(run_dir)["units"] == "rejected"
    assert not is_approved(run_dir, "units")
    with pytest.raises(NotApproved, match="was rejected"):
        require_approved(run_dir, "units")
    saved = load_approvals(run_dir)
    assert saved["units"]["status"] == "rejected"
    assert saved["units"]["note"] == "missing detail"


def test_unknown_artifact_is_refused(tmp_path):
    run_dir = make_run(tmp_path)
    with pytest.raises(ValueError, match="Unknown artifact"):
        approve(run_dir, "design")
    with pytest.raises(ValueError, match="Unknown artifact"):
        reject(run_dir, "design")
    with pytest.raises(ValueError, match="Unknown artifact"):
        require_approved(run_dir, "design")


def test_missing_artifact_file_is_refused(tmp_path):
    run_dir = tmp_path / "empty-run"
    run_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        approve(run_dir, "requirements")
    with pytest.raises(FileNotFoundError):
        reject(run_dir, "units")


def test_status_reports_pending_approved_rejected_and_changed(tmp_path):
    run_dir = make_run(tmp_path)
    assert status(run_dir) == {"requirements": "pending", "units": "pending"}
    approve(run_dir, "requirements")
    reject(run_dir, "units")
    assert status(run_dir) == {"requirements": "approved", "units": "rejected"}
    (run_dir / ARTIFACT_FILES["requirements"]).write_text(
        "changed\n", encoding="utf-8"
    )
    assert status(run_dir) == {"requirements": "changed", "units": "rejected"}


def test_approver_defaults_to_user_then_unknown(tmp_path, monkeypatch):
    run_dir = make_run(tmp_path)
    monkeypatch.setenv("USER", "local-user")
    approve(run_dir, "units")
    assert load_approvals(run_dir)["units"]["approver"] == "local-user"
    monkeypatch.delenv("USER", raising=False)
    reject(run_dir, "requirements")
    assert load_approvals(run_dir)["requirements"]["approver"] == "unknown"


def test_approvals_file_is_valid_json_and_has_no_temp_leftovers(tmp_path):
    run_dir = make_run(tmp_path, "# Requirements\nSecret text\n")
    approve(run_dir, "requirements")
    assert load_approvals(run_dir)["requirements"]["status"] == "approved"
    assert sorted(path.name for path in run_dir.iterdir()) == [
        "approvals.json",
        "requirements.md",
        "units.json",
    ]
