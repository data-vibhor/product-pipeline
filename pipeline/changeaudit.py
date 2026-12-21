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
import json
import re
import tomllib
from pathlib import Path

from pipeline.locks import pins

NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._\-]*)")
SKIP_RE = re.compile(
    r"\bmark\.(?:skip|skipif|xfail)\b|\bpytest\.(?:skip|xfail|importorskip)\(|unittest\.skip|__test__\s*=\s*False"
)
SKIP_DIRS = {".venv", "venv", "node_modules", "__pycache__", ".git"}
INSTALL_SCRIPTS = {"preinstall", "install", "postinstall", "prepare", "prepublish", "preprepare", "postprepare"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.lower())


def _toml(path: Path) -> dict:
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _table(data: object, key: str) -> dict:
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _files(root: Path, pattern: str) -> dict[str, Path]:
    return {
        p.relative_to(root).as_posix(): p for p in sorted(root.rglob(pattern))
        if p.is_file() and not p.is_symlink() and not SKIP_DIRS & set(p.relative_to(root).parts)
    }


def _files_ci(root: Path, name: str) -> dict[str, Path]:
    """Files with this name at any depth, any letter case (macOS ignores case)."""
    want = name.casefold()
    return {
        p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*"))
        if p.name.casefold() == want and p.is_file() and not p.is_symlink()
        and not SKIP_DIRS & set(p.relative_to(root).parts)
    }


REQUIREMENT_PATTERNS = (
    "*requirements*.txt", "*requirements*.in", "constraints*.txt", "constraints*.in",
    "*deps*.txt", "*deps*.in", "*dependencies*.txt", "*dependencies*.in",
)


def requirement_files(root: Path) -> dict[str, Path]:
    """Every requirements-style file at any depth: compile inputs (.in) and constraints too."""
    found: dict[str, Path] = {}
    for pattern in REQUIREMENT_PATTERNS:
        found.update(_files(root, pattern))
    return found


def _header(path: Path) -> str | None:
    try:
        first = path.read_text(errors="ignore").split("\n", 1)[0]
    except OSError:
        return None
    return first if "compile" in first.lower() else None


def _req_lines(path: Path) -> list[str]:
    try:
        text = path.read_text(errors="ignore")
    except OSError:
        return []
    # split on "\n" only: a line holding \x1c or \u2028 stays one (odd) line and fails the strict check
    return [ln.split(" #")[0].strip() for ln in text.split("\n") if ln.strip() and not ln.strip().startswith("#")]


# A requirements line that installs a package from PyPI by name: name, optional extras,
# optional version specifiers, optional environment marker, optional hashes. Nothing else.
PLAIN_REQ_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"  # name
    r"(?:\[[A-Za-z0-9._-]+(?:\s*,\s*[A-Za-z0-9._-]+)*\])?"  # extras
    r"(?:\s*(?:===|==|!=|~=|>=|<=|>|<)\s*[A-Za-z0-9.*+!_-]+"  # first specifier
    r"(?:\s*,\s*(?:===|==|!=|~=|>=|<=|>|<)\s*[A-Za-z0-9.*+!_-]+)*)?"  # more specifiers
    r"(?:\s*;\s*[A-Za-z0-9_.'\" <>=!(),~-]+)?"  # marker
    r"(?:\s+--hash=[a-z0-9]+:[A-Fa-f0-9]+)*$"  # hashes
)
# Files that tell a package tool where to download from or what to run (attacker review 2).
SOURCE_FILES = {
    "uv.toml", "pip.conf", "pip.ini", ".npmrc", ".yarnrc", ".yarnrc.yml", "bunfig.toml", ".pnpmfile.cjs",
    "pnpm-workspace.yaml", ".pypirc", "setup.py", "setup.cfg",
}


def _is_source_line(line: str) -> bool:
    """A requirements line that is anything but a plain PyPI package by name: options
    (--index-url, -e, -r, -f), URLs, VCS, local paths (bare ones too), odd characters."""
    return not PLAIN_REQ_RE.match(line)


