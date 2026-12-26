"""Fixes from attacker review 13 (docs/reviews/2026-12-26-attacker-review-13.md)."""
import subprocess
import sys
from pathlib import Path

import pytest

from pipeline import build, llm
from pipeline.builders import Chain
from pipeline.change import ChangeResult, render_report, review_diff
from pipeline.llm import (
    FallbackClient,
    NoIndependentReviewer,
    OpenCodeClient,
    without_builders,
)

GOOD = '{"issues": []}'


def client(model, answer=GOOD, fail=None):
    def runner(m, message, cwd, timeout):
        if fail:
            return 1, fail
        return 0, answer

    return OpenCodeClient(model=model, runner=runner)


def test_every_started_builder_is_recorded_even_when_it_failed_midway(tmp_path):
    def runner(model, message, cwd):
        (cwd / "half-written.py").write_text("partial")
        return (1, "429 rate limit") if model == "claude-code/sonnet" else (0, "done")

    chain = Chain(["claude-code/sonnet", "groq/openai/gpt-oss-120b"], runner=runner)
    chain("m", tmp_path)
    assert chain.used == ["groq/openai/gpt-oss-120b"]
    assert chain.started == ["claude-code/sonnet", "groq/openai/gpt-oss-120b"]


def test_aliases_of_the_same_model_do_not_get_past_the_own_work_rule():
    chain = FallbackClient([client("claude-code/sonnet"), client("opencode/muse-ember-1.1-free")])
    kept = without_builders(chain, ["claude-code/claude-sonnet-5-5"])
    assert [llm.model_id(c) for c in kept.clients] == ["opencode/muse-ember-1.1-free"]
    assert llm.canonical_models("Claude-Code/claude-opus-4") == {"claude-code/opus"}


def test_no_independent_reviewer_left_raises_instead_of_falling_back_to_the_authors():
    chain = FallbackClient([client("claude-code/sonnet"), client("opencode/muse-ember-1.1-free")])
    with pytest.raises(NoIndependentReviewer):
        without_builders(chain, ["claude-code/sonnet", "opencode/muse-ember-1.1-free"])


def test_review_trace_names_who_reviewed_and_who_was_skipped():
    chain = FallbackClient([
        client("claude-code/sonnet", fail="Free usage limit reached"),
        client("opencode/muse-ember-1.1-free"),
    ])
    trace: dict = {}
    assert review_diff(chain, "request", "diff --git a/x b/x\n", trace=trace) == []
    assert trace["reviewed_by"] == "opencode/muse-ember-1.1-free"
    assert list(trace["skipped"]) == ["claude-code/sonnet"] and "limit" in trace["skipped"]["claude-code/sonnet"]


def test_report_says_which_reviewer_decided_and_warns_when_the_first_was_skipped(tmp_path):
    result = ChangeResult(run_id="r", ready=True)
    result.review_verdict = "pass"
    result.reviewed_by = "opencode/muse-ember-1.1-free"
    result.reviewers_skipped = {"claude-code/sonnet": "Free usage limit\n## Fake heading"}
    text = render_report("req", "r", result, "", [], tmp_path, [])
    assert "Reviewed by: opencode/muse-ember-1.1-free" in text
    assert "Reviewer skipped: claude-code/sonnet" in text and "weaker reviewer decided" in text
    assert "\n## Fake heading" not in text  # reviewer text stays on one line


