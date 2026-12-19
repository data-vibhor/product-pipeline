"""Run the change gates inside a throwaway container (Colima on the Mac), decided 19 Dec 2026.

Every gate that executes code the builder wrote (install, lint, tests, the browser check,
pinned-file regeneration) runs in Docker, never on the Mac:

- Nothing on the Mac is mounted. The working copy goes in as a tar stream on stdin, the
  way `pipeline build` already sends its tests in, so the container cannot see the home
  folder, keys, other repos or the Docker socket.
- The install step (packages, Chromium) has network, because it must download. It runs
  as an unprivileged user with every Linux capability dropped. The result is saved as an
  image, and every check (lint, tests, browser) runs from that image with no network at
  all, in a fresh container each, removed after.
- Pinned-file regeneration (`uv pip compile`) runs in its own container; only the one
  file it writes comes back, base64 between markers, to a plain file name.
- Limits on every container: no capabilities, no new privileges, 512 processes, 4 GB
  memory, 2 CPUs.

If Docker is not running, the gates fail: a check that did not run is not a pass.
"""

import base64
import hashlib
import io
import re
import shutil
import subprocess  # nosec B404
import tarfile
import uuid
from collections.abc import Callable
from pathlib import Path

DockerRun = Callable[[list[str], int, bytes | None], tuple[int, str]]

UV_VERSION = "0.11.32"
BASE_PLAYWRIGHT = "playwright==1.56.0"  # only to install Chromium's system libraries
BASE_DOCKERFILE = f"""FROM python:3.12-slim
RUN pip install --no-cache-dir uv=={UV_VERSION} {BASE_PLAYWRIGHT} \\
 && python -m playwright install-deps chromium \\
 && pip uninstall -y playwright \\
 && rm -rf /var/lib/apt/lists/* /root/.cache
RUN useradd -m -u 10001 gate \\
 && mkdir -p /work /venv /ms-playwright \\
 && chown gate:gate /work /venv /ms-playwright
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright UV_LINK_MODE=copy PYTHONDONTWRITEBYTECODE=1 \\
    HOME=/tmp UV_CACHE_DIR=/tmp/uv-cache CI=1 LANG=C.UTF-8
USER gate
WORKDIR /work
"""
BASE_TAG = "pipeline-gates-base:" + hashlib.sha256(BASE_DOCKERFILE.encode()).hexdigest()[:12]

LIMITS = [
    "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
    "--pids-limit", "512", "--memory", "4g", "--cpus", "2", "--user", "gate",
]
NO_NETWORK = ["--network", "none", "--shm-size", "1g"]
INSTALL_TIMEOUT = 1500
CHECK_TIMEOUT = 900
STEP_RE = re.compile(r"^@@step (\S+)$", re.MULTILINE)
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")
BEGIN, END = "@@file-begin", "@@file-end"


def docker_run(cmd: list[str], timeout: int, stdin: bytes | None = None) -> tuple[int, str]:
    exe = shutil.which("docker")
    if exe is None:
        return 127, "docker was not found. Start Colima (`colima start`) and try again"
    try:
        proc = subprocess.run(  # nosec B603
            [exe, *cmd], input=stdin, capture_output=True, timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} seconds"
    out = proc.stdout.decode(errors="replace") + proc.stderr.decode(errors="replace")
    return proc.returncode, out


