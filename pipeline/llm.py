import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import httpx

from pipeline import usage

THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# The change reviewer: Muse Ember through OpenCode, the only Muse model on the free list. Free, and a different model family
# from the builders (Beam, Nemotron), so a model never reviews its own work.
REVIEW_MODEL = "opencode/muse-ember-1.1-free"
GROQ_MODEL = "openai/gpt-oss-120b"


def strip_thinking(text: str) -> str:
    return THINK_RE.sub("", text).strip()


class LLM(Protocol):
    def chat(self, system: str, user: str) -> str: ...


def load_env(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


DAILY_LIMIT_RE = re.compile(r"per day|\(TPD\)|\(RPD\)", re.IGNORECASE)


def _retry_wait(response: httpx.Response, attempt: int) -> float:
    """Wait at least as long as the server asks, and longer on each attempt."""
    floor = 5.0 * (attempt + 1)
    header = response.headers.get("retry-after")
    if header:
        try:
            return min(max(float(header) + 1, floor), 90.0)
        except ValueError:
            pass
    return min(15.0 * (attempt + 1), 90.0)


def _error_message(response: httpx.Response) -> str:
    try:
        return str(response.json().get("error", {}).get("message", ""))
    except (ValueError, AttributeError):
        return response.text[:300]


def post_with_retry(
    url: str,
    *,
    headers: dict | None = None,
    json: dict | None = None,
    timeout: float = 120.0,
    retries: int = 8,
    sleep: Callable[[float], None] = time.sleep,
) -> httpx.Response:
    """POST, waiting out short rate limits. A daily limit fails at once: waiting cannot fix it."""
    for attempt in range(retries + 1):
        response = httpx.post(url, headers=headers, json=json, timeout=timeout)
        if response.status_code == 429 and DAILY_LIMIT_RE.search(_error_message(response)):
            raise RuntimeError(f"Daily limit reached: {_error_message(response)[:250]}")
        if response.status_code == 413:
            raise RuntimeError(f"Request too large for this model's limit: {_error_message(response)[:250]}")
        if response.status_code != 429 or attempt == retries:
            response.raise_for_status()
            return response
        wait = _retry_wait(response, attempt)
        print(f"Rate limited, waiting {wait:.0f}s ...", file=sys.stderr, flush=True)
        sleep(wait)
    raise RuntimeError("unreachable")


class OllamaClient:
    def __init__(
        self,
        model: str | None = None,
        host: str = "http://localhost:11434",
        timeout: float = 600.0,
        num_ctx: int = 8192,
    ):
        self.model = model or os.environ.get("OLLAMA_MODEL", "qwen3:8b")
        self.host, self.timeout, self.num_ctx = host, timeout, num_ctx

    def chat(self, system: str, user: str) -> str:
        with usage.tracked("ollama", self.model) as info:
            r = httpx.post(
                f"{self.host}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "options": {"num_ctx": self.num_ctx},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
                timeout=self.timeout,
            )
            r.raise_for_status()
            data = r.json()
            info["prompt_tokens"] = data.get("prompt_eval_count")
            info["completion_tokens"] = data.get("eval_count")
        return strip_thinking(data["message"]["content"])


class GroqClient:
    def __init__(self, model: str = GROQ_MODEL, timeout: float = 120.0):
        key = os.environ.get("GROQ_API_KEY")
        if not key:
            raise RuntimeError("GROQ_API_KEY is not set. Add it to .env")
        self.key, self.model, self.timeout = key, model, timeout

    def chat(self, system: str, user: str) -> str:
        with usage.tracked("groq", self.model) as info:
            r = post_with_retry(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.key}"},
                json={
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
                timeout=self.timeout,
            )
            data = r.json()
            used = data.get("usage") or {}
            info["prompt_tokens"] = used.get("prompt_tokens")
            info["completion_tokens"] = used.get("completion_tokens")
        return data["choices"][0]["message"]["content"]


OpenCodeRunner = Callable[[str, str, Path, float], tuple[int, str]]


def run_opencode_text(model: str, message: str, cwd: Path, timeout: float) -> tuple[int, str]:
    exe = shutil.which("opencode")
    if exe is None:
        raise RuntimeError("opencode was not found on PATH")
    with usage.tracked("opencode", model) as info:
        try:
            proc = subprocess.run(  # nosec B603
                [exe, "run", "--model", model, message],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired:
            info["ok"] = False
            return 124, f"OpenCode timed out after {timeout:.0f} seconds"
        info["ok"] = proc.returncode == 0
    return proc.returncode, proc.stdout + proc.stderr


class OpenCodeClient:
    """A text reply from an OpenCode model, using the OpenCode login. No API key needed.

    It runs in a new empty folder, so the model has no project files to read or change.
    """

    def __init__(self, model: str = REVIEW_MODEL, timeout: float = 600.0, runner: OpenCodeRunner | None = None):
        self.model, self.timeout = model, timeout
        self.runner = runner or run_opencode_text

    def chat(self, system: str, user: str) -> str:
        message = f"{system}\n\n{user}\n\nReply with text only. Do not run tools or create files."
        with tempfile.TemporaryDirectory(prefix="pipeline-llm-") as tmp:
            code, out = self.runner(self.model, message, Path(tmp), self.timeout)
        if code != 0:
            raise RuntimeError(f"{self.model} failed with exit code {code}: {out.strip()[-300:]}")
        return strip_thinking(ANSI_RE.sub("", out))


class FallbackClient:
    """Try each client in order and use the first that answers. Budget stops are never skipped."""

    def __init__(self, clients: list[LLM]):
        if not clients:
            raise ValueError("FallbackClient needs at least one client")
        self.clients = clients

    def chat(self, system: str, user: str) -> str:
        errors: list[str] = []
        for client in self.clients:
            try:
                return client.chat(system, user)
            except usage.BudgetExceeded:
                raise
            except Exception as err:  # noqa: BLE001
                name = getattr(client, "model", type(client).__name__)
                print(f"Reviewer {name} failed, trying the next one", file=sys.stderr, flush=True)
                errors.append(f"{name}: {str(err)[:150]}")
        raise RuntimeError("Every reviewer failed. " + " | ".join(errors))


def model_id(client: LLM) -> str:
    """The id a builder chain would use for this client, for example groq/openai/gpt-oss-120b."""
    if isinstance(client, GroqClient):
        return f"groq/{client.model}"
    return str(getattr(client, "model", ""))


def without_builders(llm: LLM, builders: list[str]) -> LLM:
    """Drop fallback reviewers that built this change, so no model reviews its own work.

    A single reviewer the owner picked by name is left as it is.
    """
    if not isinstance(llm, FallbackClient):
        return llm
    kept = [c for c in llm.clients if model_id(c) not in builders]
    return FallbackClient(kept) if kept and len(kept) < len(llm.clients) else llm


def get_client(name: str) -> LLM:
    load_env()
    if name == "ollama":
        return OllamaClient()
    if name == "groq":
        return GroqClient()
    if name == "groq-muse":
        # Default change reviewer, decided 18 Dec 2026: Groq first (its own allowance, caught
        # 48 of 48 flawed diffs in the reviewer eval), Muse Ember as fallback.
        reviewers: list[LLM] = [GroqClient()] if os.environ.get("GROQ_API_KEY") else []
        return FallbackClient([*reviewers, OpenCodeClient()])
    if name == "muse":
        clients: list[LLM] = [OpenCodeClient()]
        if os.environ.get("GROQ_API_KEY"):
            clients.append(GroqClient())
        return FallbackClient(clients)
    raise ValueError(f"Unknown llm '{name}'")
