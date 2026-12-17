"""House rules as automated checks on a generated app (standard library only).

Each rule id matches a line in prompts/house_rules.md. These are static checks, so
they catch missing structure and known bad patterns. They cannot prove behaviour:
tests still do that. A rule marked "error" blocks, a rule marked "warn" is reported.
"""
import ast
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".git", "tests", "static"}
PII_NAMES = {"phone", "email", "customer_name", "customer_phone", "customer_email", "password", "token", "file_content"}
SECRET_RE = re.compile(
    r"""(?i)\b\w*(api[_-]?key|secret|password|token)\w*\s*[:=]\s*["'][A-Za-z0-9_\-/+=.]{12,}["']"""
)
TWO_USERS_RE = re.compile(r"(?i)other[_ ]user|another[_ ]user|second[_ ]user|user_b|user2|someone[_ ]else")


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str  # "error" or "warn"
    where: str
    message: str

    def __str__(self) -> str:
        return f"[{self.severity}] {self.rule} {self.where}: {self.message}"


def _py_files(root: Path, include_tests: bool = False) -> list[Path]:
    skip = SKIP_DIRS - ({"tests"} if include_tests else set())
    return [p for p in root.rglob("*.py") if not skip & set(p.relative_to(root).parts)]


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="ignore")
    except OSError:
        return ""


def _app_text(root: Path) -> str:
    return "\n".join(_read(p) for p in _py_files(root))


def _names_in(node: ast.AST) -> set[str]:
    found: set[str] = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            found.add(n.id.lower())
        elif isinstance(n, ast.Attribute):
            found.add(n.attr.lower())
        elif isinstance(n, ast.keyword) and n.arg:
            found.add(n.arg.lower())
    return found


