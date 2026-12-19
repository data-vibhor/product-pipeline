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


def decide(rules, action, resource="*"):
    """OpenCode V2: whole-value wildcards, the last matching rule wins."""
    import fnmatch

    effect = "allow"  # OpenCode's own base policy
    for r in rules:
        if fnmatch.fnmatchcase(action, r["action"]) and fnmatch.fnmatchcase(resource, r["resource"]):
            effect = r["effect"]
    return effect


def test_opencode_rules_are_an_allowlist_for_both_agents():
    cfg = json.loads(build.OPENCODE_BUILDER_CONFIG.read_text())
    assert "permission" not in cfg  # the V1 key, ignored by OpenCode 2
    builder = cfg["agents"][build.OPENCODE_AGENT]["permissions"]
    reader = cfg["agents"][build.OPENCODE_READER]["permissions"]
    for rules in (builder, reader, cfg["permissions"]):
        assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}
        for action in ("shell", "execute", "webfetch", "websearch", "subagent", "skill",
                       "external_directory", "question", "mcp-atlassian_create_issue", "my_server_run"):
            assert decide(rules, action) == "deny", action
        assert decide(rules, "read", "app/main.py") == "allow"
        assert decide(rules, "read", ".env") == "deny"
        assert decide(rules, "read", "config/.env.production") == "deny"
    assert decide(builder, "edit", "app/main.py") == "allow"
    assert decide(builder, "edit", ".opencode/opencode.jsonc") == "deny"
    assert decide(builder, "edit", ".git/config") == "deny"
    assert decide(reader, "edit", "app/main.py") == "deny"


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
    assert json.loads(seen["config"])["agents"]["pipeline-builder"]["permissions"][0]["action"] == "*"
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
    assert "--strict-mcp-config" in cmd and "--mcp-config" not in cmd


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


def test_no_module_starts_an_agent_cli_except_the_locked_runner():
    """The gap of 19 Dec 2026: two modules ran `opencode run` outside the lock-down."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    starts = re.compile(r"""["'](?:opencode|claude)["']\s*,\s*["'](?:run|-p)["']|\[\s*exe\s*,\s*["'](?:run|-p)["']""")
    finds = re.compile(r"""which\(\s*["'](?:opencode|claude)["']""")
    offenders = []
    for path in [*root.glob("pipeline/*.py"), *root.glob("bakeoff/*.py")]:
        if path.name == "build.py":
            continue
        text = path.read_text()
        # doctor may check that a CLI is installed, but never start it
        if starts.search(text) or (path.name != "doctor.py" and finds.search(text)):
            offenders.append(path.name)
    assert offenders == [], f"start agent CLIs only through pipeline.build.run_opencode: {offenders}"


def test_text_only_calls_use_the_reader_agent_that_cannot_edit(tmp_path, monkeypatch):
    from pipeline import llm

    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw["env"]
        seen["config"] = (kw["cwd"] / ".opencode" / "opencode.jsonc").read_text()

        class P:
            returncode, stdout, stderr = 0, '{"issues": []}', ""
        return P()

    monkeypatch.setenv("GROQ_API_KEY", "groq-secret")
    monkeypatch.setattr(build.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(build.subprocess, "run", fake_run)
    assert llm.OpenCodeClient().chat("system", "user") == '{"issues": []}'
    assert seen["cmd"][:5] == ["/bin/opencode", "run", "--standalone", "--agent", "pipeline-reader"]
    assert "GROQ_API_KEY" not in seen["env"]
    reader = json.loads(seen["config"])["agents"]["pipeline-reader"]["permissions"]
    assert decide(reader, "edit", "x.py") == "deny" and decide(reader, "shell") == "deny"


def test_bakeoff_builds_go_through_the_locked_runner(tmp_path, monkeypatch):
    from bakeoff import harness

    calls = []
    monkeypatch.setattr(harness, "run_opencode", lambda model, message, cwd, timeout: calls.append(timeout) or (0, "ok"))
    assert harness.opencode_model_runner("opencode/x", "fix it", tmp_path) == (0, "ok")
    assert calls == [harness.MODEL_TIMEOUT]


def test_claude_code_reader_has_no_edit_tools():
    cmd = build.claude_code_command("/bin/claude", "claude-code/sonnet", read_only=True)
    assert cmd[cmd.index("--tools") + 1] == "Read,Glob,Grep"


def test_mac_notification_text_cannot_become_applescript(monkeypatch):
    from pipeline import autopilot

    seen = {}
    monkeypatch.setattr(autopilot.sys, "platform", "darwin")
    monkeypatch.setattr(autopilot.subprocess, "run", lambda cmd, **kw: seen.setdefault("cmd", cmd))
    evil = 'done" & (do shell script "rm -rf ~") & "'
    autopilot.notify_mac("Pipeline", evil)
    script = " ".join(seen["cmd"][seen["cmd"].index("-e"): seen["cmd"].index("end run") + 1])
    assert "rm -rf" not in script
    assert seen["cmd"][-2:] == [evil, "Pipeline"]


def test_symlinks_are_never_followed_and_new_ones_fail_the_change(tmp_path):
    secret = tmp_path / "outside" / "id_rsa"
    secret.parent.mkdir()
    secret.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    repo = tmp_path / "app"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")
    (repo / "link_in_repo").symlink_to(secret)
    change.copy_repo(repo, tmp_path / "copy")
    # the repo's link is dropped: a builder could otherwise read the key through it
    assert not (tmp_path / "copy" / "link_in_repo").exists() and not (tmp_path / "copy" / "link_in_repo").is_symlink()
    (tmp_path / "copy" / "new_link").symlink_to(secret)
    assert "new_link" not in change.tree_files(tmp_path / "copy")
    assert change.symlinks(tmp_path / "copy") == ["new_link"]


def test_bakeoff_test_runs_get_no_owner_keys(monkeypatch):
    from bakeoff import harness

    monkeypatch.setenv("GROQ_API_KEY", "groq-secret")
    monkeypatch.setenv("DATABASE_URL", "postgres://real")
    env = harness.test_env()
    assert "GROQ_API_KEY" not in env and "DATABASE_URL" not in env
    assert env["SECRET_KEY"] == harness.TEST_ENV["SECRET_KEY"]


def test_browser_check_script_is_protected():
    assert change.protected_changes(["tools/browser_check.sh", "tools/browsercrawl.py", "app/x.py"]) == [
        "tools/browser_check.sh", "tools/browsercrawl.py",
    ]