def source_changes(before: Path, work: Path) -> list[str]:
    """Changes that move where packages come from or what runs at install time. Each one
    fails the change unless the owner allows protected changes (19 Dec 2026)."""
    out: list[str] = []
    old_projects, new_projects = _files_ci(before, "pyproject.toml"), _files_ci(work, "pyproject.toml")
    for rel in sorted(set(old_projects) | set(new_projects)):
        # every pyproject.toml, at any depth: a nested package's build backend runs at install too
        old_py = _toml(old_projects[rel]) if rel in old_projects else {}
        new_py = _toml(new_projects[rel]) if rel in new_projects else {}
        for key in ("uv", "pdm", "poetry", "hatch", "setuptools", "flit", "maturin"):
            if _table(_table(old_py, "tool"), key) != _table(_table(new_py, "tool"), key):
                out.append(f"{rel} [tool.{key}] changed (package sources, indexes or build settings)")
        if _table(old_py, "build-system") != _table(new_py, "build-system"):
            out.append(f"{rel} [build-system] changed (code that runs at install time)")
    old_specs = set(_pyproject_deps(before).values())
    for spec in sorted(set(_pyproject_deps(work).values()) - old_specs):
        if "@" in spec or "://" in spec:
            out.append(f"pyproject.toml dependency from a URL or path: {spec}")
    old_req, new_req = requirement_files(before), requirement_files(work)
    for rel in sorted(new_req):
        old_lines = set(_req_lines(old_req[rel])) if rel in old_req else set()
        for line in _req_lines(new_req[rel]):
            if _is_source_line(line) and line not in old_lines:
                out.append(f"{rel}: not a plain PyPI package: {line}")
        old_head = _header(old_req[rel]) if rel in old_req else None
        if old_head != _header(new_req[rel]):
            # the regenerate header is a command the pipeline runs with network
            out.append(f"{rel}: regenerate header {'added' if old_head is None else 'changed'}")
    for name in sorted(SOURCE_FILES):
        old_files, new_files = _files_ci(before, name), _files_ci(work, name)
        for rel in sorted(set(old_files) | set(new_files)):
            a = old_files[rel].read_bytes() if rel in old_files else None
            b = new_files[rel].read_bytes() if rel in new_files else None
            if a != b:
                out.append(f"{rel}: package tool settings {'added' if a is None else 'removed' if b is None else 'changed'}")
    old_pkg, new_pkg = _files(before, "package.json"), _files(work, "package.json")
    for rel in sorted(new_pkg):
        old = _json(old_pkg[rel]) if rel in old_pkg else {}
        new = _json(new_pkg[rel])
        old_scripts, new_scripts = _table(old, "scripts"), _table(new, "scripts")
        for name in sorted(INSTALL_SCRIPTS & set(new_scripts)):
            if old_scripts.get(name) != new_scripts.get(name):
                out.append(f"{rel}: install script '{name}' added or changed")
        for key in ("dependencies", "devDependencies", "optionalDependencies"):
            for name, ver in sorted(_table(new, key).items()):
                if _table(old, key).get(name) != ver:
                    out.append(f"{rel}: {key} {name} {ver}")
    return out


