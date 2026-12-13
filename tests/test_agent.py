from __future__ import annotations

import time
from datetime import timedelta
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from mra.agent import citations
from mra.agent.budget import Budget
from mra.agent.evidence import Evidence
from mra.agent.loop import run
from mra.agent.model import AnthropicModel
from mra.agent.prompt import SYSTEM_PROMPT
from mra.models import Source, ToolResult
from mra.sources import nse
from mra.tools.registry import TOOL_DEFINITIONS
from mra.tracing.pricing import cost_usd
from mra.tracing.recorder import Recorder

from .conftest import NOW, fixture_text
from .fakes import FakeModel, Response, StopDetails, Usage, call, say, use


@pytest.fixture
def loaded(ctx):
    """A context whose database holds the saved announcements."""
    ctx.repo.add_announcements(
        nse.parse_announcements(fixture_text("announcements.xml"), ctx.repo.all_companies())
    )
    return ctx


def ask(ctx, model, question="What did Glenmark announce?", budget=None):
    recorder = Recorder(model.model, model.effort, now=lambda: NOW)
    return run(question, model=model, ctx=ctx, recorder=recorder, budget=budget or Budget())


GLENMARK = use("t1", "get_announcements", symbol="GLENMARK", days=7)

# --- the happy path ---------------------------------------------------------


