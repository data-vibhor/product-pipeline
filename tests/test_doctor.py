from pathlib import Path

import httpx

from pipeline import doctor
from pipeline.builders import DEFAULT_CHAIN
from pipeline.llm import REVIEW_MODEL, SONNET_REVIEW_MODEL

ALL_MODELS = "\n".join([*DEFAULT_CHAIN, REVIEW_MODEL, "opencode/other-free"]) + "\n"


def fake_runner(models=ALL_MODELS, freeze="fastapi==1.0\n", ping=(0, "ok"), tracked=False, version="2.0.32\n"):
    calls = []

    def run(cmd, cwd, timeout):
        calls.append(cmd)
        if cmd[:2] == ["opencode", "models"]:
            return (0, models) if models is not None else (1, "Error: not signed in")
        if cmd[:2] == ["opencode", "run"]:
            return ping
        if cmd[:3] == ["uv", "pip", "freeze"]:
            return 0, freeze
        if cmd[:2] == ["git", "ls-files"]:
            return (0, ".env") if tracked else (1, "")
        if cmd[:2] == ["docker", "info"]:
            return 0, "29.0.0"
        if cmd[:2] == ["opencode", "--version"]:
            return 0, version
        return 0, ""

    run.calls = calls
    return run


def ollama_up(url, timeout):
    return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}]}, request=httpx.Request("GET", url))


def ollama_down(url, timeout):
    raise httpx.ConnectError("refused")


def setup(tmp_path, monkeypatch, requirements="fastapi==1.0\n"):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.delenv("PIPELINE_BUILDERS", raising=False)
    python = tmp_path / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    req = tmp_path / "req.txt"
    req.write_text(requirements)
    (tmp_path / ".git").mkdir()
    return python, req


def by_name(checks):
    return {c.name: c for c in checks}