def _json(path: Path) -> dict:
    import json

    try:
        data = json.loads(path.read_text(errors="ignore"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def test_setup_changes(before: Path, work: Path) -> list[str]:
    """Changes to files that decide which tests run: conftest.py, pytest settings.
    Matched in any letter case: on macOS pytest would load a Conftest.py (review 5)."""
    out = []
    for pattern in ("conftest.py", "pytest.ini", "tox.ini", "setup.cfg"):
        old, new = _files_ci(before, pattern), _files_ci(work, pattern)
        for rel in sorted(set(old) | set(new)):
            a = old[rel].read_bytes() if rel in old else None
            b = new[rel].read_bytes() if rel in new else None
            if a != b:
                out.append(f"{rel} {'added' if a is None else 'deleted' if b is None else 'changed'}")
    old_py, new_py = _toml(before / "pyproject.toml"), _toml(work / "pyproject.toml")
    if _table(_table(old_py, "tool"), "pytest") != _table(_table(new_py, "tool"), "pytest"):
        out.append("pyproject.toml [tool.pytest] changed")
    return out


def _pyproject_deps(root: Path) -> dict[str, str]:
    path = root / "pyproject.toml"
    if not path.is_file():
        return {}
    data = _toml(path)
    project = _table(data, "project")
    specs = [d for d in _list(project.get("dependencies")) if isinstance(d, str)]
    for group in _table(project, "optional-dependencies").values():
        specs += [g for g in _list(group) if isinstance(g, str)]
    for group in _table(data, "dependency-groups").values():
        specs += [g for g in _list(group) if isinstance(g, str)]
    found = {}
    for spec in specs:
        match = NAME_RE.match(spec)
        if match:
            found[_norm(match.group(1))] = spec.strip()
    return found


def _pinned(root: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for path in _files(root, "requirements*.txt").values():
        found.update(pins(path.read_text(errors="ignore")))
    return found


def dependency_changes(before: Path, work: Path) -> list[str]:
    """Plain lines describing added, removed and changed dependencies, then any change to
    where packages come from (source_changes)."""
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
    new_sources = [ln for p in requirement_files(work).values() for ln in _req_lines(p) if _is_source_line(ln)]
    for name in sorted(new_pins.keys() - old_pins.keys()):
        lines.append(f"new pinned package: {name}=={new_pins[name]}")
    for name in sorted(old_pins.keys() - new_pins.keys()):
        swap = [ln for ln in new_sources if _norm(name) in _norm(ln)]
        if swap:
            lines.append(f"REPLACED: {name}=={old_pins[name]} -> {swap[0]}")
        else:
            lines.append(f"pinned package removed: {name}=={old_pins[name]}")
    for name in sorted(old_pins.keys() & new_pins.keys()):
        if old_pins[name] != new_pins[name]:
            lines.append(f"re-pinned: {name} {old_pins[name]} -> {new_pins[name]}")
    # unpinned names too: "reqeusts" added without a version is a dependency all the same (review 6)
    old_req, new_req = requirement_files(before), requirement_files(work)
    for rel in sorted(new_req):
        old_lines = set(_req_lines(old_req[rel])) if rel in old_req else set()
        for line in _req_lines(new_req[rel]):
            if line not in old_lines and "==" not in line and not _is_source_line(line):
                lines.append(f"added to {rel}: {line}")
    return lines + source_changes(before, work)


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


# Characters that make tools disagree about lines, or hide text from a reader: line
# separators other than \n, and invisible format characters (bidi overrides, zero-width).
LINE_TRICKS = {"\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"}


def _hidden(text: str) -> dict[str, int]:
    import unicodedata

    counts: dict[str, int] = {}
    for i, ch in enumerate(text):
        if ch in "\t\n\r" or (ch == "\ufeff" and i == 0):
            continue
        if ch in LINE_TRICKS or unicodedata.category(ch) in {"Cc", "Cf"}:
            key = f"U+{ord(ch):04X}"
            counts[key] = counts.get(key, 0) + 1
    return counts


def hidden_characters(before: Path, work: Path, changed: list[str]) -> list[str]:
    """Changed text files that gained control, line-separator or invisible characters."""
    out = []
    for rel in changed:
        new = work / rel
        if not new.is_file() or new.is_symlink():
            continue
        try:
            new_text = new.read_bytes().decode()
        except UnicodeDecodeError:
            continue
        old = before / rel
        try:
            old_text = old.read_bytes().decode() if old.is_file() else ""
        except UnicodeDecodeError:
            old_text = ""
        old_counts, new_counts = _hidden(old_text), _hidden(new_text)
        gained = sorted(k for k, n in new_counts.items() if n > old_counts.get(k, 0))
        if gained:
            out.append(f"{rel!r}: {', '.join(gained)}")
    return out


INCLUDE_RE = re.compile(r"^\s*(?:-r|-c|--requirement|--constraint)(?:\s*=?\s*)(\S+)")
# "pip install -r path", "uv pip install -c path" and similar inside CI, Docker, Render and scripts
INSTALL_ARG_RE = re.compile(r"(?:^|\s)(?:-r|-c|--requirement|--constraint)(?:\s+|=)[\"']?([^\s\"';|&)]+)")
INSTALL_LINE_RE = re.compile(r"\b(?:pip3?|uv|pipx|poetry|pdm)\b.*\b(?:install|sync|compile)\b")
INSTALLER_FILES = (".github/**/*.yml", ".github/**/*.yaml", "Dockerfile*", "*.Dockerfile", "render.yaml",
                   "Procfile", "Makefile", "*.sh", "tox.ini", "noxfile.py", ".gitlab-ci.yml", "docker-compose*.yml")


def _rel(root: Path, target: Path) -> str | None:
    """target as a casefolded repo-relative path, or None if it is outside root or unreadable
    (a NUL or other bad byte in a path must not crash a run: review 7)."""
    try:
        return target.resolve().relative_to(root.resolve()).as_posix().casefold()
    except (ValueError, OSError):
        return None


def _include_target(raw: str) -> str:
    return raw.strip().strip("\"'")


def unresolved_includes(root: Path) -> list[str]:
    """Include lines whose target the pipeline cannot know (${VAR}, ~): fail closed (review 6)."""
    out = []
    for rel, path in sorted(requirement_files(root).items()):
        for line in path.read_text(errors="ignore").split("\n"):
            match = INCLUDE_RE.match(line)
            if match and any(ch in _include_target(match.group(1)) for ch in "$%~`"):
                out.append(f"{rel}: {line.strip()}")
    return out


NAMED_REQ_RE = re.compile(r"[\"']([^\"'\n]*\.(?:txt|in))[\"']|([\w./${}-]*[\w-]\.(?:txt|in))\b")
INSTALLER_NAMES = re.compile(
    r"^(?:dockerfile.*|.*\.dockerfile|containerfile|render\.yaml|procfile|makefile|tox\.ini|noxfile\.py|justfile"
    r"|docker-compose.*\.ya?ml|compose\.ya?ml|\.gitlab-ci\.yml|.*\.sh|azure-pipelines\.ya?ml|bitbucket-pipelines\.ya?ml"
    r"|\.travis\.ya?ml|jenkinsfile|taskfile\.ya?ml|\.drone\.ya?ml|appveyor\.ya?ml|\.woodpecker\.ya?ml)$"
)


def _installer_files(root: Path) -> list[Path]:
    out = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if SKIP_DIRS & set(rel.parts) or not path.is_file() or path.is_symlink():
            continue
        in_ci = rel.parts[0].casefold() in {".github", ".circleci", ".buildkite", ".gitlab"}
        if in_ci or INSTALLER_NAMES.match(path.name.casefold()):
            out.append(path)
    return out


def installer_targets(root: Path) -> set[str]:
    """Every .txt or .in file that CI, Docker, Render, a Makefile or any script names, in any
    form (multi-line commands, -rFILE, uv pip sync, scripts in subfolders): a file an
    installer may read is a dependency file (reviews 6 and 7)."""
    found: set[str] = set()
    for path in _installer_files(root):
        for match in NAMED_REQ_RE.finditer(path.read_text(errors="ignore")):
            raw = match.group(1) or match.group(2)
            if raw.startswith(("-r", "-c")):
                raw = raw[2:]  # -rFILE with no space
            for base in (root, path.parent):
                rel = _rel(root, base / _include_target(raw))
                if rel:
                    found.add(rel)
    return found


def included_requirement_files(root: Path) -> set[str]:
    """Every file reached through -r or -c from the repo's requirement files, or installed
    from directly by CI, Docker, Render or a script, followed transitively, as casefolded
    repo-relative paths. Such a file installs packages wherever it sits, so it counts as a
    dependency file even inside an allowed folder (reviews 5 and 6)."""
    seen: set[str] = set(installer_targets(root))
    todo = list(requirement_files(root).values())
    todo += [root / rel for rel in seen if (root / rel).is_file()]
    while todo:
        path = todo.pop()
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            continue
        for line in text.split("\n"):
            match = INCLUDE_RE.match(line)
            if not match:
                continue
            target = path.parent / _include_target(match.group(1))
            rel = _rel(root, target)
            if rel is None:
                continue
            if rel not in seen:
                seen.add(rel)
                if target.is_file():
                    todo.append(target)
    return seen


# Added lines in any .txt or .in file that would make an installer fetch from somewhere else.
INSTALLER_LINE_RE = re.compile(
    r"^\s*(?:-[a-zA-Z]\b|--[a-z][a-z-]+)|^\s*(?:git|hg|svn|bzr)\+|^\s*\S+\s*@\s*\S+://|^\s*(?:https?|file)://\S+\.(?:whl|tar\.gz|zip)\b"
)


def installer_lines(before: Path, work: Path, changed: list[str]) -> list[str]:
    """Added option, VCS or URL lines in .txt/.in files anywhere: harmless in prose, but they
    redirect an installer if any tool reads the file as requirements (review 6)."""
    out = []
    for rel in changed:
        if not rel.casefold().endswith((".txt", ".in")):
            continue
        new = work / rel
        if not new.is_file():
            continue
        old_lines = set((before / rel).read_text(errors="ignore").split("\n")) if (before / rel).is_file() else set()
        for n, line in enumerate(new.read_text(errors="ignore").split("\n"), 1):
            if line not in old_lines and INSTALLER_LINE_RE.search(line):
                out.append(f"{rel!r} line {n}")
    return out


# @path in an instruction file: any non-space characters, "\ " for a space (Claude Code memory docs)
IMPORT_RE = re.compile(r"(?<![\w`@])@((?:\\ |[^\s`])+)")
INSTRUCTION_NAMES = {"claude.md", "claude.local.md", "agents.md", "gemini.md", "agents.override.md", "context.md"}
IMPORT_HOPS = 5  # Claude Code follows up to four hops; one more for safety


def _instruction_files(root: Path) -> list[Path]:
    out = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if SKIP_DIRS & set(rel.parts) or not (path.is_file() or path.is_symlink()):
            continue
        in_claude = ".claude" in {p.casefold() for p in rel.parts[:-1]} and path.suffix.casefold() == ".md"
        if path.name.casefold() in INSTRUCTION_NAMES or in_claude:
            out.append(path)
    return out


def instruction_imports(root: Path) -> set[str]:
    """Files that agent instruction files pull in with @path, followed transitively (Claude
    Code loads them as part of CLAUDE.md), as casefolded repo-relative paths (reviews 5-7).
    Instruction files include .claude/**/*.md and CLAUDE.local.md; a symlinked instruction
    file makes its target an instruction file. Run it on the real repo too, not only the
    copy, since the copy drops .claude, gitignored files and links. Parse only. A path is
    protected whether or not it exists yet."""
    found: set[str] = set()
    frontier: list[Path] = []
    for path in _instruction_files(root):
        if not path.is_symlink():
            frontier.append(path)
            continue
        # a symlinked instruction file: the file it points to is the real instruction file
        rel = _rel(root, path)
        if rel is None:
            continue
        found.add(rel)
        try:
            target = path.resolve()
            if target.is_file():
                found.add(rel)
                frontier.append(target)
        except (OSError, ValueError):
            continue
    for _ in range(IMPORT_HOPS):
        nxt = []
        for path in frontier:
            try:
                text = path.read_text(errors="ignore")
            except (OSError, ValueError):
                continue
            for match in IMPORT_RE.finditer(text):
                raw = match.group(1).replace("\\ ", " ").rstrip(".,;:)]}>\"'")
                if not raw or raw.startswith(("http", "//")) or "\x00" in raw:
                    continue  # web links
                # @~/... is the home folder: protected when it lands inside the repo (review 8)
                target = Path.home() / raw[2:] if raw.startswith("~/") else path.parent / raw
                rel = _rel(root, target)
                if rel is None or rel in found:
                    continue
                found.add(rel)
                try:
                    if target.is_file() and not target.is_symlink():
                        nxt.append(target)
                except (OSError, ValueError):
                    continue
        frontier = nxt
    return found


TEMPLATE_SUFFIXES = (".html", ".htm", ".jinja", ".jinja2", ".j2", ".mako", ".xml", ".svg", ".txt")
# Known template-escape tricks inside {{ }} or {% %}. A denylist: it catches the common forms
# (dunders, |attr, escapes, built-up underscores, config and request objects), not every one
# (review 6). The gate is named for what it is: "no known template escapes".
TEMPLATE_RISK_RE = re.compile(
    r"__|\|\s*attr\b|\\x[0-9a-fA-F]{2}|\\u00|\\[0-7]{3}|[\"']_[\"']\s*[*~]|~\s*[\"']_[\"']"
    r"|\|\s*join\b.*_|\b(?:config|request|self|lipsum|joiner|namespace|cycler|getattr|os|subprocess|popen|import|globals|builtins)\b"
)
EXPRESSION_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|<%.*?%>", re.DOTALL)
# ${...} is a Mako expression, but also every JavaScript template literal, so only in .mako files
MAKO_RE = re.compile(r"\$\{.*?\}", re.DOTALL)


def _expressions(rel: str, text: str) -> list[str]:
    found = EXPRESSION_RE.findall(text)
    if rel.casefold().endswith(".mako"):
        found += MAKO_RE.findall(text)
    return found


def _is_template(rel: str) -> bool:
    low = rel.casefold()
    return low.endswith(TEMPLATE_SUFFIXES) or "templates" in low.split("/")[:-1]


# Tricks with no use in a page at all, checked on every added line of a template file, not
# only inside {{ }}: a "}}" inside a string ends the regex's expression early (review 7).
TEMPLATE_STRONG_RE = re.compile(
    r"__[A-Za-z]\w*__|\|\s*attr\b|\\x[0-9a-fA-F]{2}|\\u00[0-9a-fA-F]{2}|\\U000|\\N\{|\\[0-7]{3}"
    r"|[\"']_[\"']\s*[*~]|~\s*[\"']_[\"']|\.popen\b"
)
# Lines checked for the strong tricks: only those that hold template syntax, so JavaScript
# escapes and page text ("Signature: ____", the word "globals") pass (review 8).
TEMPLATE_LINE_RE = re.compile(r"\{\{|\{%|<%")
# ${ is template syntax only in Mako; elsewhere it is a JavaScript template literal (review 9)
MAKO_LINE_RE = re.compile(r"\{\{|\{%|<%|\$\{")


def template_risks(before: Path, work: Path, changed: list[str]) -> list[str]:
    """Added template expressions that use a known trick to reach Python internals, the
    shell or the app's config. Every file under a templates folder counts, whatever its
    suffix, since an include renders it (review 6)."""
    out = []
    for rel in changed:
        if not _is_template(rel):
            continue
        new = work / rel
        if not new.is_file():
            continue
        old_text = (before / rel).read_text(errors="ignore") if (before / rel).is_file() else ""
        new_text = new.read_text(errors="ignore")
        old_exprs = set(_expressions(rel, old_text))
        for expr in _expressions(rel, new_text):
            if expr not in old_exprs and TEMPLATE_RISK_RE.search(expr):
                out.append(f"{rel!r}: {expr[:80]!r}")
        old_lines = set(old_text.split("\n"))
        for n, line in enumerate(new_text.split("\n"), 1):
            line_re = MAKO_LINE_RE if rel.casefold().endswith(".mako") else TEMPLATE_LINE_RE
            if line not in old_lines and line_re.search(line) and TEMPLATE_STRONG_RE.search(line):
                out.append(f"{rel!r} line {n}")
    return list(dict.fromkeys(out))


# Local data that never belongs in a builder's copy when the owner did not commit it (reviews
# 7 and 9): databases, logs, dumps and backups, and upload or log folders.
DATA_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".db-journal", ".db-wal", ".db-shm", ".log", ".dump", ".bak", ".sql.gz",
                 ".duckdb")
# Documents and sheets: data when the owner never committed them, test fixtures when he did
# (Tavlo commits sample invoice PDFs under evals/cases/).
UNTRACKED_DOC_SUFFIXES = (".xlsx", ".xls", ".parquet", ".pdf", ".pkl", ".pickle", ".docx")
DATA_FOLDERS = {"uploads", "upload", "logs", "media", "instance"}


def is_data_path(rel: str, untracked: bool = True) -> bool:
    """Local data in a file the owner never committed. A committed file is never data here: app
    code under app/uploads/ is code (review 8), a committed sample.db is a fixture (review 9)."""
    parts = [p.casefold() for p in rel.split("/")]
    name = parts[-1]
    if not untracked:
        # committed: the owner put it in the repo on purpose (a test fixture .db or .log), review 9
        return False
    if name.endswith(DATA_SUFFIXES) or re.search(r"\.log\.\d+$|\.(?:sqlite\d?|db)-(?:wal|shm|journal)$", name):
        return True
    return bool(DATA_FOLDERS & set(parts[:-1])) or name.endswith(UNTRACKED_DOC_SUFFIXES)


def hook_warnings(repo: Path) -> list[str]:
    """Commit hooks in the owner's real repo: they run on his git commit (review 7). Read only."""
    out = []
    for name in (".pre-commit-config.yaml", "lefthook.yml", "lefthook.yaml", ".lefthook.yml", ".husky"):
        if (repo / name).exists():
            out.append(name)
    hooks = repo / ".git" / "hooks"
    try:
        out += [f".git/hooks/{p.name}" for p in sorted(hooks.iterdir()) if p.is_file() and not p.name.endswith(".sample")]
    except OSError:
        pass
    return out


# Files the owner's own tools may run or load on the Mac without being asked: hooks and
# tasks (Claude Code, VS Code, git), agent instructions (OpenCode "instructions", CLAUDE.md in
# parent folders). Rather than list each tool's settings (reviews 7 and 8 kept finding one
# more), every repo file that a hidden config, a git hook or an agent config names is
# protected. Parse only.
LOCAL_CONFIG_NAMES = {"opencode.json", "opencode.jsonc", "lefthook.yml", "lefthook.yaml", "package.json",
                      "claude.md", "claude.local.md", "agents.md", "gemini.md", "context.md"}
PATH_TOKEN_RE = re.compile(r"[\w~.$@/-]*[\w-](?:\.[A-Za-z0-9]+)")
IGNORE_FILES = {".gitignore", ".dockerignore", ".gitattributes", ".npmignore", ".prettierignore", ".eslintignore"}
MAX_CONFIG_BYTES = 1_000_000


def _local_configs(repo: Path) -> list[Path]:
    out = []
    for path in sorted(repo.rglob("*")):
        rel = path.relative_to(repo)
        parts = [p.casefold() for p in rel.parts]
        if parts[0] == ".git":
            if not (len(parts) >= 3 and parts[1] == "hooks" and not parts[-1].endswith(".sample")) and parts[1:] != ["config"]:
                continue
        elif SKIP_DIRS & set(rel.parts):
            continue
        hidden = any(p.startswith(".") for p in parts)
        if (hidden or parts[-1] in LOCAL_CONFIG_NAMES) and parts[-1] not in IGNORE_FILES:
            out.append(path)
            if hidden and path.is_symlink() and path.is_dir() and path.resolve() != repo.resolve():
                # rglob does not walk into a linked folder (review 10)
                out += sorted(path.rglob("*"))[:MAX_EXTRA_CONFIGS]
    # agent instructions and settings in folders above the repo also load (reviews 8 and 9)
    home = Path.home().resolve()
    for parent in repo.resolve().parents:
        for name in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "opencode.json", "opencode.jsonc"):
            out.append(parent / name)
        claude = parent / ".claude"
        out += sorted(claude.glob("*.md")) + sorted(claude.glob("settings*.json"))
        out += sorted(claude.glob("rules/**/*.md"))[:MAX_EXTRA_CONFIGS]
        if parent == home:
            # Claude Code auto memory, loaded at session start (review 9)
            out += sorted(claude.glob("projects/*/memory/**/*.md"))[:MAX_EXTRA_CONFIGS]
            out += sorted((parent / ".config" / "opencode").glob("*.json*"))
            break
    return out


MAX_EXTRA_CONFIGS = 300
# Hook commands name the project as $CLAUDE_PROJECT_DIR (the form the Claude Code docs use)
PROJECT_DIR_RE = re.compile(r"\"?\$\{?CLAUDE_PROJECT_DIR\}?\"?")
MODULE_RE = re.compile(r"(?:^|[\s\"'])-m\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)")


def _json_strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _json_strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _json_strings(v)]
    return []