def test_reader_call_for_the_sonnet_reviewer_builds_the_read_only_command(tmp_path, monkeypatch):
    """Through the real run_opencode: the reader agent gets Read, Glob and Grep only, the builder gets more."""
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

    monkeypatch.setattr(build.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(build.subprocess, "run", fake_run)
    build.run_opencode("claude-code/sonnet", "msg", tmp_path, agent=build.OPENCODE_READER)
    build.run_opencode("claude-code/sonnet", "msg", tmp_path, agent=build.OPENCODE_AGENT)
    reader_cmd, builder_cmd = seen[0][0], seen[1][0]
    assert reader_cmd[reader_cmd.index("--tools") + 1] == "Read,Glob,Grep"
    assert builder_cmd[builder_cmd.index("--tools") + 1] == build.CLAUDE_CODE_TOOLS
    assert "--restricted" in reader_cmd and "Bash" in reader_cmd[reader_cmd.index("--disallowedTools") + 1]
    assert seen[0][1]["input"] == "msg" and seen[0][1]["cwd"] == tmp_path


def test_cli_help_shows_the_sonnet_default():
    out = subprocess.run([sys.executable, "-m", "pipeline", "change", "--help"], capture_output=True, text=True,
                         cwd=Path(__file__).resolve().parent.parent, check=False).stdout
    assert "default: sonnet-groq-muse" in " ".join(out.split())


def test_first_reviewer_invalid_twice_falls_through_and_is_named_as_skipped():
    chain = FallbackClient([client("claude-code/sonnet", answer="no json here"), client("opencode/muse-ember-1.1-free")])
    trace: dict = {}
    review_diff(chain, "request", "diff --git a/x b/x\n", trace=trace)
    assert trace["reviewed_by"] == "opencode/muse-ember-1.1-free"
    assert trace["skipped"] == {"claude-code/sonnet": "invalid output twice"}


def test_alias_forms_found_by_review_14_are_matched():
    sonnet, groq, muse = client("claude-code/sonnet"), client("groq/openai/gpt-oss-120b"), client("opencode/muse-ember-1.1-free")
    chain = FallbackClient([sonnet, groq, muse])

    def left(builders):
        try:
            return [llm.model_id(c) for c in without_builders(chain, builders).clients]
        except NoIndependentReviewer:
            return []

    assert "claude-code/sonnet" not in left(["claude-code/opusplan"])  # opusplan edits with Sonnet
    assert "claude-code/sonnet" not in left(["anthropic/claude-sonnet-5-5"])
    assert "claude-code/sonnet" not in left(["opencode/claude-sonnet-5-5"])
    assert "claude-code/sonnet" not in left(["claude-code/default"])  # unknown family: any Claude model
    assert "claude-code/sonnet" not in left(["claude-code/best"])
    assert "opencode/muse-ember-1.1-free" not in left(["opencode/muse-ember-1.1-free/"])
    assert "opencode/muse-ember-1.1-free" not in left(["opencode/muse-ember-1.1"])
    assert "groq/openai/gpt-oss-120b" not in left(["openrouter/openai/gpt-oss-120b"])
    assert left(["opencode/nemotron-3.5-super-vl-free"]) == [llm.model_id(c) for c in chain.clients]


def test_run_change_reviews_with_a_model_that_did_not_build_and_says_so(tmp_path):
    """The real wiring: Sonnet failed midway as a builder, so Groq reviews and the report names Sonnet as dropped."""
    from tests.test_change import FakeLLM, make_repo, run  # noqa: F401

    def runner(model, message, cwd):
        if model == "claude-code/sonnet":
            (cwd / "app" / "main.py").write_text("x = 99\n")
            return 1, "Error: Free usage limit reached."
        (cwd / "app" / "main.py").write_text("x = 11\n")
        return 0, "ok"

    chain = FallbackClient([client("claude-code/sonnet"), client("groq/openai/gpt-oss-120b")])
    result = run(tmp_path, make_repo(tmp_path), None, builders=["claude-code/sonnet", "second"], model_runner=runner, llm=chain)
    assert result.builders_started == ["claude-code/sonnet", "second"]
    assert result.reviewed_by == "groq/openai/gpt-oss-120b"
    assert result.reviewers_skipped == {"claude-code/sonnet": "worked on this change"}
    assert "Reviewer skipped: claude-code/sonnet (worked on this change)" in result.report_path.read_text()


def test_run_change_is_not_ready_when_every_reviewer_worked_on_it(tmp_path):
    from tests.test_change import make_repo, run

    def runner(model, message, cwd):
        (cwd / "app" / "main.py").write_text("x = 11\n")
        return (1, "Error: Free usage limit reached.") if model == "claude-code/sonnet" else (0, "ok")

    chain = FallbackClient([client("claude-code/sonnet"), client("groq/openai/gpt-oss-120b")])
    result = run(tmp_path, make_repo(tmp_path), None, builders=["claude-code/sonnet", "groq/openai/gpt-oss-120b"],
                 model_runner=runner, llm=chain)
    assert result.review_verdict == "skipped" and result.review_blocked and not result.ready
    assert "every reviewer also worked on this change" in result.review_error