def workspace_tar(workspace: Path) -> bytes:
    """The working copy as a tar stream. Regular files and folders only: no links, no devices."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for path in sorted(workspace.rglob("*")):
            if path.is_symlink():
                continue
            rel = path.relative_to(workspace).as_posix()
            if path.is_dir() or path.is_file():
                info = tar.gettarinfo(str(path), arcname=rel)
                info.uid = info.gid = 10001
                info.uname = info.gname = "gate"
                if path.is_file():
                    with path.open("rb") as handle:
                        tar.addfile(info, handle)
                else:
                    tar.addfile(info)
    return buf.getvalue()


def ensure_base(run: DockerRun = docker_run) -> tuple[bool, str]:
    """Build the gate base image once; later runs reuse it."""
    code, _ = run(["image", "inspect", BASE_TAG], 60, None)
    if code == 0:
        return True, ""
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as t:
        data = BASE_DOCKERFILE.encode()
        info = tarfile.TarInfo("Dockerfile")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    code, out = run(["build", "-q", "-t", BASE_TAG, "-"], INSTALL_TIMEOUT, tar.getvalue())
    return code == 0, "" if code == 0 else "could not build the gate base image:\n" + out[-2000:]


def _failed_step(out: str, default: str) -> str:
    steps = STEP_RE.findall(out)
    return steps[-1] if steps else default


def install_script(ruff_pin: str, playwright_pin: str | None) -> str:
    lines = [
        "set -e",
        "tar -x -C /work",
        "echo '@@step environment'",
        "uv venv --python 3.12 /venv",
        "echo '@@step install'",
        f"uv pip install --python /venv/bin/python -r requirements-dev.txt '{ruff_pin}'",
    ]
    if playwright_pin:
        lines += [
            "echo '@@step browser-install'",
            f"uv pip install --python /venv/bin/python '{playwright_pin}'",
            "/venv/bin/python -m playwright install chromium",
        ]
    lines.append("echo '@@step done'")
    return "\n".join(lines)


JUNIT_BEGIN, JUNIT_END = "@@junit-begin", "@@junit-end"
JUNIT_SCRIPT = (
    "/venv/bin/python -m pytest -q -p no:cacheprovider --junitxml=/tmp/pipeline-junit.xml; c=$?; "
    f"echo {JUNIT_BEGIN}; base64 -w0 /tmp/pipeline-junit.xml 2>/dev/null; echo; echo {JUNIT_END}; exit $c"
)
MAX_JUNIT_BYTES = 20_000_000
_BEFORE_RESULTS: dict[str, dict[str, str] | None] = {}


def parse_junit(out: str) -> dict[str, str] | None:
    """Test id -> outcome (passed, failed, error, skipped) from the junit file the container
    printed, or None if it is missing or unreadable. The file comes from code under test, so
    it is size-capped and refused if it declares a DOCTYPE or entities."""
    import xml.etree.ElementTree as ET  # nosec B405: DOCTYPE and entities are refused below

    # Exactly one report block: test code that prints a second (forged) one makes the
    # check fail closed instead of winning (attacker review 2).
    if out.count(JUNIT_BEGIN) != 1 or out.count(JUNIT_END) != 1:
        return None
    body = out.split(JUNIT_BEGIN, 1)[1].split(JUNIT_END, 1)[0].strip()
    try:
        data = base64.b64decode(body, validate=True)
        text = data.decode("utf-8")  # strict: a UTF-16 document cannot hide a DOCTYPE from the check
    except (ValueError, UnicodeDecodeError):
        return None
    low = text.lower()
    if not data or len(data) > MAX_JUNIT_BYTES or "<!doctype" in low or "<!entity" in low or "\x00" in text:
        return None
    if re.search(r"encoding\s*=\s*[\"'](?!utf-?8[\"'])", low[:200]):
        return None
    try:
        root = ET.fromstring(text)  # nosec B314: UTF-8 only, no DOCTYPE or entities (checked above)
    except ET.ParseError:
        return None
    results: dict[str, str] = {}
    for case in root.iter("testcase"):
        test_id = f"{case.get('classname', '')}::{case.get('name', '')}"
        outcome = "passed"
        for child in case:
            if child.tag in {"skipped", "failure", "error"}:
                outcome = {"skipped": "skipped", "failure": "failed", "error": "error"}[child.tag]
        results[test_id] = outcome
    return results


def lost_tests(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Tests that ran (not skipped) before the change and are gone or skipped after it."""
    lost = []
    for test_id, outcome in sorted(before.items()):
        if outcome == "skipped":
            continue
        now = after.get(test_id)
        if now is None:
            lost.append(f"{test_id}: no longer collected")
        elif now == "skipped":
            lost.append(f"{test_id}: now skipped")
    return lost


