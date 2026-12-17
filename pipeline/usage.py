"""Usage log: one JSON line per model call, with tokens, seconds and cost, plus spending caps.

Calls are recorded only while a Recorder is active, so the clients cost nothing otherwise.
Cost comes from prices.json at the repo root (USD per million tokens). Local models
(Ollama) and OpenCode models whose name ends in -free are zero. Anything else with no
price entry has an unknown cost, shown as n/a, never guessed.
"""

import contextvars
import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

PRICES_FILE = Path(__file__).resolve().parent.parent / "prices.json"

_active: contextvars.ContextVar["Recorder | None"] = contextvars.ContextVar("usage_recorder", default=None)
_stage: contextvars.ContextVar[str] = contextvars.ContextVar("usage_stage", default="")


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Limits:
    max_calls: int | None = None
    max_tokens: int | None = None
    max_cost_usd: float | None = None


def load_prices(path: Path = PRICES_FILE) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def cost_of(provider: str, model: str, prompt: int | None, completion: int | None, prices: dict) -> float | None:
    """USD for one call, or None when the price is unknown."""
    if provider == "ollama" or model.endswith("-free"):
        return 0.0
    entry = prices.get(f"{provider}/{model}")
    if entry is None or prompt is None or completion is None:
        return None
    return (prompt * entry["input_per_million"] + completion * entry["output_per_million"]) / 1_000_000


class Recorder:
    def __init__(self, path: Path | None = None, limits: Limits | None = None, prices: dict | None = None):
        self.path = path
        self.limits = limits or Limits()
        self.prices = load_prices() if prices is None else prices
        self.calls: list[dict] = []
        self._lock = threading.Lock()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def tokens(self) -> int:
        return sum((c["prompt_tokens"] or 0) + (c["completion_tokens"] or 0) for c in self.calls)

    def cost(self) -> float:
        return sum(c["cost_usd"] or 0.0 for c in self.calls)

    def check(self) -> None:
        lim = self.limits
        if lim.max_calls is not None and len(self.calls) >= lim.max_calls:
            raise BudgetExceeded(f"call limit reached ({lim.max_calls} calls)")
        if lim.max_tokens is not None and self.tokens() >= lim.max_tokens:
            raise BudgetExceeded(f"token limit reached ({lim.max_tokens} tokens)")
        if lim.max_cost_usd is not None and self.cost() >= lim.max_cost_usd:
            raise BudgetExceeded(f"cost limit reached (${lim.max_cost_usd})")

    def add(self, entry: dict) -> None:
        with self._lock:
            self.calls.append(entry)
            if self.path is not None:
                with self.path.open("a") as handle:
                    handle.write(json.dumps(entry) + "\n")


@contextmanager
def activate(recorder: Recorder) -> Iterator[Recorder]:
    token = _active.set(recorder)
    try:
        yield recorder
    finally:
        _active.reset(token)


def install(recorder: Recorder) -> None:
    """Record every call for the rest of this process (used by the command line)."""
    _active.set(recorder)


@contextmanager
def stage(name: str) -> Iterator[None]:
    token = _stage.set(name)
    try:
        yield
    finally:
        _stage.reset(token)


def check_budget() -> None:
    recorder = _active.get()
    if recorder is not None:
        recorder.check()


def record(
    provider: str,
    model: str,
    seconds: float,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    ok: bool = True,
) -> None:
    recorder = _active.get()
    if recorder is None:
        return
    recorder.add({
        "ts": round(time.time(), 3),
        "stage": _stage.get(),
        "provider": provider,
        "model": model,
        "seconds": round(seconds, 3),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cost_usd": cost_of(provider, model, prompt_tokens, completion_tokens, recorder.prices),
        "ok": ok,
    })


@contextmanager
def tracked(provider: str, model: str) -> Iterator[dict]:
    """Time one model call. Fill info['prompt_tokens'] and info['completion_tokens'] if known."""
    check_budget()
    info: dict = {"prompt_tokens": None, "completion_tokens": None, "ok": True}
    start = time.monotonic()
    try:
        yield info
    except BaseException:
        info["ok"] = False
        raise
    finally:
        record(provider, model, time.monotonic() - start, **info)


