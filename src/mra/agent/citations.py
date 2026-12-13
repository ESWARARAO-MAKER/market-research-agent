"""Check that an answer's citations are real.

This proves that every cited id exists in the evidence gathered during the run, and
that sentences with figures carry a citation. It does not prove that a source *supports*
the sentence that cites it. The evaluation measures that separately.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mra.models import Source

_MARKER = re.compile(r"\[(S\d+(?:\s*,\s*S\d+)*)\]")
_ID = re.compile(r"S\d+")
_SENTENCE = re.compile(r"(?s).+?(?:(?<=[.!?])(?=\s)|$)")
_MARKER_ONLY = re.compile(r"^(?:\[S\d+(?:\s*,\s*S\d+)*\]\s*)+$")


def ids_in(text: str) -> list[str]:
    """Every cited id, in order of first use, without repeats."""
    seen: dict[str, None] = {}
    for marker in _MARKER.findall(text):
        for source_id in _ID.findall(marker):
            seen.setdefault(source_id)
    return list(seen)


def split_sentences(line: str) -> list[str]:
    """Split one line into sentences. A citation written after the full stop stays with
    the sentence before it."""
    sentences: list[str] = []
    for fragment in _SENTENCE.findall(line):
        if not fragment.strip():
            continue
        if sentences and _MARKER_ONLY.match(fragment.strip()):
            sentences[-1] = sentences[-1].rstrip() + " " + fragment.strip()
        else:
            sentences.append(fragment)
    return sentences


def states_a_fact(sentence: str) -> bool:
    """A sentence with a number or date in it needs a citation.

    This is a deliberately simple rule. It misses factual sentences with no digits,
    which is one reason the evaluation also grades citations by hand-checked rubric.
    """
    return bool(re.search(r"\d", _MARKER.sub("", sentence)))


@dataclass
class CitationReport:
    invalid_ids: list[str] = field(default_factory=list)
    uncited: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.invalid_ids and not self.uncited


def check(answer: str, valid_ids: set[str]) -> CitationReport:
    report = CitationReport()
    for line in answer.splitlines():
        for sentence in split_sentences(line):
            cited = ids_in(sentence)
            for source_id in cited:
                if source_id not in valid_ids and source_id not in report.invalid_ids:
                    report.invalid_ids.append(source_id)
            if not cited and states_a_fact(sentence):
                report.uncited.append(sentence.strip())
    return report


def correction_request(report: CitationReport, valid_ids: set[str]) -> str:
    """The message that asks the model to fix its own citations."""
    problems = []
    if report.invalid_ids:
        problems.append(
            "These cited ids do not exist in the tool results: "
            + ", ".join(report.invalid_ids)
            + "."
        )
    if report.uncited:
        listed = "\n".join(f"- {s}" for s in report.uncited)
        problems.append(f"These sentences state facts without a citation:\n{listed}")
    available = ", ".join(sorted(valid_ids, key=lambda i: int(i[1:]))) or "none"
    return (
        "Your answer has citation problems.\n\n"
        + "\n\n".join(problems)
        + f"\n\nIds available: {available}.\n"
        "Write the corrected answer now. The user has not seen your earlier answer, so write it in "
        "full as if for the first time, and do not mention any correction, earlier draft or "
        "removed statement. Cite only available ids. Leave out any statement you cannot support "
        "from the tool results. Do not call any tools."
    )


def remove_unsupported(answer: str, valid_ids: set[str]) -> tuple[str, int]:
    """Drop every sentence that cites an unknown id or states a fact without a citation."""
    kept_lines: list[str] = []
    removed = 0
    for line in answer.splitlines():
        if not line.strip():
            kept_lines.append(line)
            continue
        kept = []
        for sentence in split_sentences(line):
            cited = ids_in(sentence)
            unknown = any(source_id not in valid_ids for source_id in cited)
            if unknown or (not cited and states_a_fact(sentence)):
                removed += 1
            else:
                kept.append(sentence.strip() if kept else sentence.rstrip())
        if kept:
            kept_lines.append(" ".join(kept))
    return "\n".join(kept_lines).strip(), removed


def cited_sources(answer: str, evidence: dict[str, Source]) -> list[Source]:
    """The sources the answer actually uses, in order of first use."""
    return [evidence[i] for i in ids_in(answer) if i in evidence]