def _config_tokens(path: Path, raw: str) -> list[str]:
    text = PROJECT_DIR_RE.sub(".", raw.replace('\\"', '"'))
    tokens = [t.lstrip("@").strip("'\"") for t in PATH_TOKEN_RE.findall(text)]
    # python -m pkg.module names a file too
    for module in MODULE_RE.findall(text):
        base = module.replace(".", "/")
        tokens += [base + ".py", base + "/__init__.py", base + "/__main__.py"]
    if path.suffix.casefold() in (".json", ".jsonc"):
        # whole JSON strings, so a path with spaces ("docs/agent guide.md") counts (review 9)
        try:
            for value in _json_strings(json.loads(raw)):
                value = PROJECT_DIR_RE.sub(".", value)
                tokens.append(value.strip())
                tokens += [t.lstrip("@").strip("'\"") for t in PATH_TOKEN_RE.findall(value)]
                tokens += [m.replace(".", "/") + ".py" for m in MODULE_RE.findall(value)]
        except ValueError:
            tokens += [m.strip() for m in re.findall(r'"([^"\n]{1,300})"', raw)]
    return tokens


def linked_config_targets(repo: Path) -> set[str]:
    """Where symlinked configs point inside the repo, casefolded (review 10): editing the target
    edits the config. A folder target covers everything under it."""
    out: set[str] = set()
    root = repo.resolve()
    for path in _local_configs(repo):
        try:
            linked = path.is_symlink() or any(
                p.is_symlink() for p in path.parents if p != repo and p.is_relative_to(repo))
        except OSError:
            continue
        rel = _rel(repo, path) if linked else None
        if rel and rel != "." and path.resolve() != root:
            out.add(rel)
    return out