def load_calls(path: Path) -> list[dict]:
    if path.is_dir():
        path = path / "usage.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def summarize(calls: list[dict]) -> list[dict]:
    """Group by stage, provider and model."""
    groups: dict[tuple[str, str, str], dict] = {}
    for call in calls:
        key = (call["stage"], call["provider"], call["model"])
        row = groups.setdefault(key, {
            "stage": key[0], "provider": key[1], "model": key[2], "calls": 0, "failed": 0,
            "prompt_tokens": 0, "completion_tokens": 0, "tokens_known": True,
            "seconds": 0.0, "cost_usd": 0.0, "cost_known": True,
        })
        row["calls"] += 1
        row["failed"] += 0 if call["ok"] else 1
        row["seconds"] += call["seconds"]
        if call["prompt_tokens"] is None or call["completion_tokens"] is None:
            row["tokens_known"] = False
        row["prompt_tokens"] += call["prompt_tokens"] or 0
        row["completion_tokens"] += call["completion_tokens"] or 0
        if call["cost_usd"] is None:
            row["cost_known"] = False
        else:
            row["cost_usd"] += call["cost_usd"]
    return sorted(groups.values(), key=lambda r: (r["stage"], r["model"]))


def render_table(calls: list[dict]) -> str:
    rows = summarize(calls)
    if not rows:
        return "No model calls were recorded.\n"
    lines = [
        "| Stage | Model | Calls | Failed | Prompt tokens | Completion tokens | Seconds | Cost (USD) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        tokens_p = str(r["prompt_tokens"]) if r["tokens_known"] else "n/a"
        tokens_c = str(r["completion_tokens"]) if r["tokens_known"] else "n/a"
        cost = f"{r['cost_usd']:.4f}" if r["cost_known"] else "n/a"
        name = r["model"] if r["model"].startswith(r["provider"] + "/") else f"{r['provider']}/{r['model']}"
        lines.append(
            f"| {r['stage'] or '-'} | {name} | {r['calls']} | {r['failed']} | "
            f"{tokens_p} | {tokens_c} | {r['seconds']:.1f} | {cost} |"
        )
    return "\n".join(lines) + "\n"


def totals(calls: list[dict]) -> dict:
    cost_known = all(c["cost_usd"] is not None for c in calls)
    return {
        "calls": len(calls),
        "failed": sum(1 for c in calls if not c["ok"]),
        "seconds": round(sum(c["seconds"] for c in calls), 1),
        "tokens": sum((c["prompt_tokens"] or 0) + (c["completion_tokens"] or 0) for c in calls),
        "cost_usd": round(sum(c["cost_usd"] or 0.0 for c in calls), 6) if cost_known else None,
    }


def daily_counts(calls: list[dict]) -> list[dict]:
    """Calls per UTC day and model, so you can see how much of a daily allowance was used."""
    days: dict[tuple[str, str], dict] = {}
    for call in calls:
        day = time.strftime("%Y-%m-%d", time.gmtime(call["ts"]))
        key = (day, f"{call['provider']}/{call['model']}" if not call["model"].startswith(call["provider"] + "/") else call["model"])
        row = days.setdefault(key, {"day": day, "model": key[1], "calls": 0, "failed": 0, "seconds": 0.0})
        row["calls"] += 1
        row["failed"] += 0 if call["ok"] else 1
        row["seconds"] += call["seconds"]
    return sorted(days.values(), key=lambda r: (r["day"], r["model"]))


def render_daily(calls: list[dict]) -> str:
    rows = daily_counts(calls)
    if not rows:
        return "No model calls were recorded.\n"
    lines = ["| Day (UTC) | Model | Calls | Failed | Seconds |", "|---|---|---|---|---|"]
    lines += [f"| {r['day']} | {r['model']} | {r['calls']} | {r['failed']} | {r['seconds']:.0f} |" for r in rows]
    return "\n".join(lines) + "\n"