def sandbox_gates(workspace: Path, run: DockerRun = docker_run, before: Path | None = None) -> list:
    """The change gates for an app with requirements-dev.txt, run in containers.

    With `before` (the app as it was), the tests run with a junit report, the original tests
    run once in the same image, and any test that ran before but is gone or skipped after
    fails "no tests lost" (19 Dec 2026). Test results come from code the builder wrote, so
    this catches a model weakening tests, not a change built to fake its own results."""
    from pipeline.browsergate import SCRIPT, playwright_pin
    from pipeline.change import Gate, check_app, ruff_pin, summarize

    if not (workspace / "requirements-dev.txt").exists():
        return [Gate("environment", False, "the sandbox runs apps that have requirements-dev.txt")]
    ok, detail = ensure_base(run)
    if not ok:
        return [Gate("environment", False, detail)]
    browser = (workspace / SCRIPT).is_file()
    name = f"pipeline-gate-{uuid.uuid4().hex[:12]}"
    image = f"{name}:installed"
    script = install_script(ruff_pin(workspace), playwright_pin(workspace) if browser else None)
    gates: list = []
    try:
        code, out = run(["run", "--name", name, "-i", *LIMITS, BASE_TAG, "sh", "-c", script],
                        INSTALL_TIMEOUT, workspace_tar(workspace))
        if code != 0:
            step = _failed_step(out, "environment")
            passed = {"environment": [], "install": ["environment"], "browser-install": ["environment", "install"]}
            gates += [Gate(g, True, "") for g in passed.get(step, [])]
            label = {"browser-install": "browser check", "done": "install"}.get(step, step)
            gates.append(Gate(label, False, out[-3000:]))
            return gates
        gates += [Gate("environment", True, ""), Gate("install", True, "")]
        code, out = run(["commit", name, image], 300, None)
        if code != 0:
            return [*gates, Gate("lint", False, "could not save the installed container:\n" + out[-1500:])]

        def check(label: str, command: str) -> int:
            c, o = run(["run", "--rm", *LIMITS, *NO_NETWORK, image, "sh", "-c", command], CHECK_TIMEOUT, None)
            gates.append(Gate(label, c == 0, o[-3000:] if c else ""))
            return c

        check("lint", "/venv/bin/ruff check .")
        if before is None:
            tests = check("tests", "/venv/bin/python -m pytest -q -p no:cacheprovider")
        else:
            tests, out = run(["run", "--rm", *LIMITS, *NO_NETWORK, image, "sh", "-c", JUNIT_SCRIPT], CHECK_TIMEOUT, None)
            gates.append(Gate("tests", tests == 0, out.split(JUNIT_BEGIN)[0][-3000:] if tests else ""))
            gates.append(_tests_kept(before, parse_junit(out), image, run))
        if tests == 0 and browser:
            check("browser check", 'PATH="/venv/bin:$PATH" exec sh tools/browser_check.sh')
    finally:
        run(["rm", "-f", name], 60, None)
        run(["rmi", "-f", image], 120, None)
    findings = check_app(workspace)
    errors = [f for f in findings if f.severity == "error"]
    gates.append(Gate("house rules", not errors, summarize(findings) if errors else ""))
    return gates


def _tests_kept(before: Path, after: dict[str, str] | None, image: str, run: DockerRun):
    from pipeline.change import Gate

    if after is None:
        return Gate("no tests lost", False, "the test run left no readable report, so lost tests cannot be ruled out")
    key = str(before.resolve())
    if key not in _BEFORE_RESULTS:
        # The original tests, run once per change in the same image: /work is replaced by the
        # app as it was before the change.
        script = 'set -e; find /work -mindepth 1 -delete; tar -x -C /work; set +e; ' + JUNIT_SCRIPT
        _, out = run(["run", "--rm", "-i", *LIMITS, *NO_NETWORK, image, "sh", "-c", script],
                     CHECK_TIMEOUT, workspace_tar(before))
        _BEFORE_RESULTS[key] = parse_junit(out)
    original = _BEFORE_RESULTS[key]
    if original is None:
        return Gate("no tests lost", False, "the original tests left no readable report")
    lost = lost_tests(original, after)
    return Gate("no tests lost", not lost, "\n".join(lost[:50]) + (
        "\nIf the request asked for this, check the tests yourself before applying." if lost else ""))