def config_named_files(repo: Path) -> set[str]:
    """Repo files named by a hidden config, a git hook or an agent config of the real repo or
    its parent folders, as casefolded repo-relative paths (reviews 8 and 9). A token match:
    a layer, not a guarantee. The auto-run command list in the report is the mitigation for
    what it misses (decided 21 Dec 2026)."""
    found: set[str] = set()
    for path in _local_configs(repo):
        try:
            # symlinked configs (dotfile managers) are read too, never written (review 9)
            if not path.is_file() or path.stat().st_size > MAX_CONFIG_BYTES:
                continue
            text = path.read_text(errors="ignore")
        except (OSError, ValueError):
            continue
        for token in _config_tokens(path, text):
            if not token or token.startswith(("http", "//")) or "\x00" in token:
                continue
            if token.startswith("~/"):
                candidates = [Path.home() / token[2:]]
            else:
                candidates = [path.parent / token, repo / token]
            for candidate in candidates:
                rel = _rel(repo, candidate)
                try:
                    if rel and candidate.is_file():
                        found.add(rel)
                except (OSError, ValueError):
                    continue
        if "*" in text and path.name.casefold().startswith("opencode"):
            # OpenCode "instructions" may be globs, matched from the repo root
            for pattern in re.findall(r"[\"']([^\"']*\*[^\"']*)[\"']", text):
                try:
                    for hit in repo.glob(pattern.removeprefix("./")):
                        rel = _rel(repo, hit)
                        if rel and hit.is_file():
                            found.add(rel)
                except (ValueError, NotImplementedError):
                    continue
    return found


