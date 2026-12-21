import os
import shutil
import subprocess  # nosec B404
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from pathlib import Path

from pipeline import state as st
from pipeline import usage
from pipeline.constraints import CONSTRAINTS_FILE

MODEL = "opencode/nemotron-3-ultra-free"
TIMEOUT_SECONDS = 1200
REFERENCE_FILES = {"PRD.md", "constraints.md"}
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", ".git")

Runner = Callable[[str, Path], tuple[int, str]]
HOUSE_RULES_FILE = Path(__file__).resolve().parent.parent / "prompts" / "house_rules.md"


def house_rules() -> str:
    """Engineering rules every builder and fixer must follow (prompts/house_rules.md)."""
    return HOUSE_RULES_FILE.read_text().strip() if HOUSE_RULES_FILE.exists() else ""


def default_workspace_root() -> Path:
    override = os.environ.get("PIPELINE_WORKSPACES")
    return Path(override) if override else Path.home() / "pipeline-workspaces"


def inside_git_repo(path: Path) -> bool:
    path = path.resolve()
    return any((p / ".git").exists() for p in [path, *path.parents])


# Builders get a minimal environment (decided 18 Dec 2026): what a CLI needs to start and
# find its own login, plus the one provider key its model needs. Never the owner's other
# keys, which the pipeline loads from .env into its own process.
BUILDER_ENV_KEYS = (
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TERM", "TMPDIR",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
)
PROVIDER_KEYS = {"groq/": ("GROQ_API_KEY",)}
# OpenCode `run` has no flag to deny tools. Each call runs with --standalone (its own
# server, started with the stripped environment below, not the background service) as a
# pipeline agent whose rules this file puts in the working folder for the run. The rules
# are an ALLOWLIST (decided 19 Dec 2026): every action denied, then read/glob/grep (and
# edit, for the builder) allowed inside the folder. So shell, web, subagents, skills and
# any MCP tool from the owner's own OpenCode config stay denied, including tools added
# later. No .env reads, no edits to OpenCode config or .git. OpenCode 2 format; the V1
# format is ignored by OpenCode 2. `pipeline doctor --live` probes it on the machine.
OPENCODE_BUILDER_CONFIG = Path(__file__).resolve().parent / "opencode_builder.json"
OPENCODE_AGENT = "pipeline-builder"
OPENCODE_READER = "pipeline-reader"  # text-only calls: reviewer fallback, red team
PROJECT_CONFIG = Path(".opencode") / "opencode.jsonc"
CLAUDE_CODE_PREFIX = "claude-code/"
# Claude Code (last-resort builder): --restricted removes the shell and other code-running
# tools and keeps file tools inside the working folder; --tools lists the only tools it gets.
CLAUDE_CODE_TOOLS = "Read,Edit,Write,Glob,Grep"
# Read rules for env files (doctor --live, 21 Dec 2026: the builder read .env in its folder).
# Named one by one because a .env.* rule would also hide .env.example, which builds may edit.
CLAUDE_CODE_SECRET_READS = tuple(f"Read(**/{name})" for name in (
    ".env", "*.env", ".envrc", ".env.local", ".env.*.local", ".env.dev", ".env.development",
    ".env.test", ".env.staging", ".env.prod", ".env.production",
))
CLAUDE_CODE_DENIED = ",".join(("Bash", "WebFetch", "WebSearch", *CLAUDE_CODE_SECRET_READS))

# Files that make an agent CLI load settings, hooks, plugins, agents or MCP servers from the
# folder it works in. OpenCode auto-loads .opencode/plugins/*.js and Claude Code runs hooks
# from .claude/settings.json, so a poisoned repo could run code on the Mac through them.
# The builder's copy never holds them and run_opencode refuses to start where any exists
# (Phase 3, 19 Dec 2026). AGENTS.md and CLAUDE.md are only text, so they stay.
# .agents: OpenCode loads skills from it (config/discovery.ts); .gemini and .codex: other
# agent CLIs' project settings, which can start MCP servers (attacker review 2).
AGENT_CONFIG_NAMES = frozenset({
    ".opencode", "opencode.json", "opencode.jsonc", ".claude", ".mcp.json", ".agents", ".gemini", ".codex",
})
# In folders above the working folder, ~/.opencode holds the OpenCode binary, so only
# entries that change what OpenCode loads count there.
PARENT_OPENCODE_ENTRIES = ("opencode.json", "opencode.jsonc", "plugins", "plugin", "agent", "agents", "tool", "tools")