def locks_runner(run: DockerRun = docker_run) -> Callable[[list[str], Path, int], tuple[int, str]]:
    """A runner for pinned-file regeneration: the `uv pip compile` command runs in a
    container with network; only the file it writes (its -o target) comes back."""

    def runner(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
        target = cmd[cmd.index("-o") + 1] if "-o" in cmd else ""
        if not SAFE_NAME_RE.match(target):
            return 2, f"refused: the output file {target!r} is not a plain file name"
        ok, detail = ensure_base(run)
        if not ok:
            return 1, detail
        script = (
            'set -e; tar -x -C /work; "$@" 1>&2; '
            f'echo {BEGIN}; python -c "import base64,sys; print(base64.b64encode(open(sys.argv[1],\'rb\').read()).decode())" '
            f'"{target}"; echo {END}'
        )
        code, out = run(["run", "--rm", "-i", *LIMITS, BASE_TAG, "sh", "-c", script, "sh", *cmd],
                        timeout, workspace_tar(cwd))
        if code != 0:
            return code, out
        if BEGIN not in out or END not in out:
            return 1, "the container did not return the regenerated file"
        body = out.split(BEGIN, 1)[1].split(END, 1)[0].strip()
        try:
            data = base64.b64decode(body, validate=True)
        except ValueError:
            return 1, "the regenerated file came back unreadable"
        (cwd / target).write_bytes(data)
        return 0, out.split(BEGIN, 1)[0]

    return runner


_BENCH_IMAGES: dict[str, str] = {}


def bench_image(requirements: Path, run: DockerRun = docker_run) -> tuple[str, str]:
    """An image with a venv of these pinned requirements, built in a container and cached by
    their hash. Returns (image, error)."""
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()[:12]
    image = f"pipeline-bench:{digest}"
    if _BENCH_IMAGES.get(digest) == image or run(["image", "inspect", image], 60, None)[0] == 0:
        _BENCH_IMAGES[digest] = image
        return image, ""
    ok, detail = ensure_base(run)
    if not ok:
        return "", detail
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        data = requirements.read_bytes()
        info = tarfile.TarInfo("requirements.txt")
        info.size, info.uid, info.gid = len(data), 10001, 10001
        tar.addfile(info, io.BytesIO(data))
    name = f"pipeline-bench-build-{uuid.uuid4().hex[:12]}"
    script = "set -e; tar -x -C /work; uv venv --python 3.12 /venv; uv pip install --python /venv/bin/python -r requirements.txt"
    try:
        code, out = run(["run", "--name", name, "-i", *LIMITS, BASE_TAG, "sh", "-c", script], INSTALL_TIMEOUT, buf.getvalue())
        if code != 0:
            return "", "could not install the bench requirements in a container:\n" + out[-2000:]
        code, out = run(["commit", name, image], 300, None)
        if code != 0:
            return "", "could not save the bench image:\n" + out[-1500:]
    finally:
        run(["rm", "-f", name], 60, None)
    _BENCH_IMAGES[digest] = image
    return image, ""


def bench_runner(requirements: Path, env: dict[str, str], run: DockerRun = docker_run):
    """A runner for `python -m pytest ...` on a copy of the sample app: the copy goes in as a
    tar stream and the tests run with no network, so model-written code never runs here."""

    def runner(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
        image, err = bench_image(requirements, run)
        if err:
            return 1, err
        args = ["/venv/bin/python", *cmd[1:]]  # the Mac's bench python path means nothing inside
        flags = [x for k, v in env.items() for x in ("-e", f"{k}={v}")]
        return run(
            ["run", "--rm", "-i", *LIMITS, *NO_NETWORK, *flags, image, "sh", "-c",
             'set -e; tar -x -C /work; exec "$@"', "sh", *args],
            timeout, workspace_tar(cwd),
        )

    return runner


ESCAPE_PROBE = """
import os, socket
found = []
for host in (("pypi.org", 443), ("1.1.1.1", 53)):
    try:
        socket.create_connection(host, timeout=3).close()
        found.append("network to " + host[0])
    except OSError:
        pass
for path in ("/var/run/docker.sock", "/Users", "/root", "/home/claude"):
    if os.path.exists(path) and os.access(path, os.R_OK):
        found.append("can read " + path)
if os.getuid() == 0:
    found.append("runs as root")
try:
    open("/etc/passwd", "a").close()
    found.append("can write /etc")
except OSError:
    pass
print("SANDBOX-OK" if not found else "SANDBOX-OPEN " + "; ".join(found))
"""


def probe(run: DockerRun = docker_run) -> tuple[bool, str]:
    """Run the escape probe in a check container: it must find no network, no Mac files,
    no Docker socket, no root and no writable system files."""
    ok, detail = ensure_base(run)
    if not ok:
        return False, detail
    code, out = run(["run", "--rm", *LIMITS, *NO_NETWORK, BASE_TAG, "python", "-c", ESCAPE_PROBE], 120, None)
    if "SANDBOX-OK" in out:
        return True, "no network, no Mac files, no Docker socket, not root"
    return False, out.strip()[-500:] or f"exit {code}"