# Commands the owner's tools run on their own in this repo (decided 21 Dec 2026, option A):
# listed verbatim in the report and by `pipeline apply`, never blocked. A tool running a
# changed file after the owner applied a patch is accepted residual; this makes it visible.
def _load_jsonc(text: str):
    try:
        return json.loads(text)
    except ValueError:
        stripped = re.sub(r"(?m)^\s*//.*$", "", text)
        stripped = re.sub(r",(\s*[}\]])", r"\1", stripped)
        return json.loads(stripped)


def _command_text(entry: dict) -> str:
    cmd = entry.get("command")
    args = entry.get("args")
    text = cmd if isinstance(cmd, str) else ""
    if isinstance(args, list):
        text = " ".join([text, *[a if isinstance(a, str) else json.dumps(a) for a in args]]).strip()
    return text


def autorun_commands(repo: Path) -> list[tuple[str, str]]:
    """(where, command) for every command the owner's tools run on their own in repo: Claude
    Code hooks and status line (repo and parent settings), project, VS Code and OpenCode MCP
    servers, VS Code tasks that run on folder open, VS Code test discovery, and git hooks.
    A config that cannot be read or has an unexpected shape is listed as such. Read only."""
    out: list[tuple[str, str]] = []
    home = Path.home().resolve()
    settings = [repo / ".claude" / n for n in ("settings.json", "settings.local.json")]
    for parent in repo.resolve().parents:
        settings += [parent / ".claude" / n for n in ("settings.json", "settings.local.json")]
        if parent == home:
            break
    readers = [(p, _claude_commands) for p in settings]
    readers += [(repo / ".mcp.json", _mcp_commands), (repo / ".vscode" / "mcp.json", _mcp_commands),
                (repo / "opencode.json", _mcp_commands), (repo / "opencode.jsonc", _mcp_commands),
                (repo / ".vscode" / "tasks.json", _task_commands),
                (repo / ".vscode" / "settings.json", _discovery_commands)]
    for path, reader in readers:
        if not path.is_file():
            continue
        where = _where(repo, path)
        data = _read_json(path)
        try:
            if not isinstance(data, dict):
                raise TypeError("not a JSON object")
            out += reader(where, data)
        except (AttributeError, TypeError):
            out.append((where, "could not be read; check it yourself for commands that run on their own"))
    for hook in hook_warnings(repo):
        out.append((hook, "git hook (pipeline apply turns hooks off; a hand-run git command does not)"))
    try:
        config = (repo / ".git" / "config").read_text(errors="ignore")
    except OSError:
        config = ""
    for value in re.findall(r"(?im)^\s*(?:\[core\]\s*)?hookspath\s*=\s*(.+)$", config):
        out.append((".git/config: core.hooksPath", f"git runs the hooks in {value.strip()}"))
    return out