def _entries(folder: Path) -> list[Path]:
    try:
        return list(folder.iterdir())
    except OSError:
        return []


def agent_config_in(cwd: Path) -> list[str]:
    """Agent config an agent CLI would load if started in cwd: anywhere inside it, or above it.

    Names are compared casefolded: macOS file names ignore case, so `.OpenCode` is `.opencode`.
    """
    cwd = Path(cwd).resolve()
    found: list[str] = []
    for folder, dirs, files in os.walk(cwd):
        for name in sorted(dirs + files):
            if name.casefold() in AGENT_CONFIG_NAMES:
                found.append(str((Path(folder) / name).relative_to(cwd)))
        dirs[:] = [d for d in dirs if d.casefold() not in AGENT_CONFIG_NAMES]
    for parent in cwd.parents:
        for entry in _entries(parent):
            name = entry.name.casefold()
            if name in {"opencode.json", "opencode.jsonc"}:
                found.append(str(entry))
            elif name == ".opencode" and entry.is_dir():
                found += [str(e) for e in _entries(entry) if e.name.casefold() in PARENT_OPENCODE_ENTRIES]
    return found


def child_env(cwd: Path, model: str = "") -> dict[str, str]:
    env = {k: os.environ[k] for k in BUILDER_ENV_KEYS if k in os.environ}
    for prefix, keys in PROVIDER_KEYS.items():
        if model.startswith(prefix):
            env.update({k: os.environ[k] for k in keys if k in os.environ})
    env["PWD"] = str(cwd)
    return env


@contextmanager
def builder_config(cwd: Path):
    """Put the builder agent's rules in cwd for one run, then restore what was there."""
    path = cwd / PROJECT_CONFIG
    had_dir = path.parent.exists()
    old = path.read_bytes() if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(OPENCODE_BUILDER_CONFIG.read_text())
    try:
        yield
    finally:
        if old is not None:
            path.write_bytes(old)
        else:
            path.unlink(missing_ok=True)
            if not had_dir and not any(path.parent.iterdir()):
                path.parent.rmdir()


def claude_code_command(exe: str, model: str, read_only: bool = False) -> list[str]:
    return [
        exe, "-p", "--restricted",
        "--strict-mcp-config",  # no MCP servers from the owner's config, only --mcp-config (none)
        "--tools", "Read,Glob,Grep" if read_only else CLAUDE_CODE_TOOLS,
        "--disallowedTools", CLAUDE_CODE_DENIED,
        "--permission-mode", "acceptEdits",
        "--permission-prompts", "none",
        "--no-session-persistence",
        "--output-format", "text",
        "--model", model.removeprefix(CLAUDE_CODE_PREFIX),
    ]


