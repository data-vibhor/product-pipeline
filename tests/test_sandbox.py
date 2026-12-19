import base64
import io
import tarfile

from pipeline import sandbox


class FakeDocker:
    def __init__(self, results=None, have_base=True):
        self.calls, self.results, self.have_base = [], results or {}, have_base

    def __call__(self, cmd, timeout, stdin=None):
        self.calls.append((cmd, stdin))
        if cmd[:2] == ["image", "inspect"]:
            return (0, "") if self.have_base else (1, "No such image")
        joined = " ".join(cmd)
        for key, result in self.results.items():
            if key in joined:
                return result
        return 0, ""


def app(tmp_path, browser=False):
    root = tmp_path / "app"
    (root / "app").mkdir(parents=True)
    (root / "app" / "main.py").write_text("x = 1\n")
    (root / "requirements-dev.txt").write_text("pytest==8.0.0\n")
    if browser:
        (root / "tools").mkdir()
        (root / "tools" / "browser_check.sh").write_text("exit 0\n")
    (root / "link").symlink_to("/etc/passwd")
    return root


def names(tar_bytes):
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tar:
        return {m.name: m for m in tar.getmembers()}


def test_workspace_goes_in_as_a_tar_with_no_links(tmp_path):
    members = names(sandbox.workspace_tar(app(tmp_path)))
    assert "app/main.py" in members and "requirements-dev.txt" in members
    assert "link" not in members  # a symlink never goes in
    assert all(m.uid == 10001 for m in members.values())


def test_gates_install_with_network_then_check_with_none_and_clean_up(tmp_path, monkeypatch):
    monkeypatch.setattr("pipeline.change.check_app", lambda ws: [])
    docker = FakeDocker()
    gates = sandbox.sandbox_gates(app(tmp_path, browser=True), docker)
    assert [g.name for g in gates] == ["environment", "install", "lint", "tests", "browser check", "house rules"]
    assert all(g.ok for g in gates)
    runs = [c for c, _ in docker.calls if c[0] == "run"]
    install, checks = runs[0], runs[1:]
    assert "--network" not in install and install[install.index(sandbox.BASE_TAG) + 1:][:2] == ["sh", "-c"]
    assert docker.calls[[c for c, _ in docker.calls].index(install)][1]  # the tar on stdin
    for cmd in runs:
        for flag in ("--cap-drop", "ALL", "no-new-privileges", "--pids-limit", "--memory", "--user", "gate"):
            assert flag in cmd
        assert "-v" not in cmd and "--volume" not in cmd and "--mount" not in cmd and "--privileged" not in cmd
    for cmd in checks:
        assert cmd[cmd.index("--network") + 1] == "none" and "--rm" in cmd
    assert any(c[:2] == ["rm", "-f"] for c, _ in docker.calls) and any(c[:2] == ["rmi", "-f"] for c, _ in docker.calls)


def test_failures_are_labelled_by_the_step_that_failed(tmp_path, monkeypatch):
    monkeypatch.setattr("pipeline.change.check_app", lambda ws: [])
    install_fail = FakeDocker({"sh -c set -e": (1, "@@step environment\n@@step install\nerror: no such package")})
    gates = sandbox.sandbox_gates(app(tmp_path), install_fail)
    assert [(g.name, g.ok) for g in gates] == [("environment", True), ("install", False)]
    browser_fail = FakeDocker({"sh -c set -e": (1, "@@step environment\n@@step install\n@@step browser-install\nfailed")})
    gates = sandbox.sandbox_gates(app(tmp_path / "b", browser=True), browser_fail)
    assert [(g.name, g.ok) for g in gates][-1] == ("browser check", False)
    tests_fail = FakeDocker({"pytest": (1, "1 failed")})
    gates = sandbox.sandbox_gates(app(tmp_path / "c", browser=True), tests_fail)
    assert "browser check" not in [g.name for g in gates]  # not run when tests fail


def test_no_docker_or_base_image_fails_closed(tmp_path):
    no_base = FakeDocker({"build": (1, "Cannot connect to the Docker daemon")}, have_base=False)
    gates = sandbox.sandbox_gates(app(tmp_path), no_base)
    assert len(gates) == 1 and not gates[0].ok and "Docker daemon" in gates[0].detail


