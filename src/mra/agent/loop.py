"""The agent loop: ask the model, run the tools it requests, repeat until it answers.

The steps, in order:
1. Send the conversation and the tool definitions to the model.
2. Check why it stopped. A refusal or a cut-off ends the run.
3. If it asked for tools, run them (several at once if it asked for several), give every
   source an id, and send ALL the results back in one user message.
4. When it gives a final answer, check the citations (once more with the model, then by
   removing what cannot be sourced), and save the run.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import anthropic

from mra.agent import citations
from mra.agent.budget import Budget
from mra.agent.evidence import Evidence
from mra.agent.model import ModelClient
from mra.agent.prompt import SYSTEM_PROMPT
from mra.models import RunRecord, Source, SpanRecord, ToolResult
from mra.sources.nse import IST
from mra.tools.context import ToolContext
from mra.tools.registry import TOOL_DEFINITIONS, run_tool
from mra.tracing.recorder import Recorder

MAX_PARALLEL_TOOLS = 4
SPAN_TEXT_LIMIT = 300


@dataclass
class RunResult:
    status: str  # "ok" | "refused" | "error" | "budget"
    answer: str
    sources: list[Source]  # the sources the answer cites, in order of first use
    evidence: list[Source]  # everything the tools returned
    record: RunRecord
    spans: list[SpanRecord] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _text_of(response: Any) -> str:
    return "\n".join(b.text for b in response.content if b.type == "text").strip()


def _clip(text: str) -> str:
    return text if len(text) <= SPAN_TEXT_LIMIT else text[: SPAN_TEXT_LIMIT - 1] + "…"


def run(
    question: str,
    *,
    model: ModelClient,
    ctx: ToolContext,
    recorder: Recorder,
    budget: Budget,
) -> RunResult:
    evidence = Evidence()
    today = ctx.now().astimezone(IST).date()
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": f"Today's date: {today:%Y-%m-%d}.\n\n{question}"}
    ]
    notes: list[str] = []

    def finish(status: str, answer: str) -> RunResult:
        record, spans = recorder.finish(question, answer, status)
        ctx.repo.save_run(record, spans)
        return RunResult(
            status=status,
            answer=answer,
            sources=citations.cited_sources(answer, evidence.by_id),
            evidence=list(evidence.by_id.values()),
            record=record,
            spans=spans,
            notes=notes,
        )

    def call_model(allow_tools: bool = True) -> Any:
        with recorder.span("model", model.model) as span:
            response = model.create(
                system=SYSTEM_PROMPT,
                tools=TOOL_DEFINITIONS,
                messages=messages,
                allow_tools=allow_tools,
            )
            recorder.add_usage(response.usage)
            span.output = {
                "stop_reason": response.stop_reason,
                "tool_calls": [b.name for b in response.content if b.type == "tool_use"],
            }
        return response

    def stopped_early(response: Any) -> RunResult | None:
        """A refusal or cut-off ends the run. Returns None when the response is usable."""
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None)
            reason = f" (category: {category})" if category else ""
            return finish("refused", f"The model declined to answer this request{reason}.")
        if response.stop_reason == "max_tokens":
            return finish("error", "The answer was cut off before it was finished. Try again.")
        return None

    turns = 0
    try:
        while True:
            limit = budget.exceeded(
                turns=turns,
                prompt_tokens=recorder.prompt_tokens,
                seconds=recorder.elapsed,
                cost_usd=recorder.cost_usd,
            )
            if limit:
                found = evidence.listing() or "No sources were found."
                return finish(
                    "budget",
                    f"I stopped before finishing because this question reached its {limit} "
                    f"limit. Sources found so far:\n{found}",
                )

            response = call_model()
            turns += 1
            early = stopped_early(response)
            if early:
                return early
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "end_turn":
                break
            if response.stop_reason != "tool_use":
                return finish("error", f"The model stopped unexpectedly ({response.stop_reason}).")

            calls = [b for b in response.content if b.type == "tool_use"]
            messages.append({"role": "user", "content": _run_tools(calls, ctx, recorder, evidence)})

        return _verify(response, messages, evidence, recorder, call_model, stopped_early, finish)

    except anthropic.RateLimitError:
        return finish("error", "The model service is rate limiting requests. Try again shortly.")
    except anthropic.AuthenticationError:
        return finish("error", "The model service rejected the credentials.")
    except anthropic.APIStatusError as exc:
        return finish("error", f"The model service returned an error (HTTP {exc.status_code}).")
    except anthropic.APIConnectionError:
        return finish("error", "Could not reach the model service. Check the network connection.")


def _run_tools(
    calls: list[Any], ctx: ToolContext, recorder: Recorder, evidence: Evidence
) -> list[dict[str, Any]]:
    """Run the requested tools at the same time, then number their sources in request order.

    Numbering happens after all tools finish and follows the order the model asked in, so the
    ids a run produces do not depend on which tool happened to finish first.
    """

    def run_one(call: Any) -> ToolResult:
        with recorder.span("tool", call.name, input=dict(call.input)) as span:
            result = run_tool(ctx, call.name, dict(call.input))
            span.output = {
                "summary": _clip(result.summary),
                "sources": len(result.items),
                "is_error": result.is_error,
            }
        return result

    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_TOOLS) as pool:
        results = list(pool.map(run_one, calls))

    blocks: list[dict[str, Any]] = []
    for call, result in zip(calls, results, strict=True):
        block: dict[str, Any] = {
            "type": "tool_result",
            "tool_use_id": call.id,
            "content": evidence.register(result),
        }
        if result.is_error:
            block["is_error"] = True
        blocks.append(block)
    return blocks


def _verify(
    response: Any,
    messages: list[dict[str, Any]],
    evidence: Evidence,
    recorder: Recorder,
    call_model: Any,
    stopped_early: Any,
    finish: Any,
) -> RunResult:
    answer = _text_of(response)
    valid_ids = evidence.ids
    notes: list[str] = []

    with recorder.span("verify", "citations") as span:
        report = citations.check(answer, valid_ids)
        span.output = {
            "invalid_ids": report.invalid_ids,
            "uncited_sentences": len(report.uncited),
            "second_attempt": False,
            "removed_sentences": 0,
        }

        if not report.ok:
            # One chance for the model to repair its own answer, without calling tools.
            messages.append(
                {"role": "user", "content": citations.correction_request(report, valid_ids)}
            )
            second = call_model(allow_tools=False)
            early = stopped_early(second)
            if early:
                return early
            answer = _text_of(second)
            report = citations.check(answer, valid_ids)
            span.output["second_attempt"] = True

        if not report.ok:
            answer, removed = citations.remove_unsupported(answer, valid_ids)
            span.output["removed_sentences"] = removed
            note = (
                f"{removed} statement(s) were removed because they could not be tied to a "
                "source found in this run."
            )
            answer = f"{answer}\n\nNote: {note}".strip()
            notes.append(note)

    result: RunResult = finish("ok", answer)
    result.notes.extend(notes)
    return result