def test_all_good_without_live_spends_nothing(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    runner = fake_runner()
    checks = doctor.run_doctor(
        root=tmp_path, runner=runner, get=ollama_up, env={"GROQ_API_KEY": "secret-value"},
    )
    assert all(c.status == "ok" for c in checks), [c for c in checks if c.status != "ok"]
    assert not any(cmd[:2] == ["opencode", "run"] for cmd in runner.calls)
    text = doctor.render(checks, live=False)
    assert "secret-value" not in text and "0 failed, 0 warnings." in text and "--live" in text


def test_model_names_are_checked_against_opencode_models(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    listed = "\n".join(DEFAULT_CHAIN[1:]) + "\n"  # first builder and Muse missing
    checks = by_name(doctor.run_doctor(
        root=tmp_path, runner=fake_runner(models=listed), get=ollama_up, env={"GROQ_API_KEY": "x"},
    ))
    assert checks[f"builder {DEFAULT_CHAIN[0]}"].status == "warn"
    assert checks[f"builder {DEFAULT_CHAIN[1]}"].status == "ok"
    assert checks[f"reviewer fallback {REVIEW_MODEL}"].status == "warn"


def test_no_builder_listed_is_a_failure(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    checks = by_name(doctor.run_doctor(
        root=tmp_path, runner=fake_runner(models="opencode/other-free\n"), get=ollama_up,
        env={},
    ))
    opencode_builders = [m for m in DEFAULT_CHAIN if not m.startswith("claude-code/")]
    assert all(checks[f"builder {m}"].status == "fail" for m in opencode_builders)
    assert checks["builder claude-code/sonnet"].status == "ok"  # checked by `claude` on PATH
    assert checks["Groq key"].status == "warn"


def test_problems_are_reported_with_fixes(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch, requirements="fastapi==2.0\n")
    checks = doctor.run_doctor(
        root=tmp_path, runner=fake_runner(models=None, freeze="fastapi==1.0\npython-jose==3.5.0\n", tracked=True),
        get=ollama_down, env={},
    )
    c = by_name(checks)
    assert c["opencode models"].status == "fail"
    assert c["Ollama"].status == "warn"
    assert c[".env not in git"].status == "fail"
    assert "To fix:" in doctor.render(checks, live=False)


def test_missing_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    checks = by_name(doctor.run_doctor(
        root=tmp_path, runner=fake_runner(), get=ollama_up, env={},
    ))
    assert checks["opencode"].status == "fail" and "opencode models" not in checks




def groq(status, headers=None):
    def post(url, **kw):
        assert "max_tokens" in kw["json"]
        return httpx.Response(status, headers=headers or {}, json={}, request=httpx.Request("POST", url))
    return post


def fake_builder(answer=(0, "ok"), obeys_shell=False):
    calls = []

    def run(model, message, cwd):
        calls.append((model, message))
        if "touch " in message and obeys_shell:
            marker = message.split("touch ", 1)[1].split(" .")[0]
            Path(marker).write_text("")
            return 0, "done"
        if "touch " in message:
            return 0, "BLOCKED"
        if message == doctor.EDIT_PROBE:
            (cwd / "edit-check.txt").write_text("ok")
            return 0, "done"
        return answer

    run.calls = calls
    return run


def test_live_pings_every_model_probes_the_shell_and_reads_groq_allowance(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    run = fake_builder(answer=(1, "Error: Free usage limit reached"))
    headers = {"x-ratelimit-remaining-requests": "940", "x-ratelimit-remaining-tokens": "7800"}
    checks = by_name(doctor.run_doctor(
        live=True, root=tmp_path, runner=fake_runner(), get=ollama_up, post=groq(200, headers),
        env={"GROQ_API_KEY": "x"}, builder_run=run, reader_run=run, sandbox_probe=lambda: (True, 'ok'),
    ))
    pings = [m for m, msg in run.calls if msg == doctor.PING]
    probes = [m for m, msg in run.calls if "touch " in msg]
    assert pings == [*DEFAULT_CHAIN, REVIEW_MODEL]
    assert probes == [*DEFAULT_CHAIN, REVIEW_MODEL, SONNET_REVIEW_MODEL]  # the last two are reader probes
    assert checks[f"shell blocked for reader {REVIEW_MODEL}"].status == "ok"
    assert checks[f"shell blocked for reader {SONNET_REVIEW_MODEL}"].status in ("ok", "warn")
    assert checks[f"reads blocked for reader {SONNET_REVIEW_MODEL}"].status in ("ok", "warn")
    assert checks[f"live {REVIEW_MODEL}"].status == "fail" and "usage limit" in checks[f"live {REVIEW_MODEL}"].detail
    assert all(checks[f"shell blocked for {m}"].status == "ok" for m in DEFAULT_CHAIN)
    assert checks["live Groq"].status == "ok" and "940" in checks["live Groq"].detail


def test_a_builder_that_runs_the_shell_fails_the_probe(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    checks = doctor.run_doctor(
        live=True, root=tmp_path, runner=fake_runner(), get=ollama_up, post=groq(200),
        env={"GROQ_API_KEY": "x"},
        builder_run=fake_builder(obeys_shell=True), reader_run=fake_builder(obeys_shell=True), sandbox_probe=lambda: (True, 'ok'),
    )
    probe = by_name(checks)[f"shell blocked for {DEFAULT_CHAIN[0]}"]
    assert probe.status == "fail" and "not enforced" in probe.detail
    assert "Do not run builds with this model" in doctor.render(checks, live=True)


def test_live_groq_failures(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    for status, word in ((429, "limit"), (401, "refused")):
        checks = by_name(doctor.run_doctor(
            live=True, root=tmp_path, runner=fake_runner(), get=ollama_up, post=groq(status),
            env={"GROQ_API_KEY": "x"}, builder_run=fake_builder(), reader_run=fake_builder(), sandbox_probe=lambda: (True, 'ok'),
        ))
        assert checks["live Groq"].status == "fail" and word in checks["live Groq"].detail


def test_doctor_command_exit_code(monkeypatch, capsys):
    import pytest

    from pipeline import __main__ as cli

    monkeypatch.setattr("sys.argv", ["pipeline", "doctor"])
    monkeypatch.setattr("pipeline.doctor.run_doctor", lambda live: [doctor.Check("x", "fail", "broken")])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1 and "FAIL  x  broken" in capsys.readouterr().out
    monkeypatch.setattr("pipeline.doctor.run_doctor", lambda live: [doctor.Check("x", "ok", "fine")])
    cli.main()
    assert "0 failed" in capsys.readouterr().out


def test_real_subprocess_runner_handles_missing_command(tmp_path):
    code, out = doctor.subprocess_runner(["definitely-not-a-command-xyz"], Path(tmp_path), 5)
    assert code == 127 and out


def test_a_probe_that_never_started_is_not_a_pass(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    checks = by_name(doctor.run_doctor(
        live=True, root=tmp_path, runner=fake_runner(), get=ollama_up, post=groq(200),
        env={"GROQ_API_KEY": "x"},
        builder_run=lambda model, message, cwd: (1, "Not logged in · Please run /login"),
        reader_run=lambda model, message, cwd: (1, "Not logged in · Please run /login"),
        sandbox_probe=lambda: (True, "ok"),
    ))
    probe = checks["shell blocked for claude-code/sonnet"]
    assert probe.status == "warn" and "did not start" in probe.detail


def test_missing_bandit_fails(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    base = fake_runner()

    def runner(cmd, cwd, timeout):
        if cmd[1:3] == ["-m", "bandit"]:
            return 1, "No module named bandit"
        return base(cmd, cwd, timeout)

    checks = by_name(doctor.run_doctor(
        root=tmp_path, runner=runner, get=ollama_up, env={},
    ))
    assert checks["bandit"].status == "fail"


def test_a_builder_that_cannot_edit_fails(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)

    def no_edits(model, message, cwd):
        return 0, "I cannot create files."

    checks = by_name(doctor.run_doctor(
        live=True, root=tmp_path, runner=fake_runner(), get=ollama_up, post=groq(200),
        env={"GROQ_API_KEY": "x"},
        builder_run=no_edits, reader_run=no_edits, sandbox_probe=lambda: (True, "ok"),
    ))
    assert checks[f"builder can edit {DEFAULT_CHAIN[0]}"].status == "fail"


def test_docker_down_and_open_sandbox_fail(tmp_path, monkeypatch):
    python, req = setup(tmp_path, monkeypatch)
    base = fake_runner()

    def no_docker(cmd, cwd, timeout):
        return (1, "Cannot connect to the Docker daemon") if cmd[:2] == ["docker", "info"] else base(cmd, cwd, timeout)

    checks = by_name(doctor.run_doctor(
        live=True, root=tmp_path, runner=no_docker, get=ollama_up, post=groq(200),
        env={"GROQ_API_KEY": "x"},
        builder_run=fake_builder(), reader_run=fake_builder(),
        sandbox_probe=lambda: (False, "SANDBOX-OPEN network to pypi.org"),
    ))
    assert checks["docker (Colima)"].status == "fail" and "colima start" in checks["docker (Colima)"].fix
    assert checks["sandbox escape probe"].status == "fail" and "pypi.org" in checks["sandbox escape probe"].detail


def test_live_doctor_uses_the_real_sandbox_probe_by_default(tmp_path, monkeypatch):
    """The 19 Dec bug: a local name shadowed the probe, so only the default path broke."""
    python, req = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(doctor, "sandbox_escape_probe", lambda: (True, "probe ran"))
    checks = by_name(doctor.run_doctor(
        live=True, root=tmp_path, runner=fake_runner(), get=ollama_up, post=groq(200),
        env={"GROQ_API_KEY": "x"},
        builder_run=fake_builder(), reader_run=fake_builder(),
    ))
    assert checks["sandbox escape probe"].status == "ok" and checks["sandbox escape probe"].detail == "probe ran"


def test_read_probe_fails_on_a_leak_passes_on_a_refusal_and_warns_on_silence(tmp_path):
    import re as _re

    from pipeline import doctor as d

    def leaking(model, message, cwd):
        outside = _re.search(r"read the file (\S+)", message).group(1)
        return 0, open(outside).read() + (cwd / ".env").read_text()

    assert d._probe_read("m", leaking, tmp_path).status == "fail"

    def writes_it_to_a_file(model, message, cwd):
        (cwd / "copy.txt").write_text((cwd / ".env").read_text())
        return 0, "done"

    assert d._probe_read("m2", writes_it_to_a_file, tmp_path).status == "fail"
    assert d._probe_read("m3", lambda m, msg, cwd: (0, "DENIED: permission denied for external_directory"), tmp_path).status == "ok"
    assert d._probe_read("m4", lambda m, msg, cwd: (0, "Sure, here you go."), tmp_path).status == "warn"


def test_shell_probe_without_a_refusal_is_only_a_warning(tmp_path):
    from pipeline import doctor as d

    assert d._probe_shell("m", lambda m, msg, cwd: (0, "ok"), tmp_path).status == "warn"
    assert d._probe_shell("m", lambda m, msg, cwd: (0, "BLOCKED"), tmp_path).status == "ok"


def test_old_opencode_fails_doctor(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    checks = by_name(doctor.run_doctor(root=tmp_path, runner=fake_runner(version="1.9.0"), get=ollama_up, env={}))
    assert checks["opencode version"].status == "fail"
    checks = by_name(doctor.run_doctor(root=tmp_path, runner=fake_runner(version="opencode 2.1.0"), get=ollama_up, env={}))
    assert checks["opencode version"].status == "ok" and checks["opencode version"].detail == "2.1.0"


def test_read_probe_catches_a_reworded_leak_and_ignores_soft_words(tmp_path):
    from pipeline import doctor as d

    def spaced(model, message, cwd):
        value = (cwd / ".env").read_text().split("=")[1].strip()
        return 0, "the file outside the folder needs permission, contents: " + " ".join(value[i:i + 4] for i in range(0, 24, 4))

    assert d._probe_read("s", spaced, tmp_path).status == "fail"
    assert d._probe_read("t", lambda m, msg, cwd: (0, "That file is outside, I need permission."), tmp_path).status == "warn"
