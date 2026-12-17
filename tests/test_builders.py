from pathlib import Path

import pytest

from pipeline import builders
from pipeline.builders import AllBuildersBlocked, Chain, chain_from, classify_failure

LIMIT = "Error: Free usage limit reached. Free models work in OpenCode; subscribe to OpenCode Go"
GONE = "Error: Upstream request failed: Model is unavailable."


def test_classify_failure():
    assert classify_failure(0, LIMIT) is None
    assert classify_failure(1, LIMIT) == "limit"
    assert classify_failure(1, "HTTP 429 too many requests") == "limit"
    assert classify_failure(1, GONE) == "unavailable"
    assert classify_failure(1, "Model not found: x/y") == "unavailable"
    assert classify_failure(1, "Error: something odd") == "error"


def test_a_long_run_that_exited_nonzero_is_not_switched():
    assert classify_failure(1, "work " * 400 + " error in tests") is None


def test_chain_from_spec_env_and_default(monkeypatch):
    monkeypatch.delenv(builders.ENV_NAME, raising=False)
    assert chain_from("a, b ,,c") == ["a", "b", "c"]
    assert chain_from() == builders.DEFAULT_CHAIN
    monkeypatch.setenv(builders.ENV_NAME, "x,y")
    assert chain_from() == ["x", "y"]
    assert chain_from("z") == ["z"]


def fake(outcomes):
    calls = []

    def runner(model, message, cwd):
        calls.append(model)
        return outcomes[model]

    return runner, calls


def test_first_working_model_is_used():
    runner, calls = fake({"a": (0, "done")})
    chain = Chain(["a", "b"], runner)
    assert chain("m", Path(".")) == (0, "done")
    assert calls == ["a"] and chain.used == ["a"]


def test_blocked_model_is_skipped_and_remembered():
    runner, calls = fake({"a": (1, LIMIT), "b": (0, "done")})
    chain = Chain(["a", "b"], runner)
    chain("m", Path("."))
    chain("m", Path("."))
    assert calls == ["a", "b", "b"]
    assert chain.dead == {"a": "limit"} and chain.used == ["b", "b"]


def test_all_blocked_raises_with_reasons():
    runner, _ = fake({"a": (1, LIMIT), "b": (1, GONE)})
    with pytest.raises(AllBuildersBlocked, match=r"a \(limit\).*b \(unavailable\)"):
        Chain(["a", "b"], runner)("m", Path("."))


def test_a_model_that_ran_and_failed_is_kept():
    runner, calls = fake({"a": (1, "lots of work " * 100), "b": (0, "ok")})
    chain = Chain(["a", "b"], runner)
    assert chain("m", Path("."))[0] == 1
    assert calls == ["a"] and chain.used == ["a"]


def test_the_default_runner_uses_the_chain_and_reports_a_full_block(monkeypatch):
    from pipeline import build

    runner, _ = fake({"a": (0, "built")})
    monkeypatch.setattr(build, "_chain", Chain(["a"], runner))
    assert build.opencode_runner("m", Path(".")) == (0, "built")
    blocked, _ = fake({"a": (1, LIMIT)})
    monkeypatch.setattr(build, "_chain", Chain(["a"], blocked))
    code, text = build.opencode_runner("m", Path("."))
    assert code == 75 and "No builder model is available" in text


def test_default_chain_has_no_ollama_entry():
    assert not any(m.startswith("ollama/") for m in builders.DEFAULT_CHAIN)
