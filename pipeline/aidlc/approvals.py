"""Human approval gates for AI-DLC artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ARTIFACT_FILES = {"requirements": "requirements.md", "units": "units.json"}
APPROVALS_FILE = "approvals.json"


class NotApproved(Exception):
    """Raised when an artifact is missing a current human approval."""


def _artifact_file(run_dir: Path, artifact: str) -> Path:
    try:
        name = ARTIFACT_FILES[artifact]
    except KeyError:
        known = ", ".join(ARTIFACT_FILES)
        raise ValueError(
            f"Unknown artifact: {artifact}. Known artifacts: {known}"
        ) from None
    return run_dir / name


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load(run_dir: Path) -> dict[str, dict]:
    path = run_dir / APPROVALS_FILE
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_atomic(run_dir: Path, records: dict[str, dict]) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    target = run_dir / APPROVALS_FILE
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=run_dir,
            prefix=f".{APPROVALS_FILE}.",
            suffix=".tmp",
            delete=False,
        ) as temp:
            temp_path = Path(temp.name)
            json.dump(records, temp, indent=2, sort_keys=True)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp_path, target)
    except BaseException:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise


def _record(
    run_dir: Path,
    artifact: str,
    record_status: str,
    approver: str | None,
    note: str,
) -> None:
    artifact_path = _artifact_file(run_dir, artifact)
    if not artifact_path.is_file():
        raise FileNotFoundError(f"Artifact file not found: {artifact_path}")
    records = _load(run_dir)
    records[artifact] = {
        "status": record_status,
        "at": _now(),
        "approver": approver or os.environ.get("USER") or "unknown",
        "note": note,
        "sha256": _sha256(artifact_path),
    }
    _write_atomic(run_dir, records)


def approve(
    run_dir: Path,
    artifact: str,
    approver: str | None = None,
    note: str = "",
) -> None:
    """Record a human approval of an artifact."""
    _record(run_dir, artifact, "approved", approver, note)


def reject(
    run_dir: Path,
    artifact: str,
    approver: str | None = None,
    note: str = "",
) -> None:
    """Record a human rejection of an artifact."""
    _record(run_dir, artifact, "rejected", approver, note)


def is_approved(run_dir: Path, artifact: str) -> bool:
    """Return true only for an approved artifact whose hash still matches."""
    if artifact not in ARTIFACT_FILES:
        return False
    record = _load(run_dir).get(artifact)
    if not isinstance(record, dict) or record.get("status") != "approved":
        return False
    artifact_path = run_dir / ARTIFACT_FILES[artifact]
    if not artifact_path.is_file():
        return False
    return record.get("sha256") == _sha256(artifact_path)


def require_approved(run_dir: Path, artifact: str) -> None:
    """Raise NotApproved unless the artifact is approved and unchanged."""
    if artifact not in ARTIFACT_FILES:
        known = ", ".join(ARTIFACT_FILES)
        raise ValueError(f"Unknown artifact: {artifact}. Known artifacts: {known}")
    record = _load(run_dir).get(artifact)
    record_status = record.get("status") if isinstance(record, dict) else None
    if record_status == "rejected":
        raise NotApproved("was rejected")
    if record_status == "approved":
        artifact_path = run_dir / ARTIFACT_FILES[artifact]
        if artifact_path.is_file() and record.get("sha256") == _sha256(artifact_path):
            return
        raise NotApproved(
            f"{ARTIFACT_FILES[artifact]} changed after approval, approve it again"
        )
    raise NotApproved("not approved yet")


def status(run_dir: Path) -> dict[str, str]:
    """Return the approval state of every known artifact."""
    records = _load(run_dir)
    result: dict[str, str] = {}
    for artifact, filename in ARTIFACT_FILES.items():
        record = records.get(artifact)
        record_status = record.get("status") if isinstance(record, dict) else None
        if record_status == "rejected":
            result[artifact] = "rejected"
        elif record_status == "approved":
            artifact_path = run_dir / filename
            current = (
                artifact_path.is_file()
                and record.get("sha256") == _sha256(artifact_path)
            )
            result[artifact] = "approved" if current else "changed"
        else:
            result[artifact] = "pending"
    return result
