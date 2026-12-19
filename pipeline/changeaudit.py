"""Three checks on what a change does beyond its code (decided 19 Dec 2026, from the
attacker's pass over the pipeline):

- Dependencies: every package the change adds, removes or re-pins is listed in the report
  and handed to the reviewer to judge (needed? well known? spelled like a real package?).
  A malicious or typo-squatted package is the easiest way to get code installed.
- Protected files: when the owner allows a change to CI, deploy or rule files, those
  diffs are shown on their own in the report for a line-by-line read, since a hidden
  step there can leak deploy secrets.
- Tests: a change that deletes a test file, lowers the number of tests, or adds skips
  fails, so a builder cannot make the gates pass by weakening them.
"""

import ast
import re
import tomllib
from pathlib import Path

from pipeline.locks import pins

NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._\-]*)")
SKIP_RE = re.compile(r"pytest\.mark\.(?:skip|skipif|xfail)\b|pytest\.(?:skip|xfail)\(|unittest\.skip")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.lower())


def _pyproject_deps(root: Path) -> dict[str, str]:
    path = root / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {}
    project = data.get("project", {})
    specs = list(project.get("dependencies", []))
    for group in project.get("optional-dependencies", {}).values():
        specs += group
    for group in data.get("dependency-groups", {}).values():
        specs += [g for g in group if isinstance(g, str)]
    found = {}
    for spec in specs:
        match = NAME_RE.match(spec)
        if match:
            found[_norm(match.group(1))] = spec.strip()
    return found


def _pinned(root: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted(root.glob("requirements*.txt")):
        found.update(pins(path.read_text(errors="ignore")))
    return found


def dependency_changes(before: Path, work: Path) -> list[str]:
    """Plain lines describing added, removed and changed dependencies."""
    lines = []
    old, new = _pyproject_deps(before), _pyproject_deps(work)
    for name in sorted(new.keys() - old.keys()):
        lines.append(f"added to pyproject.toml: {new[name]}")
    for name in sorted(old.keys() - new.keys()):
        lines.append(f"removed from pyproject.toml: {old[name]}")
    for name in sorted(old.keys() & new.keys()):
        if old[name] != new[name]:
            lines.append(f"changed in pyproject.toml: {old[name]} -> {new[name]}")
    old_pins, new_pins = _pinned(before), _pinned(work)
    for name in sorted(new_pins.keys() - old_pins.keys()):
        lines.append(f"new pinned package: {name}=={new_pins[name]}")
    for name in sorted(old_pins.keys() - new_pins.keys()):
        lines.append(f"pinned package removed: {name}=={old_pins[name]}")
    for name in sorted(old_pins.keys() & new_pins.keys()):
        if old_pins[name] != new_pins[name]:
            lines.append(f"re-pinned: {name} {old_pins[name]} -> {new_pins[name]}")
    return lines


def _test_files(root: Path) -> dict[str, Path]:
    found = {}
    for path in root.rglob("*.py"):
        rel = path.relative_to(root)
        parts = set(rel.parts)
        if parts & {".venv", "venv", "node_modules", "__pycache__"} or path.is_symlink():
            continue
        if "tests" in rel.parts or path.name.startswith("test_") or path.name.endswith("_test.py"):
            found[rel.as_posix()] = path
    return found


def _count_tests(source: str) -> int:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return 0
    return sum(
        1 for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test")
    )


def tests_weakened(before: Path, work: Path) -> tuple[bool, str]:
    """(ok, detail): fails when test files are deleted, tests are removed, or skips are added."""
    old, new = _test_files(before), _test_files(work)
    problems = []
    deleted = sorted(f for f in old if f not in new and not f.endswith(("conftest.py", "__init__.py")))
    if deleted:
        problems.append("test files deleted: " + ", ".join(deleted))
    old_count = sum(_count_tests(p.read_text(errors="ignore")) for p in old.values())
    new_count = sum(_count_tests(p.read_text(errors="ignore")) for p in new.values())
    if new_count < old_count:
        problems.append(f"fewer tests: {old_count} before, {new_count} after")
    old_skips = sum(len(SKIP_RE.findall(p.read_text(errors="ignore"))) for p in old.values())
    new_skips = sum(len(SKIP_RE.findall(p.read_text(errors="ignore"))) for p in new.values())
    if new_skips > old_skips:
        problems.append(f"skips or expected failures added: {old_skips} before, {new_skips} after")
    if problems:
        problems.append("If the task asked for this, check the tests yourself before applying the patch.")
    return not problems, "\n".join(problems)
