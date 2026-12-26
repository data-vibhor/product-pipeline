from pipeline.llm import OllamaClient, strip_thinking


def test_strip_thinking_removes_block():
    raw = "<think>reasoning here</think>\n\n## Problem\nText"
    assert strip_thinking(raw) == "## Problem\nText"


def test_strip_thinking_leaves_plain_text():
    assert strip_thinking("plain") == "plain"


def test_ollama_model_from_env(monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:7b")
    assert OllamaClient().model == "qwen2.5:7b"


def test_ollama_default_model(monkeypatch):
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    assert OllamaClient().model == "qwen3:8b"


def test_opencode_client_cleans_reply_and_uses_empty_folder():
    from pathlib import Path

    from pipeline.llm import OpenCodeClient

    seen = {}

    def runner(model, message, cwd, timeout):
        seen["model"], seen["message"], seen["files"] = model, message, list(Path(cwd).iterdir())
        return 0, '\x1b[32m<think>plan</think>{"issues": []}\x1b[0m\n'

    client = OpenCodeClient(model="opencode/x-free", runner=runner)
    assert client.chat("SYSTEM", "USER") == '{"issues": []}'
    assert seen["model"] == "opencode/x-free"
    assert seen["message"].startswith("SYSTEM\n\nUSER")
    assert seen["files"] == []


def test_opencode_client_raises_on_failure():
    import pytest

    from pipeline.llm import OpenCodeClient

    client = OpenCodeClient(runner=lambda m, msg, cwd, t: (1, "usage limit reached"))
    with pytest.raises(RuntimeError, match="usage limit"):
        client.chat("s", "u")


class _Fake:
    def __init__(self, model, reply=None, error=None):
        self.model, self.reply, self.error, self.calls = model, reply, error, 0

    def chat(self, system, user):
        self.calls += 1
        if self.error:
            raise self.error
        return self.reply


def test_fallback_client_uses_next_when_first_fails():
    from pipeline.llm import FallbackClient

    first, second = _Fake("a", error=RuntimeError("down")), _Fake("b", reply="ok")
    assert FallbackClient([first, second]).chat("s", "u") == "ok"
    assert (first.calls, second.calls) == (1, 1)


def test_fallback_client_stops_on_budget():
    import pytest

    from pipeline import usage
    from pipeline.llm import FallbackClient

    second = _Fake("b", reply="ok")
    with pytest.raises(usage.BudgetExceeded):
        FallbackClient([_Fake("a", error=usage.BudgetExceeded("cap")), second]).chat("s", "u")
    assert second.calls == 0


def test_fallback_client_reports_every_failure():
    import pytest

    from pipeline.llm import FallbackClient

    with pytest.raises(RuntimeError, match="a: x.*b: y"):
        FallbackClient([_Fake("a", error=RuntimeError("x")), _Fake("b", error=RuntimeError("y"))]).chat("s", "u")


def test_muse_client_has_muse_first_and_groq_fallback(monkeypatch):
    from pipeline.llm import (
        REVIEW_MODEL,
        FallbackClient,
        GroqClient,
        OpenCodeClient,
        get_client,
    )

    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    client = get_client("muse")
    assert isinstance(client, FallbackClient)
    assert isinstance(client.clients[0], OpenCodeClient) and client.clients[0].model == REVIEW_MODEL
    assert isinstance(client.clients[1], GroqClient)


def test_review_model_is_not_a_builder():
    from pipeline.builders import DEFAULT_CHAIN
    from pipeline.llm import REVIEW_MODEL

    assert REVIEW_MODEL not in DEFAULT_CHAIN


def test_default_reviewer_is_groq_then_muse(monkeypatch):
    from pipeline.llm import (
        REVIEW_MODEL,
        FallbackClient,
        GroqClient,
        OpenCodeClient,
        get_client,
    )

    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    client = get_client("groq-muse")
    assert isinstance(client, FallbackClient)
    assert isinstance(client.clients[0], GroqClient)
    assert isinstance(client.clients[1], OpenCodeClient) and client.clients[1].model == REVIEW_MODEL


def test_default_reviewer_without_groq_key_is_muse(monkeypatch):
    from pipeline import llm

    monkeypatch.setattr(llm, "load_env", lambda: None)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    client = llm.get_client("groq-muse")
    assert [type(c) for c in client.clients] == [llm.OpenCodeClient]


def test_reviewer_that_built_the_change_is_dropped(monkeypatch):
    from pipeline.llm import (
        FallbackClient,
        GroqClient,
        OpenCodeClient,
        get_client,
        without_builders,
    )

    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    client = get_client("groq-muse")
    reviewer = without_builders(client, ["opencode/beam-free", "groq/openai/gpt-oss-120b"])
    assert isinstance(reviewer, FallbackClient)
    assert [type(c) for c in reviewer.clients] == [OpenCodeClient]
    assert without_builders(client, ["opencode/beam-free"]) is client
    solo = GroqClient()
    assert without_builders(solo, ["groq/openai/gpt-oss-120b"]) is solo  # picked by name: kept


def test_sonnet_reviewer_chain_order_and_fallbacks(monkeypatch):
    from pipeline import llm
    from pipeline.builders import DEFAULT_CHAIN

    monkeypatch.setattr(llm, "load_env", lambda: None)
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    client = llm.get_client("sonnet-groq-muse")
    assert isinstance(client, llm.FallbackClient)
    assert [llm.model_id(c) for c in client.clients] == [
        "claude-code/sonnet", "groq/openai/gpt-oss-120b", llm.REVIEW_MODEL,
    ]
    assert llm.model_id(client.clients[0]) in DEFAULT_CHAIN  # the id without_builders compares
    monkeypatch.delenv("GROQ_API_KEY")
    assert [llm.model_id(c) for c in llm.get_client("sonnet-groq-muse").clients] == ["claude-code/sonnet", llm.REVIEW_MODEL]


def test_sonnet_never_reviews_its_own_change(monkeypatch):
    from pipeline import llm

    monkeypatch.setattr(llm, "load_env", lambda: None)
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    client = llm.get_client("sonnet-groq-muse")
    kept = llm.without_builders(client, ["claude-code/sonnet"])
    assert [llm.model_id(c) for c in kept.clients] == ["groq/openai/gpt-oss-120b", llm.REVIEW_MODEL]
    both = llm.without_builders(client, ["opencode/nemotron-3.5-super-vl-free"])
    assert both is client  # a free builder does not remove Sonnet
