"""doctor --live, 21 Dec 2026: the Claude Code builder could read .env in its folder."""

from pipeline.build import claude_code_command


def test_claude_builder_and_reader_are_denied_env_files():
    for read_only in (False, True):
        cmd = claude_code_command("claude", "claude-code/sonnet", read_only=read_only)
        denied = cmd[cmd.index("--disallowedTools") + 1].split(",")
        assert {"Bash", "Read(**/.env)", "Read(**/*.env)", "Read(**/.env.production)"} <= set(denied)
        assert not any(".example" in rule or rule == "Read(**/.env.*)" for rule in denied)
