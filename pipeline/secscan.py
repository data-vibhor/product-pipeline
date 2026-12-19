"""Security scan gate for `change`: new secrets and new bandit findings fail the change.

Two checks, both on what the change adds, so an app's old findings do not block every
change (CI still scans the whole repo):

- Secrets: added lines of the patch are matched against known key formats (OpenAI, Groq,
  Anthropic, AWS, GitHub, Slack, Google, Stripe, private keys) and against a password or
  secret assigned a long literal. Values are never printed, only the file and the kind.
- Bandit: the changed Python files are scanned before and after the change with the
  pipeline's own bandit. A finding of medium or high severity that is new fails the gate.

If bandit cannot run, the gate fails: a scan that did not run is not a pass.
"""

import json
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path

Runner = Callable[[list[str], Path, int], tuple[int, str]]
BANDIT_TIMEOUT = 300

SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}")),
    ("Groq key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{40,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("Stripe key", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{20,}")),
    # any scheme (postgresql+asyncpg, rediss, amqp, ...) with user:password@ (attacker review 2)
    ("URL with a password", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@'\"]+:[^\s@/'\"]{6,}@")),
    (
        "hard-coded password or secret",  # GENERIC below
        re.compile(
            r"""(?ix)\b[a-z0-9_]*(?:password|passwd|secret|api_?key|token)[a-z0-9_]*"""
            r"""(?:\s*:\s*[\w\[\]., |]+?)?\s*[:=]\s*["']"""
            r"""(?!test|dummy|example|changeme|fake|placeholder|your[-_]|xxx|\*\*\*|<|\{|\$)[^"'\s]{12,}["']"""
        ),
    ),
]


HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def _added_lines(patch: str) -> list[tuple[str, str]]:
    """(file, line) for each line the patch adds.

    Read by hunk structure: a "+++" line is a file header only right after a "---" line
    and outside a hunk, so an added line whose text starts with "++" is still scanned.
    """
    out, current = [], ""
    old_left = new_left = 0
    prev = ""
    # split on "\n" only, as git does (see change.split_lines)
    for line in patch.split("\n"):
        if old_left <= 0 and new_left <= 0:
            match = HUNK_RE.match(line)
            if match:
                old_left = int(match.group(1) or 1)
                new_left = int(match.group(2) or 1)
            elif line.startswith("+++ ") and prev.startswith("--- "):
                current = line[4:].removeprefix("b/")
            prev = line
            continue
        if line.startswith("+"):
            out.append((current, line[1:]))
            new_left -= 1
        elif line.startswith("-"):
            old_left -= 1
        elif line.startswith("\\"):
            continue
        else:
            old_left -= 1
            new_left -= 1
        prev = line
    return out


GENERIC = "hard-coded password or secret"
NOSEC_RE = re.compile(r"#\s*nosec\b", re.IGNORECASE)


def _is_test_file(file: str) -> bool:
    parts = Path(file).parts
    return "tests" in parts or Path(file).name.startswith("test_") or Path(file).name == "conftest.py"


def secret_findings(patch: str) -> list[str]:
    """Real key formats are flagged anywhere. The generic password check skips test files,
    where test logins live."""
    found = []
    for file, line in _added_lines(patch):
        for kind, pattern in SECRET_PATTERNS:
            if kind == GENERIC and _is_test_file(file):
                continue
            if pattern.search(line):
                found.append(f"{file}: added line looks like a {kind} (value not shown)")
                break
        if file.endswith(".py") and NOSEC_RE.search(line):
            found.append(f"{file}: added a '# nosec' comment, which hides findings from the scan")
    return list(dict.fromkeys(found))


def _bandit(files: list[Path], cwd: Path, run: Runner) -> tuple[Counter, str]:
    """Counter of (file, test id) for medium and high findings, or an error message."""
    existing = [str(f.resolve()) for f in files if f.is_file()]
    if not existing:
        return Counter(), ""
    # The working copy is attacker-controlled. `python -I` keeps its folder off sys.path (a
    # planted bandit.py or json.py would run on the Mac otherwise), bandit starts in an empty
    # folder the pipeline owns, reads only the pipeline's ini, and ignores "# nosec".
    with tempfile.TemporaryDirectory(prefix="pipeline-bandit-") as empty:
        ini = Path(empty) / "pipeline.bandit"
        ini.write_text("[bandit]\n")
        cmd = [
            sys.executable, "-I", "-m", "bandit", "-q", "--ini", str(ini), "--ignore-nosec",
            "-f", "json", "--severity-level", "medium", *existing,
        ]
        code, out = run(cmd, Path(empty), BANDIT_TIMEOUT)
    start = out.find("{")
    if code not in (0, 1) or start == -1:
        return Counter(), f"bandit did not run (exit {code}): {out.strip()[-300:]}"
    try:
        results = json.loads(out[start:]).get("results", [])
    except ValueError:
        return Counter(), "bandit output was not readable"
    root = str(cwd.resolve()).rstrip("/") + "/"
    return Counter(
        (r["filename"].removeprefix(root).removeprefix("./"), r["test_id"], r["issue_text"]) for r in results
    ), ""


def bandit_findings(before: Path, work: Path, changed: list[str], run: Runner) -> tuple[list[str], str]:
    """New medium or high bandit findings in the changed Python files, and any error."""
    py = [c for c in changed if c.endswith(".py")]
    if not py:
        return [], ""
    old, err = _bandit([before / c for c in py], before, run)
    if err:
        return [], err
    new, err = _bandit([work / c for c in py], work, run)
    if err:
        return [], err
    added = new - old
    return [f"{file}: {test} {text}" for (file, test, text), n in sorted(added.items()) for _ in range(n)], ""


def scan(patch: str, before: Path, work: Path, changed: list[str], run: Runner) -> tuple[bool, str]:
    secrets = secret_findings(patch)
    bandit, err = bandit_findings(before, work, changed, run)
    problems = secrets + bandit + ([err] if err else [])
    return not problems, "\n".join(problems)
