"""Builder models with a fallback order.

A free model can hit its allowance or go offline at any time. The chain tries the models
in order and moves on when one is blocked. It switches only when the model never really
started (limit, unavailable, not found, or a fast error). A model that did work and then
failed its checks is not switched out, because the fix rounds should stay with it.
"""

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pipeline.build import run_opencode

# Order follows the bake-off (docs/evidence/bakeoff-results.md), decided 17 Dec 2026.
# Nemotron 3.5 Super VL: 13 of 13 runs on 5 bugs, median 168 s. Nemotron 3 Ultra is left out:
# tool errors on every bake-off run. Beam (17 of 17 in the bake-off) was removed on 18 Dec 2026:
# OpenCode no longer lists it (`opencode models` on the owner's Mac, checked by pipeline doctor).
# The change reviewer chain is Claude Code Sonnet, then gpt-oss-120b, then Muse Ember (pipeline/llm.py).
# A model that started a build never reviews it: Sonnet is also the last-resort builder, so when it
# builds, Groq reviews, and when Groq built too, Muse does (without_builders).
# Ollama is left out: OpenCode needs a provider set up for it and a 64k context.
# Claude Code comes last, only when the free builders are blocked (his call, 18 Dec 2026).
# It runs on his Claude subscription, restricted to file tools (pipeline/build.py).
DEFAULT_CHAIN = [
    "opencode/nemotron-3.5-super-vl-free",
    "groq/openai/gpt-oss-120b",
    "claude-code/sonnet",
]
ENV_NAME = "PIPELINE_BUILDERS"
FAST_ERROR_CHARS = 600
LIMIT_RE = re.compile(r"usage limit|rate.?limit|quota|\b429\b|too many requests", re.IGNORECASE)
UNAVAILABLE_RE = re.compile(r"unavailable|model.{0,20}not found|not configured|unauthori[sz]ed|\b401\b|\b503\b", re.IGNORECASE)

Model = str
ModelRunner = Callable[[str, str, Path], tuple[int, str]]


class AllBuildersBlocked(RuntimeError):
    pass


def classify_failure(code: int, output: str) -> str | None:
    """Why a builder call never really started, or None if it did work."""
    if code == 0:
        return None
    tail = output[-3000:]
    if LIMIT_RE.search(tail):
        return "limit"
    if UNAVAILABLE_RE.search(tail):
        return "unavailable"
    if len(output.strip()) < FAST_ERROR_CHARS and "error" in output.lower():
        return "error"
    return None


def chain_from(spec: str | None = None) -> list[Model]:
    """The builder order from a comma list, the environment, or the default."""
    text = spec or os.environ.get(ENV_NAME, "")
    models = [m.strip() for m in text.split(",") if m.strip()]
    return models or list(DEFAULT_CHAIN)


@dataclass
class Chain:
    models: list[Model]
    runner: ModelRunner = run_opencode
    dead: dict[Model, str] = field(default_factory=dict)
    used: list[Model] = field(default_factory=list)
    # every model that was started, including ones that failed midway: they may have left edits
    # in the copy, so none of them may review it (attacker review 13)
    started: list[Model] = field(default_factory=list)

    def __call__(self, message: str, cwd: Path) -> tuple[int, str]:
        for model in self.models:
            if model in self.dead:
                continue
            self.started.append(model)
            code, output = self.runner(model, message, cwd)
            reason = classify_failure(code, output)
            if reason is None:
                self.used.append(model)
                return code, output
            self.dead[model] = reason
        raise AllBuildersBlocked(
            "No builder model is available: "
            + ", ".join(f"{m} ({self.dead[m]})" for m in self.models if m in self.dead)
        )
