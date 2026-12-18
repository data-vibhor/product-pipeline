import httpx
import pytest

from pipeline import llm


def make_response(status, headers=None, message=""):
    return httpx.Response(
        status,
        headers=headers or {},
        request=httpx.Request("POST", "http://x"),
        json={"error": {"message": message}} if message else {"ok": True},
    )


def test_retries_then_succeeds(monkeypatch):
    responses = [make_response(429, {"retry-after": "2"}), make_response(200)]
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: responses.pop(0))
    waits = []
    r = llm.post_with_retry("http://x", sleep=waits.append)
    assert r.status_code == 200
    assert waits == [5.0]  # at least 5 s, more than the 3 s asked


def test_gives_up_after_retries(monkeypatch):
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: make_response(429))
    waits = []
    with pytest.raises(httpx.HTTPStatusError):
        llm.post_with_retry("http://x", retries=2, sleep=waits.append)
    assert len(waits) == 2


def test_other_errors_are_not_retried(monkeypatch):
    calls = []

    def fake(*a, **k):
        calls.append(1)
        return make_response(500)

    monkeypatch.setattr(llm.httpx, "post", fake)
    with pytest.raises(httpx.HTTPStatusError):
        llm.post_with_retry("http://x", sleep=lambda s: None)
    assert len(calls) == 1


def test_waits_grow_and_follow_retry_after(monkeypatch):
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: make_response(429, {"retry-after": "30"}))
    waits = []
    with pytest.raises(httpx.HTTPStatusError):
        llm.post_with_retry("http://x", retries=3, sleep=waits.append)
    assert waits == [31.0, 31.0, 31.0]
    waits.clear()
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: make_response(429, {"retry-after": "6"}))
    with pytest.raises(httpx.HTTPStatusError):
        llm.post_with_retry("http://x", retries=4, sleep=waits.append)
    assert waits == [7.0, 10.0, 15.0, 20.0]


def test_daily_limit_fails_at_once(monkeypatch):
    msg = "Rate limit reached for model openai/gpt-oss-120b on tokens per day (TPD): Limit 200000"
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: make_response(429, message=msg))
    waits = []
    with pytest.raises(RuntimeError, match="Daily limit reached"):
        llm.post_with_retry("http://x", sleep=waits.append)
    assert waits == []


def test_request_too_large_is_not_retried(monkeypatch):
    msg = "Request too large for model openai/gpt-oss-120b on tokens per minute (TPM): Limit 8000"
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: make_response(413, message=msg))
    with pytest.raises(RuntimeError, match="too large"):
        llm.post_with_retry("http://x", sleep=lambda s: None)
