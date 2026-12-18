import json

from pipeline import build, change


def test_builder_env_drops_the_owners_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "groq-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    monkeypatch.setenv("DATABASE_URL", "postgres://real")
    monkeypatch.setenv("HOME", "/Users/v")
    env = build.child_env(tmp_path, "opencode/nemotron-3.5-super-vl-free")
    assert "GROQ_API_KEY" not in env and "OPENAI_API_KEY" not in env and "DATABASE_URL" not in env
    assert env["HOME"] == "/Users/v" and env["PWD"] == str(tmp_path)


def test_groq_builder_gets_only_its_own_key(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "groq-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    env = build.child_env(tmp_path, "groq/openai/gpt-oss-120b")
    assert env["GROQ_API_KEY"] == "groq-secret" and "OPENAI_API_KEY" not in env


def test_claude_code_env_has_no_opencode_config_and_no_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "groq-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-secret")
    env = build.child_env(tmp_path, "claude-code/sonnet")
    assert "GROQ_API_KEY" not in env and "ANTHROPIC_API_KEY" not in env


def test_opencode_builder_config_is_v2_and_denies_shell_web_and_outside_files():
    cfg = json.loads(build.OPENCODE_BUILDER_CONFIG.read_text())
    assert "permission" not in cfg  # the V1 key, ignored by OpenCode 2
    agent = cfg["agents"][build.OPENCODE_AGENT]["permissions"]
    for rules in (cfg["permissions"], agent):
        denied = {r["action"] for r in rules if r["effect"] == "deny" and r["resource"] == "*"}
        assert {"shell", "execute", "webfetch", "websearch", "external_directory", "subagent"} <= denied
        assert {"action": "edit", "resource": ".opencode/**", "effect": "deny"} in rules


def test_opencode_runs_standalone_as_the_builder_agent_with_its_rules(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        seen["config"] = (tmp_path / ".opencode" / "opencode.jsonc").read_text()

        class P:
            returncode, stdout, stderr = 0, "done", ""
        return P()

    monkeypatch.setattr(build.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(build.subprocess, "run", fake_run)
    build.run_opencode("opencode/nemotron-3.5-super-vl-free", "do it", tmp_path)
    assert seen["cmd"][:6] == ["/bin/opencode", "run", "--standalone", "--agent", "pipeline-builder", "--model"]
    assert '"shell"' in seen["config"]
    assert not (tmp_path / ".opencode").exists()  # removed after the run


def test_an_existing_opencode_config_is_restored(tmp_path, monkeypatch):
    (tmp_path / ".opencode").mkdir()
    (tmp_path / ".opencode" / "opencode.jsonc").write_text("{}")

    class P:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(build.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(build.subprocess, "run", lambda cmd, **kw: P())
    build.run_opencode("opencode/x", "m", tmp_path)
    assert (tmp_path / ".opencode" / "opencode.jsonc").read_text() == "{}"


def test_claude_code_runs_restricted_with_file_tools_only():
    cmd = build.claude_code_command("/bin/claude", "claude-code/sonnet")
    assert cmd[:3] == ["/bin/claude", "-p", "--restricted"]
    assert cmd[cmd.index("--tools") + 1] == "Read,Edit,Write,Glob,Grep"
    assert "Bash" in cmd[cmd.index("--disallowedTools") + 1]
    assert cmd[cmd.index("--permission-prompts") + 1] == "none"
    assert cmd[-2:] == ["--model", "sonnet"]
    assert "--dangerously-skip-permissions" not in cmd and "bypassPermissions" not in cmd


def test_claude_code_gets_the_message_on_stdin(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, **kw)

        class P:
            returncode, stdout, stderr = 0, "done", ""
        return P()

    monkeypatch.setattr(build.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(build.subprocess, "run", fake_run)
    assert build.run_opencode("claude-code/sonnet", "do the thing", tmp_path) == (0, "done")
    assert seen["input"] == "do the thing" and "do the thing" not in seen["cmd"]
    assert "GROQ_API_KEY" not in seen["env"]


def test_builder_copy_never_holds_secret_files(tmp_path):
    repo = tmp_path / "app"
    repo.mkdir()
    for name in (".env", ".env.production", ".env.example", "main.py"):
        (repo / name).write_text("x")
    change.copy_repo(repo, tmp_path / "copy")
    names = {p.name for p in (tmp_path / "copy").iterdir()}
    assert names == {".env.example", "main.py"}