def run_opencode(model: str, message: str, cwd: Path, timeout: int = TIMEOUT_SECONDS,
                 agent: str = OPENCODE_AGENT) -> tuple[int, str]:
    """Run one model as a locked-down agent: OpenCode, or Claude Code for a claude-code/<model> id.

    This is the ONLY place the pipeline starts an AI agent CLI (tests/test_builder_sandbox.py
    fails if any other module does). Every call gets the minimal environment, the deny
    rules and, for OpenCode, its own --standalone server. `agent` picks the rules:
    pipeline-builder may edit files in cwd, pipeline-reader may not edit anything.
    """
    claude = model.startswith(CLAUDE_CODE_PREFIX)
    tool = "claude" if claude else "opencode"
    exe = shutil.which(tool)
    if exe is None:
        raise RuntimeError(f"{tool} was not found on PATH")
    found = agent_config_in(cwd)
    if found:
        # Fail closed. "error" in a short message makes the chain skip this model as broken.
        return 126, f"error: refused to start {tool}, agent config in or above the working folder: " + ", ".join(found[:5])
    # Claude Code reads the message from stdin, so no variadic flag can swallow it.
    if claude:
        cmd = claude_code_command(exe, model, read_only=agent == OPENCODE_READER)
    else:
        cmd = [exe, "run", "--standalone", "--agent", agent, "--model", model, message]
    with usage.tracked("claude-code" if claude else "opencode", model) as info, \
            (nullcontext() if claude else builder_config(cwd)):
        try:
            proc = subprocess.run(  # nosec B603
                cmd,
                cwd=cwd,
                env=child_env(cwd, model),
                capture_output=True,
                text=True,
                timeout=timeout,
                input=message if claude else None,
                stdin=None if claude else subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired:
            info["ok"] = False
            return 124, f"{tool} timed out after {timeout} seconds"
        info["ok"] = proc.returncode == 0
    return proc.returncode, proc.stdout + proc.stderr


_chain = None


def opencode_runner(message: str, cwd: Path) -> tuple[int, str]:
    """Run the builder with the fallback order. Blocked models are skipped for this process."""
    from pipeline.builders import (  # late: builders imports this module
        AllBuildersBlocked,
        Chain,
        chain_from,
    )

    global _chain
    if _chain is None:
        _chain = Chain(chain_from())
    try:
        return _chain(message, cwd)
    except AllBuildersBlocked as err:
        return 75, str(err)


def build_message(prd: str, constraints: str) -> str:
    return (
        "You are building the MVP described in the PRD below.\n"
        "Work only inside the current folder and create every file here.\n"
        "Only create and edit files. Do not run any commands, do not install "
        "packages and do not use the network.\n\n"
        "Requirements:\n"
        "- Implement every functional requirement in the PRD.\n"
        "- Write pytest tests in a tests/ folder that cover the acceptance "
        "criteria. Tests must not need a running database or any external "
        "service; use an in-memory database. Fake external services at the "
        "HTTP or SDK boundary (a mocked transport or a stubbed client), never "
        "by replacing your own provider or service class, so your real "
        "service code runs in the tests.\n"
        "- Respect the founder constraints.\n"
        "- Provide pyproject.toml with dependencies, a README.md with run "
        "steps, and .env.example listing environment variables with no real "
        "secrets. Never hardcode secrets.\n"
        "- Account lifecycle: any product with accounts must have signup, "
        "login, logout, forgot password, reset password, change password and "
        "account deletion, each with a screen and a test.\n"
        "- Backend rules: never swallow an exception with a bare except or a "
        "silent pass; return a clear error message. Every variable must be "
        "defined before use. Validate and bound all external input. Keep model "
        "names, URLs and keys in environment variables, and report the "
        "provider's own error text when a call fails.\n"
        "- Frontend rules: every button, link and form must have a working "
        "handler. The request body each screen sends must match the backend "
        "schema exactly. Show every error to the user as readable text, never "
        "as an object or a blank screen. After saving, refresh the list on "
        "screen. Use a network-first service worker, so a new deploy is never "
        "hidden behind a stale cache.\n"
        "- Before finishing, re-read your own code for undefined names, "
        "missing imports, and mismatches between frontend calls and backend "
        "routes.\n"
        "- Where the PRD is unclear or unverified, choose the simplest option "
        "and record it in NOTES.md under 'Decisions and open questions'.\n\n"
        "PRD:\n\n" + prd + "\n\nFounder constraints:\n\n" + constraints
        + "\n\n" + house_rules()
    )


def created_files(workspace: Path) -> list[Path]:
    return [
        p
        for p in workspace.rglob("*")
        if p.is_file()
        and p.relative_to(workspace).as_posix() not in REFERENCE_FILES
        and "__pycache__" not in p.parts
    ]


def run_build(
    run_id: str,
    runner: Runner = opencode_runner,
    runs_dir: Path = Path("runs"),
    constraints_file: Path = CONSTRAINTS_FILE,
    workspace_root: Path | None = None,
) -> st.RunState:
    run = st.load(run_id, runs_dir)
    if run.stages["prd"] != "approved":
        raise ValueError("The PRD must be approved before building")
    root = workspace_root or default_workspace_root()
    if inside_git_repo(root):
        raise RuntimeError(
            f"{root} is inside a git repository. Builds must run outside any repo"
        )
    base = st.run_dir(run_id, runs_dir)
    prd = (base / "prd.md").read_text()
    constraints = constraints_file.read_text() if constraints_file.exists() else ""
    root.mkdir(parents=True, exist_ok=True)
    work = root / run_id
    prev_work = root / f"{run_id}.prev"
    if work.exists():
        if prev_work.exists():
            shutil.rmtree(prev_work)
        work.rename(prev_work)
    work.mkdir()
    (work / "PRD.md").write_text(prd)
    (work / "constraints.md").write_text(constraints)
    code, output = runner(build_message(prd, constraints), work)
    (base / "build.log").write_text(output)
    dest = base / "build"
    prev = base / "build.prev"
    if dest.exists():
        if prev.exists():
            shutil.rmtree(prev)
        dest.rename(prev)
    shutil.copytree(work, dest, ignore=IGNORED)
    ok = code == 0 and bool(created_files(dest))
    run.stages["build"] = "approved" if ok else "failed"
    st.save(run, runs_dir)
    return run
