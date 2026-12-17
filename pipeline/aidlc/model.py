"""Plan data model for the AI-DLC spec-driven flow."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

UNIT_STATUSES = ("planned", "building", "done", "blocked")

_REQUIREMENT_ID = re.compile(r"^R[1-9][0-9]*$")
_UNIT_ID = re.compile(r"^U[1-9][0-9]*$")


class PlanError(ValueError):
    """Raised when plan text cannot be read or is not a valid plan."""


@dataclass
class Requirement:
    id: str
    text: str
    acceptance: list[str]


@dataclass
class Unit:
    id: str
    title: str
    requirement_ids: list[str]
    depends_on: list[str]
    acceptance: list[str]
    status: str = "planned"


@dataclass
class Plan:
    intent: str
    requirements: list[Requirement]
    units: list[Unit]
    questions: list[str]


def _require(mapping: dict, key: str, where: str):
    if key not in mapping:
        raise PlanError(f"Missing key {key!r} in {where}")
    return mapping[key]


def _as_object(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise PlanError(f"{where} must be an object")
    return value


def _as_string(value, where: str) -> str:
    if not isinstance(value, str):
        raise PlanError(f"{where} must be a string")
    return value


def _as_string_list(value, where: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise PlanError(f"{where} must be a list of strings")
    return list(value)


def _parse_requirement(raw, index: int, seen: set[str]) -> Requirement:
    where = f"requirement {index}"
    item = _as_object(raw, where)
    requirement_id = _as_string(_require(item, "id", where), f"{where} id")
    if not _REQUIREMENT_ID.match(requirement_id):
        raise PlanError(f"Requirement id {requirement_id!r} must look like R1, R2")
    if requirement_id in seen:
        raise PlanError(f"Duplicate requirement id: {requirement_id}")
    seen.add(requirement_id)
    text = _as_string(_require(item, "text", where), f"{where} text")
    acceptance = _as_string_list(
        _require(item, "acceptance", where), f"{where} acceptance"
    )
    return Requirement(requirement_id, text, acceptance)


def _parse_unit(raw, index: int, seen: set[str]) -> Unit:
    where = f"unit {index}"
    item = _as_object(raw, where)
    unit_id = _as_string(_require(item, "id", where), f"{where} id")
    if not _UNIT_ID.match(unit_id):
        raise PlanError(f"Unit id {unit_id!r} must look like U1, U2")
    if unit_id in seen:
        raise PlanError(f"Duplicate unit id: {unit_id}")
    seen.add(unit_id)
    title = _as_string(_require(item, "title", where), f"{where} title")
    requirement_ids = _as_string_list(
        _require(item, "requirement_ids", where), f"{where} requirement_ids"
    )
    depends_on = _as_string_list(
        _require(item, "depends_on", where), f"{where} depends_on"
    )
    acceptance = _as_string_list(
        _require(item, "acceptance", where), f"{where} acceptance"
    )
    status = _as_string(item.get("status", "planned"), f"{where} status")
    if status not in UNIT_STATUSES:
        allowed = ", ".join(UNIT_STATUSES)
        raise PlanError(
            f"Unit {unit_id} has invalid status {status!r}; allowed: {allowed}"
        )
    return Unit(unit_id, title, requirement_ids, depends_on, acceptance, status)


def _topological_unit_ids(units: list[Unit]) -> list[str]:
    index = {unit.id: position for position, unit in enumerate(units)}
    remaining = {unit.id: set(unit.depends_on) for unit in units}
    order: list[str] = []
    while remaining:
        ready = [unit_id for unit_id, deps in remaining.items() if not deps]
        if not ready:
            raise PlanError("Dependency cycle among units: " + ", ".join(remaining))
        unit_id = min(ready, key=index.__getitem__)
        order.append(unit_id)
        del remaining[unit_id]
        for deps in remaining.values():
            deps.discard(unit_id)
    return order


def plan_from_json(text: str) -> Plan:
    """Read and validate a plan from JSON text."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PlanError(f"Invalid JSON: {exc}") from exc

    plan_data = _as_object(data, "plan")
    intent = _as_string(_require(plan_data, "intent", "plan"), "intent")
    questions = _as_string_list(_require(plan_data, "questions", "plan"), "questions")
    raw_requirements = _require(plan_data, "requirements", "plan")
    raw_units = _require(plan_data, "units", "plan")
    if not isinstance(raw_requirements, list):
        raise PlanError("requirements must be a list")
    if not isinstance(raw_units, list):
        raise PlanError("units must be a list")

    requirement_ids: set[str] = set()
    requirements = [
        _parse_requirement(raw, index, requirement_ids)
        for index, raw in enumerate(raw_requirements)
    ]

    unit_ids: set[str] = set()
    units = [_parse_unit(raw, index, unit_ids) for index, raw in enumerate(raw_units)]

    for unit in units:
        for requirement_id in unit.requirement_ids:
            if requirement_id not in requirement_ids:
                raise PlanError(
                    f"Unit {unit.id} names unknown requirement {requirement_id}"
                )
        for dependency in unit.depends_on:
            if dependency not in unit_ids:
                raise PlanError(f"Unit {unit.id} depends on unknown unit {dependency}")

    _topological_unit_ids(units)

    if not questions:
        covered = {
            requirement_id
            for unit in units
            for requirement_id in unit.requirement_ids
        }
        for requirement in requirements:
            if requirement.id not in covered:
                raise PlanError(
                    f"Requirement {requirement.id} is not covered by any unit"
                )
        for unit in units:
            if not unit.acceptance:
                raise PlanError(f"Unit {unit.id} has no acceptance items")

    return Plan(intent, requirements, units, questions)


