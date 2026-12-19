"""Browser check gate for `change`: click through the app in headless Chromium before the
patch reaches the owner, the same way the app's CI does.

An app opts in by having `tools/browser_check.sh` (Tavlo's starts the app on SQLite with
dummy settings and crawls it). The gate runs that script in the gate's clean venv, with
Playwright pinned the way the app's own files pin it. Apps without the script get no
browser gate. If Playwright or Chromium cannot be installed, the gate fails: a check that
did not run is not a pass.
"""

import re
from collections.abc import Callable
from pathlib import Path

Runner = Callable[[list[str], Path, int], tuple[int, str]]

SCRIPT = Path("tools") / "browser_check.sh"
PIN_RE = re.compile(r"\bplaywright==([0-9][0-9A-Za-z.]*)")
BROWSER_TIMEOUT = 900


def playwright_pin(workspace: Path) -> str:
    """playwright==<version> as the app pins it (requirements-dev.txt, then CI files)."""
    places = [workspace / "requirements-dev.txt", *sorted((workspace / ".github" / "workflows").glob("*.y*ml"))]
    for path in places:
        if path.is_file():
            match = PIN_RE.search(path.read_text(errors="ignore"))
            if match:
                return f"playwright=={match.group(1)}"
    return "playwright"


def browser_gate(workspace: Path, venv: Path, run: Runner, timeout: int = BROWSER_TIMEOUT):
    """The browser check Gate, or None when the app has no browser check script."""
    from pipeline.change import Gate  # late import: change imports this module

    if not (workspace / SCRIPT).is_file():
        return None
    py = str(venv / "bin" / "python")
    code, _ = run([py, "-c", "import playwright"], workspace, 60)
    if code != 0:
        code, out = run(["uv", "pip", "install", "--python", py, playwright_pin(workspace)], workspace, timeout)
        if code != 0:
            return Gate("browser check", False, "could not install Playwright:\n" + out[-1500:])
    code, out = run([py, "-m", "playwright", "install", "chromium"], workspace, timeout)
    if code != 0:
        return Gate("browser check", False, "could not install Chromium for Playwright:\n" + out[-1500:])
    # The script calls `python`, so the gate venv goes first on PATH. The venv path is passed
    # as an argument, never pasted into the shell text.
    code, out = run(["sh", "-c", 'PATH="$1/bin:$PATH" exec sh tools/browser_check.sh', "sh", str(venv)], workspace, timeout)
    return Gate("browser check", code == 0, out[-3000:] if code else "")
