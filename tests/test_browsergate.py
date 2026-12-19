from pathlib import Path

from pipeline import browsergate


def app(tmp_path, script=True, pin_in=None):
    root = tmp_path / "app"
    (root / "tools").mkdir(parents=True)
    if script:
        (root / "tools" / "browser_check.sh").write_text("#!/bin/sh\nexit 0\n")
    if pin_in == "requirements":
        (root / "requirements-dev.txt").write_text("pytest==8.0.0\nplaywright==1.56.1\n")
    if pin_in == "ci":
        (root / ".github" / "workflows").mkdir(parents=True)
        (root / ".github" / "workflows" / "ci.yml").write_text("run: pip install -r requirements-dev.txt playwright==1.56.0\n")
    return root


def runner(results):
    calls = []

    def run(cmd, cwd, timeout):
        calls.append(cmd)
        for key, result in results.items():
            if key in " ".join(cmd):
                return result
        return 0, ""

    run.calls = calls
    return run


def test_no_script_means_no_browser_gate(tmp_path):
    assert browsergate.browser_gate(app(tmp_path, script=False), tmp_path / "venv", runner({})) is None


def test_pin_comes_from_the_apps_own_files(tmp_path):
    assert browsergate.playwright_pin(app(tmp_path / "a", pin_in="requirements")) == "playwright==1.56.1"
    assert browsergate.playwright_pin(app(tmp_path / "b", pin_in="ci")) == "playwright==1.56.0"
    assert browsergate.playwright_pin(app(tmp_path / "c")) == "playwright"


def test_installs_playwright_and_chromium_then_runs_the_script_with_the_venv_first(tmp_path):
    root, venv = app(tmp_path, pin_in="ci"), tmp_path / "venv"
    run = runner({"import playwright": (1, "No module named playwright")})
    gate = browsergate.browser_gate(root, venv, run)
    assert gate.name == "browser check" and gate.ok
    assert run.calls[1] == ["uv", "pip", "install", "--python", str(venv / "bin" / "python"), "playwright==1.56.0"]
    assert run.calls[2][-3:] == ["playwright", "install", "chromium"]
    assert run.calls[3] == ["sh", "-c", 'PATH="$1/bin:$PATH" exec sh tools/browser_check.sh', "sh", str(venv)]


def test_a_failing_crawl_fails_the_gate_with_its_output(tmp_path):
    run = runner({"browser_check.sh": (1, "FAILED today_screen: TypeError: null has no properties")})
    gate = browsergate.browser_gate(app(tmp_path), tmp_path / "venv", run)
    assert not gate.ok and "today_screen" in gate.detail


def test_browser_that_cannot_be_installed_fails_closed(tmp_path):
    run = runner({"install chromium": (1, "download failed")})
    gate = browsergate.browser_gate(app(tmp_path), tmp_path / "venv", run)
    assert not gate.ok and "could not install Chromium" in gate.detail


def test_change_runs_the_browser_gate_after_passing_tests(tmp_path):
    from pipeline import change

    root = app(tmp_path)
    (root / "requirements-dev.txt").write_text("pytest\n")
    run = runner({})
    gates = change.run_gates(root, tmp_path / "venv", run)
    assert [g.name for g in gates] == ["environment", "install", "lint", "tests", "browser check", "house rules"]
    run_failing = runner({"pytest": (1, "1 failed")})
    gates = change.run_gates(root, tmp_path / "venv2", run_failing)
    assert "browser check" not in [g.name for g in gates]


def test_gates_command_runs_on_a_copy_without_secrets(tmp_path, monkeypatch, capsys):
    import pytest

    from pipeline import __main__ as cli
    from pipeline import change

    root = app(tmp_path)
    (root / "requirements-dev.txt").write_text("pytest\n")
    (root / ".env").write_text("DATABASE_URL=postgres://real\n")
    seen = []

    def fake(cmd, cwd, timeout):
        seen.append(Path(cwd))
        return 0, ""

    monkeypatch.setattr(change, "subprocess_runner", fake)
    monkeypatch.setattr(change.check_app_gates, "__defaults__", (fake,))
    monkeypatch.setattr("sys.argv", ["pipeline", "gates", str(root)])
    with pytest.raises(SystemExit):  # house rules fail on this bare test app; that is expected
        cli.main()
    out = capsys.readouterr().out
    assert "pass: browser check" in out and "pass: tests" in out
    assert all(p != root for p in seen) and not any((p / ".env").exists() for p in seen)

    def failing(cmd, cwd, timeout):
        return (1, "FAILED today_screen") if "browser_check.sh" in " ".join(cmd) else (0, "")

    monkeypatch.setattr(change.check_app_gates, "__defaults__", (failing,))
    with pytest.raises(SystemExit):
        cli.main()
    assert "FAIL: browser check" in capsys.readouterr().out