def _claude_commands(where: str, data: dict) -> list[tuple[str, str]]:
    out = []
    for event, groups in (data.get("hooks") or {}).items():
        for group in groups:
            for hook in group.get("hooks") or []:
                if _command_text(hook):
                    out.append((f"{where}: Claude Code {event} hook", _command_text(hook)))
    status = data.get("statusLine")
    if status and _command_text(status):
        out.append((f"{where}: Claude Code status line", _command_text(status)))
    return out


def _mcp_commands(where: str, data: dict) -> list[tuple[str, str]]:
    out = []
    for key in ("mcpServers", "servers", "mcp"):
        for name, server in (data.get(key) or {}).items():
            cmd = server.get("command")
            text = " ".join(str(c) for c in cmd) if isinstance(cmd, list) else _command_text(server)
            if text:
                out.append((f"{where}: MCP server {name}", text))
    return out


def _task_commands(where: str, data: dict) -> list[tuple[str, str]]:
    tasks = data.get("tasks") or []
    out = []
    for task in tasks:
        if (task.get("runOptions") or {}).get("runOn") != "folderOpen":
            continue
        # per-OS overrides and dependsOn run other commands: show the definitions as written
        if any(k in task for k in ("dependsOn", "osx", "linux", "windows")) or not _command_text(task):
            shown = json.dumps(tasks if "dependsOn" in task else task)
        else:
            shown = _command_text(task)
        out.append((f"{where}: VS Code task on folder open", shown))
    return out


def _discovery_commands(where: str, data: dict) -> list[tuple[str, str]]:
    if data.get("python.testing.pytestEnabled") or data.get("python.testing.unittestEnabled"):
        return [(f"{where}: VS Code test discovery", "pytest --collect-only (imports conftest.py and test files)")]
    return []


def _read_json(path: Path):
    try:
        if not path.is_file() or path.stat().st_size > MAX_CONFIG_BYTES:
            return None
        return _load_jsonc(path.read_text(errors="ignore"))
    except (OSError, ValueError):
        return None


def _where(repo: Path, path: Path) -> str:
    rel = _rel(repo, path)
    return rel or str(path).replace(str(Path.home()), "~", 1)


def autorun_exposure(commands: list[tuple[str, str]], changed: list[str]) -> list[str]:
    """Changed files a listed command could run. Whenever anything runs on its own, every
    changed file that is not plain text counts: guessing from the command missed forms (review 10)."""
    if not commands:
        return []
    return [c for c in changed if not c.casefold().endswith((".md", ".txt", ".rst"))]