def test_tool_call_then_cited_answer(loaded):
    model = FakeModel(
        call(GLENMARK),
        say("Glenmark filed a press release on 13 December 2026 [S1]."),
    )
    result = ask(loaded, model)

    assert result.status == "ok"
    assert result.answer == "Glenmark filed a press release on 13 December 2026 [S1]."
    assert [s.id for s in result.sources] == ["S1"]
    assert result.sources[0].publisher == "NSE"

    # What the model was sent on its second turn: the question, its own turn, then the result.
    second = model.requests[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert second[0]["content"].startswith("Today's date: 2026-12-13.")
    tool_result = second[2]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "t1"
    lines = tool_result["content"].splitlines()
    assert any(line.startswith("[S1] 2026-12-13 | Press Release") for line in lines)
    assert any(line.startswith("NOTE: this system only holds announcements") for line in lines)
    assert "is_error" not in tool_result


def test_the_system_prompt_and_tools_are_identical_on_every_call(loaded):
    model = FakeModel(call(GLENMARK), say("Done [S1]."))
    ask(loaded, model)
    assert model.requests[0]["system"] == model.requests[1]["system"] == SYSTEM_PROMPT
    assert model.requests[0]["tools"] == model.requests[1]["tools"] == TOOL_DEFINITIONS


def test_the_run_is_saved_with_its_steps_and_cost(loaded):
    model = FakeModel(call(GLENMARK), say("Done [S1]."))
    result = ask(loaded, model)

    saved = loaded.repo.runs[result.record.id]
    assert saved.status == "ok" and saved.question == "What did Glenmark announce?"
    assert saved.input_tokens == 200 and saved.output_tokens == 100  # two model calls
    assert saved.cost_usd == pytest.approx((200 * 4.0 + 100 * 20.0) / 1_000_000, abs=1e-5)

    spans = loaded.repo.spans[result.record.id]
    assert [(s.kind, s.name) for s in spans] == [
        ("model", "claude-opus-5-5"),
        ("tool", "get_announcements"),
        ("model", "claude-opus-5-5"),
        ("verify", "citations"),
    ]
    assert spans[1].input == {"symbol": "GLENMARK", "days": 7}
    assert spans[1].output["sources"] == 2  # the filing and the coverage record
    assert spans[0].output == {"stop_reason": "tool_use", "tool_calls": ["get_announcements"]}


# --- several tools at once --------------------------------------------------


def test_parallel_tool_calls_return_all_results_in_one_message(loaded):
    model = FakeModel(
        call(
            use("a", "get_announcements", symbol="GLENMARK", days=7),
            use("b", "get_announcements", symbol="JINDALPOLY", days=7),
            use("c", "resolve_company", query="infosys"),
        ),
        say("Glenmark filed one [S1]. Jindal Poly filed two [S3][S4]."),
    )
    result = ask(loaded, model)

    second = model.requests[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]  # one results message
    results = second[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["a", "b", "c"]
    # Ids follow the order the model asked in, not the order the tools finished.
    # Each result is followed by a coverage record; the second tool reuses the first one's id.
    assert results[0]["content"].count("[S1]") == 1 and "[S2]" in results[0]["content"]
    assert "[S3]" in results[1]["content"] and "[S4]" in results[1]["content"]
    assert "INFY | Infosys Limited" in results[2]["content"]
    assert [s.id for s in result.evidence] == ["S1", "S2", "S3", "S4"]
    assert result.status == "ok"


def test_the_same_source_asked_for_twice_keeps_one_id():
    evidence = Evidence()
    source = Source(kind="news", title="Headline", url="https://x.test/1", publisher="x.test")
    first = evidence.register(ToolResult("one", [(source, "text")]))
    second = evidence.register(ToolResult("two", [(source, "text")]))
    assert "[S1]" in first and "[S1]" in second
    assert list(evidence.by_id) == ["S1"]


def test_a_failing_tool_is_reported_to_the_model_and_the_run_continues(loaded):
    model = FakeModel(
        call(use("t1", "get_announcements", symbol="NOPE", days=7)),
        say("I could not find that company, so I have no filings to report."),
    )
    result = ask(loaded, model)

    tool_result = model.requests[1]["messages"][2]["content"][0]
    assert tool_result["is_error"] is True
    assert "resolve_company" in tool_result["content"]
    assert result.status == "ok"


# --- citation checking ------------------------------------------------------


def test_an_invented_citation_is_sent_back_for_repair(loaded):
    model = FakeModel(
        call(GLENMARK),
        say("Glenmark filed a press release [S9]."),
        say("Glenmark filed a press release [S1]."),
    )
    result = ask(loaded, model)

    repair = model.requests[2]
    assert repair["allow_tools"] is False
    assert "S9" in repair["messages"][-1]["content"]
    assert result.answer == "Glenmark filed a press release [S1]."
    assert result.notes == []
    assert [s.kind for s in result.spans if s.kind == "verify"] == ["verify"]
    assert result.spans[-1].output["second_attempt"] is True


def test_a_figure_without_a_citation_is_sent_back_for_repair(loaded):
    model = FakeModel(
        call(GLENMARK),
        say("Glenmark filed 3 documents."),
        say("Glenmark filed one press release [S1]."),
    )
    result = ask(loaded, model)
    assert "state facts without a citation" in model.requests[2]["messages"][-1]["content"]
    assert result.answer == "Glenmark filed one press release [S1]."


def test_unsupported_sentences_are_removed_when_the_repair_fails(loaded):
    bad = "Glenmark filed a press release [S1]. Its profit rose 40% [S7]."
    model = FakeModel(call(GLENMARK), say(bad), say(bad))
    result = ask(loaded, model)

    assert result.status == "ok"
    assert result.answer.startswith("Glenmark filed a press release [S1].")
    assert "40%" not in result.answer
    assert "1 statement(s) were removed" in result.answer
    assert result.notes and result.spans[-1].output["removed_sentences"] == 1


def test_an_answer_with_no_facts_needs_no_citation(loaded):
    model = FakeModel(say("Which company do you mean?"))
    result = ask(loaded, model)
    assert result.status == "ok" and result.sources == []
    assert len(model.requests) == 1


# --- stopping ---------------------------------------------------------------


def test_a_refusal_ends_the_run(loaded):
    refusal = Response("refusal", [], stop_details=StopDetails(category="cyber"))
    result = ask(loaded, FakeModel(refusal))
    assert result.status == "refused"
    assert "category: cyber" in result.answer


def test_a_cut_off_answer_is_an_error(loaded):
    result = ask(loaded, FakeModel(Response("max_tokens", [])))
    assert result.status == "error" and "cut off" in result.answer


def test_the_turn_limit_stops_a_run_and_lists_what_was_found(loaded):
    model = FakeModel(
        call(GLENMARK), call(use("t2", "get_announcements", symbol="GLENMARK", days=7))
    )
    result = ask(loaded, model, budget=Budget(max_turns=2))

    assert result.status == "budget"
    assert "2 model calls" in result.answer
    assert "[S1] Press Release (NSE)" in result.answer
    assert len(model.requests) == 2


def test_the_cost_limit_stops_a_run(loaded):
    expensive = Usage(input_tokens=1_000, output_tokens=30_000)  # about $0.60 at opus prices
    model = FakeModel(Response("tool_use", [GLENMARK], usage=expensive))
    result = ask(loaded, model, budget=Budget(max_cost_usd=0.50))
    assert result.status == "budget" and "$0.50 cost" in result.answer


def test_the_time_limit_stops_a_run(loaded):
    clock = iter([0.0, 0.0, 0.0, 61.0, 61.0, 61.0, 61.0, 61.0])
    recorder = Recorder("claude-opus-5-5", "medium", now=lambda: NOW, monotonic=lambda: next(clock))
    model = FakeModel(call(GLENMARK))
    result = run("q", model=model, ctx=loaded, recorder=recorder, budget=Budget(max_seconds=60))
    assert result.status == "budget" and "60 seconds" in result.answer


def test_api_failures_become_error_results_with_a_clear_message(loaded):
    request = httpx.Request("POST", "https://api.test")
    unplugged = anthropic.APIConnectionError(request=request)
    busy = anthropic.RateLimitError(
        "slow down", response=httpx.Response(429, request=request), body=None
    )
    bad_key = anthropic.AuthenticationError(
        "bad key", response=httpx.Response(401, request=request), body=None
    )

    assert "Could not reach" in ask(loaded, FakeModel(unplugged)).answer
    assert "rate limiting" in ask(loaded, FakeModel(busy)).answer
    assert "rejected the credentials" in ask(loaded, FakeModel(bad_key)).answer
    assert ask(loaded, FakeModel(unplugged)).status == "error"


# --- citation helpers -------------------------------------------------------


def test_citation_markers_are_found_in_every_written_form():
    assert citations.ids_in("A [S2]. B [S1][S3]. C [S1, S4]. D [s5] [S].") == [
        "S2",
        "S1",
        "S3",
        "S4",
    ]


def test_a_citation_written_after_the_full_stop_belongs_to_the_sentence_before():
    report = citations.check("The profit was 40 crore. [S1]", {"S1"})
    assert report.ok


def test_decimal_numbers_do_not_split_sentences():
    sentences = citations.split_sentences("Close was ₹1,284.70 on 11 December [S1]. Next one.")
    assert sentences == ["Close was ₹1,284.70 on 11 December [S1].", " Next one."]


def test_remove_unsupported_keeps_everything_else_and_the_line_layout():
    answer = "Summary\n- Fine fact 1 [S1].\n- Bad fact 2 [S5].\n\nClosing words."
    cleaned, removed = citations.remove_unsupported(answer, {"S1"})
    assert cleaned == "Summary\n- Fine fact 1 [S1].\n\nClosing words."
    assert removed == 1


# --- the real model client --------------------------------------------------


def _client_that_records(sent: dict):
    def create(**kwargs):
        sent.update(kwargs)
        return "response"

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))


