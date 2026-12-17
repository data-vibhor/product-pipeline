import json

import pytest

from pipeline import llm, usage
from pipeline.usage import BudgetExceeded, Limits, Recorder

PRICES = {"groq/m1": {"input_per_million": 1.0, "output_per_million": 2.0}}


def test_nothing_is_recorded_without_a_recorder():
    with usage.tracked("groq", "m1") as info:
        info["prompt_tokens"] = 5
    assert usage._active.get() is None


def test_tracked_call_is_written_to_the_log(tmp_path):
    rec = Recorder(tmp_path / "u.jsonl", prices=PRICES)
    with usage.activate(rec), usage.stage("review"), usage.tracked("groq", "m1") as info:
        info["prompt_tokens"] = 1000
        info["completion_tokens"] = 500
    line = json.loads((tmp_path / "u.jsonl").read_text())
    assert line["stage"] == "review" and line["ok"] is True
    assert line["prompt_tokens"] == 1000 and line["completion_tokens"] == 500
    assert line["cost_usd"] == pytest.approx(0.002)
    assert line["seconds"] >= 0


def test_a_failed_call_is_recorded_as_failed_and_re_raised(tmp_path):
    rec = Recorder(tmp_path / "u.jsonl", prices=PRICES)
    with usage.activate(rec), pytest.raises(ValueError), usage.tracked("groq", "m1"):
        raise ValueError("boom")
    assert rec.calls[0]["ok"] is False


def test_cost_rules():
    assert usage.cost_of("ollama", "qwen3:8b", None, None, {}) == 0.0
    assert usage.cost_of("opencode", "opencode/nemotron-3-ultra-free", None, None, {}) == 0.0
    assert usage.cost_of("groq", "unpriced", 10, 10, PRICES) is None
    assert usage.cost_of("groq", "m1", None, 10, PRICES) is None
    assert usage.cost_of("groq", "m1", 1_000_000, 0, PRICES) == pytest.approx(1.0)


def test_call_limit_stops_the_next_call():
    rec = Recorder(limits=Limits(max_calls=1), prices={})
    with usage.activate(rec):
        with usage.tracked("ollama", "m"):
            pass
        with pytest.raises(BudgetExceeded, match="call limit"), usage.tracked("ollama", "m"):
            pass
    assert len(rec.calls) == 1


def test_token_and_cost_limits():
    rec = Recorder(limits=Limits(max_tokens=100), prices={})
    with usage.activate(rec):
        with usage.tracked("ollama", "m") as info:
            info["prompt_tokens"], info["completion_tokens"] = 80, 30
        with pytest.raises(BudgetExceeded, match="token limit"):
            usage.check_budget()
    rec = Recorder(limits=Limits(max_cost_usd=0.001), prices=PRICES)
    with usage.activate(rec):
        with usage.tracked("groq", "m1") as info:
            info["prompt_tokens"], info["completion_tokens"] = 1000, 1000
        with pytest.raises(BudgetExceeded, match="cost limit"):
            usage.check_budget()


def test_table_shows_na_when_tokens_or_cost_are_unknown():
    rec = Recorder(prices={})
    with usage.activate(rec):
        with usage.tracked("groq", "mystery"):
            pass
        with usage.tracked("ollama", "q") as info:
            info["prompt_tokens"], info["completion_tokens"] = 7, 3
    table = usage.render_table(rec.calls)
    assert "groq/mystery" in table and "n/a" in table
    assert "| 7 | 3 |" in table
    totals = usage.totals(rec.calls)
    assert totals["calls"] == 2 and totals["tokens"] == 10 and totals["cost_usd"] is None


def test_load_calls_reads_a_run_folder(tmp_path):
    rec = Recorder(tmp_path / "usage.jsonl", prices={})
    with usage.activate(rec), usage.tracked("ollama", "m"):
        pass
    assert len(usage.load_calls(tmp_path)) == 1
    assert usage.load_calls(tmp_path / "nothing") == []


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_ollama_client_records_token_counts(monkeypatch):
    data = {"message": {"content": "hi"}, "prompt_eval_count": 12, "eval_count": 34}
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: FakeResponse(data))
    rec = Recorder(prices={})
    with usage.activate(rec):
        assert llm.OllamaClient(model="q").chat("s", "u") == "hi"
    assert rec.calls[0]["prompt_tokens"] == 12 and rec.calls[0]["completion_tokens"] == 34


def test_groq_client_records_token_counts(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    data = {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 6}}
    monkeypatch.setattr(llm, "post_with_retry", lambda *a, **k: FakeResponse(data))
    rec = Recorder(prices=PRICES)
    with usage.activate(rec):
        assert llm.GroqClient(model="m1").chat("s", "u") == "ok"
    assert rec.calls[0]["provider"] == "groq" and rec.calls[0]["completion_tokens"] == 6


def test_groq_response_without_usage_is_still_recorded(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setattr(llm, "post_with_retry", lambda *a, **k: FakeResponse({"choices": [{"message": {"content": "x"}}]}))
    rec = Recorder(prices={})
    with usage.activate(rec):
        llm.GroqClient(model="m1").chat("s", "u")
    assert rec.calls[0]["prompt_tokens"] is None


def test_table_does_not_repeat_the_provider_in_the_model_name():
    rec = Recorder(prices={})
    with usage.activate(rec), usage.tracked("opencode", "opencode/beam-free"):
        pass
    table = usage.render_table(rec.calls)
    assert "| opencode/beam-free |" in table and "opencode/opencode" not in table


def test_daily_counts_group_by_utc_day_and_model():
    calls = [
        {"ts": 1793129300.0, "provider": "opencode", "model": "opencode/a", "ok": True, "seconds": 10.0},
        {"ts": 1793129400.0, "provider": "opencode", "model": "opencode/a", "ok": False, "seconds": 5.0},
        {"ts": 1793129400.0 + 86400, "provider": "groq", "model": "m", "ok": True, "seconds": 1.0},
    ]
    rows = usage.daily_counts(calls)
    assert [(r["day"], r["model"], r["calls"], r["failed"]) for r in rows] == [
        ("2026-10-27", "opencode/a", 2, 1),
        ("2026-10-28", "groq/m", 1, 0),
    ]
    assert "| 2026-10-27 | opencode/a | 2 | 1 | 15 |" in usage.render_daily(calls)
    assert usage.render_daily([]).startswith("No model calls")