def plan_to_json(plan: Plan) -> str:
    """Write a plan as JSON with a stable key order."""
    payload = {
        "intent": plan.intent,
        "questions": list(plan.questions),
        "requirements": [
            {
                "id": requirement.id,
                "text": requirement.text,
                "acceptance": list(requirement.acceptance),
            }
            for requirement in plan.requirements
        ],
        "units": [
            {
                "id": unit.id,
                "title": unit.title,
                "requirement_ids": list(unit.requirement_ids),
                "depends_on": list(unit.depends_on),
                "acceptance": list(unit.acceptance),
                "status": unit.status,
            }
            for unit in plan.units
        ],
    }
    return json.dumps(payload, indent=2)


def unit_order(plan: Plan) -> list[str]:
    """Return unit ids in dependency order, keeping input order for ties."""
    return _topological_unit_ids(plan.units)


def render_requirements_md(plan: Plan) -> str:
    """Render requirements as readable markdown with acceptance checklists."""
    lines = ["# Requirements", "", f"Intent: {plan.intent}", ""]
    if plan.questions:
        lines.extend(["## Open questions", ""])
        lines.extend(f"- {question}" for question in plan.questions)
        lines.append("")
    for requirement in plan.requirements:
        lines.extend([f"## {requirement.id}", "", requirement.text, ""])
        lines.extend(f"- [ ] {item}" for item in requirement.acceptance)
        if requirement.acceptance:
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_units_md(plan: Plan) -> str:
    """Render units as readable markdown with acceptance checklists."""
    lines = ["# Units", ""]
    for unit in plan.units:
        requirement_text = ", ".join(unit.requirement_ids) or "none"
        dependency_text = ", ".join(unit.depends_on) or "none"
        lines.extend(
            [
                f"## {unit.id}: {unit.title}",
                "",
                f"Status: {unit.status}",
                f"Requirements: {requirement_text}",
                f"Depends on: {dependency_text}",
                "",
            ]
        )
        lines.extend(f"- [ ] {item}" for item in unit.acceptance)
        if unit.acceptance:
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