def _is_log_call(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id == "print"
    if isinstance(f, ast.Attribute) and f.attr in {"debug", "info", "warning", "warn", "error", "exception", "critical"}:
        base = f.value
        name = base.id.lower() if isinstance(base, ast.Name) else ""
        return "log" in name or name in {"logging", "app"}
    return False


def _dep_name(spec: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
    return re.sub(r"[-_.]+", "-", match.group(1)).lower() if match else ""


def _pinned_names(path: Path) -> set[str]:
    names: set[str] = set()
    text = _read(path)
    if re.search(r"^-r\s+requirements\.txt", text, re.MULTILINE) and path.name != "requirements.txt":
        names |= _pinned_names(path.with_name("requirements.txt"))
    for line in text.splitlines():
        if line[:1].isspace() or line.startswith(("#", "-")) or "==" not in line:
            continue
        names.add(_dep_name(line.split("==", 1)[0]))
    return names


def lockfile_findings(root: Path) -> list[Finding]:
    """HR-16: every dependency named in pyproject.toml is pinned in the lock files."""
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        return []
    try:
        project = tomllib.loads(_read(pyproject)).get("project", {})
    except tomllib.TOMLDecodeError:
        return [Finding("HR-16", "error", "pyproject.toml", "does not parse")]
    runtime = {_dep_name(d) for d in project.get("dependencies", [])} - {""}
    dev = {_dep_name(d) for d in project.get("optional-dependencies", {}).get("dev", [])} - {""}
    out: list[Finding] = []
    for filename, wanted in (("requirements.txt", runtime), ("requirements-dev.txt", runtime | dev)):
        path = root / filename
        if not path.exists():
            continue
        missing = sorted(wanted - _pinned_names(path))
        if missing:
            out.append(Finding(
                "HR-16", "error", filename,
                "in pyproject.toml but not pinned here: " + ", ".join(missing)
                + ". Regenerate with uv pip compile",
            ))
    return out


def check_app(root: Path) -> list[Finding]:
    root = Path(root)
    out: list[Finding] = []
    text = _app_text(root)
    models_text = "\n".join(_read(p) for p in _py_files(root) if "model" in p.name.lower())
    tests_text = "\n".join(_read(p) for p in _py_files(root, include_tests=True) if "tests" in p.relative_to(root).parts)

    # HR-01 / HR-02 dependencies
    req = root / "requirements.txt"
    if not req.exists():
        out.append(Finding("HR-01", "error", "requirements.txt", "missing: dependencies must be pinned in requirements.txt"))
    else:
        loose = [ln.strip() for ln in _read(req).splitlines()
                 if ln.strip() and not ln.strip().startswith(("#", "-")) and "==" not in ln]
        if loose:
            out.append(Finding("HR-01", "error", "requirements.txt", "not pinned with ==: " + ", ".join(loose[:5])))
    if not (root / "requirements-dev.txt").exists():
        out.append(Finding("HR-02", "warn", "requirements-dev.txt", "missing: keep test tools in a separate pinned file"))

    # HR-03 / HR-04 soft delete and partial unique keys
    has_delete_route = re.search(r"@\w+\.delete\(", text) is not None
    if has_delete_route and "deleted_at" not in models_text:
        out.append(Finding("HR-03", "error", "models", "a delete route exists but there is no deleted_at column (delete must be soft)"))
    has_unique = "UniqueConstraint(" in models_text or "unique=True" in models_text
    if "deleted_at" in models_text and has_unique and "_where" not in models_text:
        out.append(Finding("HR-04", "error", "models", "unique key with soft delete needs a partial unique index (postgresql_where), or deleted records block reuse"))

    # HR-05 owner isolation test
    if re.search(r"\b(owner_id|user_id)\b", models_text) and not TWO_USERS_RE.search(tests_text):
        out.append(Finding("HR-05", "error", "tests", "no test shows a second user cannot reach the first user's records"))

    # HR-06 personal data in logs, HR-07 silent failures (a `# rulecheck: ok reason` or nosec comment accepts one), HR-12 naive time
    for path in _py_files(root):
        rel = path.relative_to(root).as_posix()
        source = _read(path)
        lines = source.splitlines()
        try:
            tree = ast.parse(source)
        except SyntaxError:
            out.append(Finding("HR-00", "error", rel, "file does not parse"))
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _is_log_call(node):
                bad = sorted(PII_NAMES & _names_in(node))
                if bad:
                    out.append(Finding("HR-06", "error", f"{rel}:{node.lineno}", "log call uses personal data: " + ", ".join(bad)))
            if isinstance(node, ast.ExceptHandler):
                line = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
                if "nosec" in line or "rulecheck: ok" in line:
                    continue  # a stated, reasoned exception
                silent = all(isinstance(s, (ast.Pass, ast.Continue)) for s in node.body)
                broad = node.type is None or (isinstance(node.type, ast.Name) and node.type.id in {"Exception", "BaseException"})
                where = f"{rel}:{node.lineno}"
                if node.type is None:
                    out.append(Finding("HR-07", "error", where, "bare except"))
                elif silent and broad:
                    out.append(Finding("HR-07", "error", where, "broad exception swallowed silently"))
                elif silent:
                    out.append(Finding("HR-07", "warn", where, "exception swallowed silently (narrow, check it is a real fallback)"))
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "now"
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "datetime"
                    and not node.args and not node.keywords):
                out.append(Finding("HR-12", "warn", f"{rel}:{node.lineno}", "datetime.now() without a timezone"))

    # HR-08 hardcoded secrets (app code only)
    for path in _py_files(root):
        for n, line in enumerate(_read(path).splitlines(), 1):
            if SECRET_RE.search(line):
                out.append(Finding("HR-08", "error", f"{path.relative_to(root).as_posix()}:{n}", "looks like a hardcoded secret"))

    # HR-09 amount bounds, HR-10 phone normalisation
    if re.search(r"\bamount\b", text, re.IGNORECASE) and not re.search(r"(?i)MAX_AMOUNT|max_amount|\ble\s*=|\blt\s*=", text):
        out.append(Finding("HR-09", "error", "app", "an amount field exists but no maximum is enforced"))
    if re.search(r"(?i)phone", text) and not re.search(r"(?i)def\s+normali[sz]e_phone", text):
        out.append(Finding("HR-10", "warn", "app", "phone numbers are accepted but never normalised"))

    # HR-13 health endpoint, HR-14 em dashes, HR-15 notes
    if not re.search(r"""["']/health["']""", text):
        out.append(Finding("HR-13", "error", "app", "no /health endpoint"))
    for path in [*_py_files(root), *root.glob("static/**/*")]:
        if path.is_file() and path.suffix in {".py", ".js", ".html"} and "—" in _read(path):
            out.append(Finding("HR-14", "warn", path.relative_to(root).as_posix(), "contains an em dash"))
    if not (root / "NOTES.md").exists():
        out.append(Finding("HR-15", "warn", "NOTES.md", "missing: list any house rule that could not be met"))
    out.extend(lockfile_findings(root))
    return out


def summarize(findings: list[Finding]) -> str:
    errors = sum(f.severity == "error" for f in findings)
    warns = len(findings) - errors
    lines = [str(f) for f in findings]
    lines.append(f"Rule check: {errors} errors, {warns} warnings")
    return "\n".join(lines)