def test_regeneration_brings_back_only_the_named_file(tmp_path):
    work = app(tmp_path)
    content = b"pypdf==6.21.4\n"
    out = f"{sandbox.BEGIN}\n{base64.b64encode(content).decode()}\n{sandbox.END}\n"
    docker = FakeDocker({"compile": (0, out)})
    runner = sandbox.locks_runner(docker)
    cmd = ["uv", "pip", "compile", "pyproject.toml", "-o", "requirements.txt"]
    assert runner(cmd, work, 300)[0] == 0
    assert (work / "requirements.txt").read_bytes() == content
    run_cmd = next(c for c, _ in docker.calls if c[0] == "run")
    assert run_cmd[-len(cmd):] == cmd  # passed as arguments, never pasted into the script
    for bad in ("../etc/passwd", "/tmp/x", "a/b.txt", ""):
        code, msg = runner(["uv", "pip", "compile", "x", "-o", bad], work, 300)
        assert code == 2 and "refused" in msg


def test_bench_runner_runs_pytest_in_a_container_with_no_network(tmp_path):
    req = tmp_path / "req.txt"
    req.write_text("pytest==8.0.0\n")
    docker = FakeDocker()
    runner = sandbox.bench_runner(req, {"SECRET_KEY": "test"}, docker)
    work = app(tmp_path)
    runner(["/Users/v/bench-venv/bin/python", "-m", "pytest", "-q"], work, 300)
    cmd = [c for c, _ in docker.calls if c[0] == "run"][-1]
    assert cmd[cmd.index("--network") + 1] == "none"
    assert cmd[-4:] == ["/venv/bin/python", "-m", "pytest", "-q"]
    assert "SECRET_KEY=test" in cmd


def test_probe_reports_an_open_sandbox():
    assert sandbox.probe(FakeDocker({"python -c": (0, "SANDBOX-OK")}))[0]
    ok, detail = sandbox.probe(FakeDocker({"python -c": (0, "SANDBOX-OPEN network to pypi.org")}))
    assert not ok and "pypi.org" in detail


def junit(cases):
    import base64

    body = "".join(
        f'<testcase classname="tests.test_a" name="{n}">' + ("<skipped/>" if o == "skipped" else "") + "</testcase>"
        for n, o in cases.items()
    )
    xml = f'<?xml version="1.0"?><testsuites><testsuite>{body}</testsuite></testsuites>'
    return f"{sandbox.JUNIT_BEGIN}\n{base64.b64encode(xml.encode()).decode()}\n{sandbox.JUNIT_END}\n"


def test_junit_parsing_refuses_entities_and_reads_outcomes():
    assert sandbox.parse_junit(junit({"t1": "passed", "t2": "skipped"})) == {
        "tests.test_a::t1": "passed", "tests.test_a::t2": "skipped",
    }
    import base64

    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
    out = f"{sandbox.JUNIT_BEGIN}\n{base64.b64encode(bomb).decode()}\n{sandbox.JUNIT_END}"
    assert sandbox.parse_junit(out) is None
    assert sandbox.parse_junit("no report") is None


def test_tests_that_vanish_or_become_skipped_fail_no_tests_lost(tmp_path):
    work = app(tmp_path)
    before = tmp_path / "before"
    before.mkdir()
    (before / "x.py").write_text("x = 1\n")
    after_report = junit({"t1": "passed", "t2": "skipped", "t4": "passed"})
    before_report = junit({"t1": "passed", "t2": "passed", "t3": "failed", "t5": "skipped"})
    docker = FakeDocker({"find /work -mindepth 1 -delete": (0, before_report), "--junitxml": (0, after_report)})
    gates = sandbox.sandbox_gates(work, docker, before=before)
    lost = next(g for g in gates if g.name == "no tests lost")
    assert not lost.ok
    assert "tests.test_a::t2: now skipped" in lost.detail and "tests.test_a::t3: no longer collected" in lost.detail
    assert "t5" not in lost.detail and "t1" not in lost.detail
    before_run = next(c for c in docker.calls if "find /work -mindepth 1 -delete" in " ".join(c[0]))
    assert "--network" in before_run[0] and before_run[1]  # no network, original app sent as tar
    docker2 = FakeDocker({"--junitxml": (0, after_report)})
    sandbox.sandbox_gates(work, docker2, before=before)
    assert not any("find /work" in " ".join(c[0]) for c in docker2.calls)  # original run cached per change


def test_missing_report_fails_closed(tmp_path):
    work = app(tmp_path)
    gates = sandbox.sandbox_gates(work, FakeDocker(), before=tmp_path)
    assert any(g.name == "no tests lost" and not g.ok for g in gates)


def test_a_second_forged_report_or_utf16_report_fails_closed():
    import base64

    good = junit({"t1": "passed"})
    assert sandbox.parse_junit(good) is not None
    assert sandbox.parse_junit(good + junit({"t2": "passed"})) is None  # forged extra block
    xml16 = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY a "b">]><testsuites/>'.encode("utf-16")
    out = f"{sandbox.JUNIT_BEGIN}\n{base64.b64encode(xml16).decode()}\n{sandbox.JUNIT_END}"
    assert sandbox.parse_junit(out) is None