def test_the_real_client_sends_effort_cache_and_fallback_but_no_thinking_setting():
    sent: dict = {}
    model = AnthropicModel(_client_that_records(sent), "claude-opus-5-5", "high")
    assert model.create(system="s", tools=[], messages=[]) == "response"

    assert sent["model"] == "claude-opus-5-5"
    assert sent["output_config"] == {"effort": "high"}
    assert sent["cache_control"] == {"type": "ephemeral"}
    assert sent["fallbacks"] == "default" and sent["betas"] == ["server-side-fallback-2026-07-01"]
    assert "thinking" not in sent and "temperature" not in sent
    assert "tool_choice" not in sent


def test_the_real_client_switches_tools_off_for_the_repair_call():
    sent: dict = {}
    AnthropicModel(_client_that_records(sent), "claude-opus-5-5", "medium").create(
        system="s", tools=[], messages=[], allow_tools=False
    )
    assert sent["tool_choice"] == {"type": "none"}


# --- cost and time ----------------------------------------------------------


def test_cost_counts_cache_reads_and_writes_at_their_own_prices():
    cost = cost_usd(
        "claude-opus-5-5",
        input_tokens=1_000_000,
        cache_read=1_000_000,
        cache_write=1_000_000,
        output_tokens=1_000_000,
    )
    assert cost == pytest.approx(4.00 + 0.20 + 5.00 + 20.00)


def test_an_unknown_model_is_priced_at_the_highest_rate():
    assert cost_usd(
        "some-future-model", input_tokens=0, cache_read=0, cache_write=0, output_tokens=1_000_000
    ) == pytest.approx(40.0)


def test_recorder_adds_usage_and_ignores_missing_counts():
    recorder = Recorder("claude-opus-5-5", "medium")
    recorder.add_usage(
        SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=None)
    )
    recorder.add_usage(
        SimpleNamespace(
            input_tokens=1,
            cache_read_input_tokens=7,
            cache_creation_input_tokens=3,
            output_tokens=2,
        )
    )
    assert (
        recorder.input_tokens,
        recorder.cache_read_tokens,
        recorder.cache_write_tokens,
        recorder.output_tokens,
    ) == (11, 7, 3, 7)
    assert recorder.prompt_tokens == 21


def test_the_system_prompt_has_nothing_that_changes_between_requests():
    assert "2026" not in SYSTEM_PROMPT and "Today" not in SYSTEM_PROMPT
    assert "investment advice" in SYSTEM_PROMPT


def test_parallel_tools_really_run_at_the_same_time(loaded, monkeypatch):
    """Two tools that each take 0.3 s must finish in well under 0.6 s together."""
    from mra.tools import registry

    def slow(ctx, **kwargs):
        time.sleep(0.3)
        return ToolResult("ok")

    monkeypatch.setitem(registry._RUNNERS, "get_announcements", slow)
    model = FakeModel(
        call(
            use("a", "get_announcements", symbol="X", days=1),
            use("b", "get_announcements", symbol="Y", days=1),
        ),
        say("Nothing found."),
    )
    started = time.monotonic()
    ask(loaded, model)
    assert time.monotonic() - started < 0.55
    assert timedelta(0) < timedelta(seconds=1)  # keeps the import used if the above is trimmed


def test_the_repair_request_hides_the_earlier_draft_from_the_user():
    report = citations.CitationReport(invalid_ids=["S9"])
    message = citations.correction_request(report, {"S1"})
    assert "has not seen your earlier answer" in message
    assert "do not mention any correction" in message
