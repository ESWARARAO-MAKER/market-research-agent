"""Reading reports and searching them. No real PDF, model or database is used."""

from __future__ import annotations

import httpx
import pytest

from mra.models import Document, NewPassage
from mra.rag import ingest as ingest_module
from mra.rag.chunk import split_page
from mra.rag.ingest import ingest_pdf
from mra.rag.search import fuse, search
from mra.rag.terms import query_terms
from mra.tools.context import ToolContext
from mra.tools.registry import run_tool

from .conftest import NOW, make_fetcher
from .fakes import HashingEmbedder

EMBEDDER = HashingEmbedder()


def words(n: int, prefix: str = "w") -> str:
    return " ".join(f"{prefix}{i}" for i in range(n))


# --- chunking -----------------------------------------------------------------


def test_a_short_page_is_one_passage_and_a_tiny_page_is_none():
    assert len(split_page(words(100))) == 1
    assert split_page(words(39)) == []  # a header or caption
    assert split_page("") == []


def test_long_pages_are_split_with_overlap_and_nothing_is_lost():
    passages = split_page(words(700))
    assert [len(p.split()) for p in passages] == [300, 300, 200]
    # Each passage starts 250 words after the last, so 50 words are shared.
    assert passages[1].split()[0] == "w250" and passages[2].split()[0] == "w500"
    assert passages[0].split()[-50:] == passages[1].split()[:50]
    covered = {w for p in passages for w in p.split()}
    assert covered == {f"w{i}" for i in range(700)}


def test_a_page_of_exactly_one_window_gives_one_passage():
    assert len(split_page(words(300))) == 1
    assert len(split_page(words(301))) == 2  # the second one is short but above the minimum


def test_line_breaks_become_spaces_and_bad_settings_are_refused():
    assert split_page("a\nb\n" * 30)[0].startswith("a b a b")
    with pytest.raises(ValueError):
        split_page("x " * 100, chunk_words=50, overlap_words=50)


# --- search terms and fusion ------------------------------------------------------


def test_query_terms_keep_numbers_and_drop_filler():
    terms = query_terms("What was the operating margin in FY26, 24.5%?")
    assert terms == ["operating", "margin", "fy26", "24", "5"]
    assert query_terms("the of and") == []


def _hit(pid):
    from mra.models import PassageHit

    return PassageHit(pid, "INFY", 2026, "t", "u", pid, f"text {pid}")


def test_fusion_rewards_passages_that_both_searches_like():
    by_meaning = [_hit(1), _hit(2), _hit(3)]
    by_words = [_hit(3), _hit(4), _hit(1)]
    merged = [h.passage_id for h in fuse([by_meaning, by_words])]
    # 1 is first and third, 3 is third and first: they tie and 1 wins on id. 2 and 4 follow.
    assert merged[:2] == [1, 3]
    assert set(merged) == {1, 2, 3, 4}


def test_fusion_of_one_list_keeps_its_order():
    assert [h.passage_id for h in fuse([[_hit(5), _hit(2)]])] == [5, 2]


# --- searching stored reports ------------------------------------------------------


def store(repo, symbol, year, pages, title="Report"):
    doc = Document(
        symbol,
        "annual_report",
        year,
        title,
        f"https://x.test/{symbol}{year}.pdf",
        f"sha-{symbol}{year}",
    )
    passages = [NewPassage(n, text, EMBEDDER.embed_passages([text])[0]) for n, text in pages]
    repo.add_document(doc, passages)


REVENUE = "revenue from operations grew strongly this year across all consolidated segments " * 4
RISK = "cybersecurity risk and data privacy regulation remain key risks for the business " * 4
OTHER = "employee training hours and campus hiring programmes expanded again " * 4


def test_search_returns_the_matching_passage_first_and_respects_company_and_year(repo):
    store(repo, "INFY", 2026, [(10, REVENUE), (20, RISK), (30, OTHER)])
    store(repo, "INFY", 2025, [(5, "revenue from operations in the earlier year " * 8)])
    store(repo, "TCS", 2026, [(7, "revenue from operations at TCS " * 8)])

    hits = search(repo, EMBEDDER, "INFY", "revenue from operations", fiscal_year=2026)
    assert hits[0].page == 10
    assert {h.symbol for h in hits} == {"INFY"} and {h.fiscal_year for h in hits} == {2026}

    all_years = search(repo, EMBEDDER, "INFY", "revenue from operations", fiscal_year=None)
    assert {h.fiscal_year for h in all_years} == {2025, 2026}


def test_hybrid_search_finds_a_passage_by_an_exact_figure(repo):
    figure = "profit for the year was 1,24,717 crore after tax adjustments " * 3
    filler = [
        (n, f"{w} discussion of general business environment and outlook " * 5)
        for n, w in enumerate(["alpha", "beta", "gamma", "delta"], start=1)
    ]
    store(repo, "RELIANCE", 2026, [*filler, (50, figure)])
    hybrid = search(repo, EMBEDDER, "RELIANCE", "1,24,717", mode="hybrid")
    assert hybrid[0].page == 50
    with pytest.raises(ValueError):
        search(repo, EMBEDDER, "RELIANCE", "x", mode="nope")


def test_a_document_cannot_be_stored_twice(repo):
    store(repo, "INFY", 2026, [(1, REVENUE)])
    with pytest.raises(ValueError):
        store(repo, "INFY", 2026, [(1, REVENUE)])


# --- ingesting a file ----------------------------------------------------------------


def test_ingest_reads_pages_embeds_them_and_skips_the_same_file_next_time(
    repo, tmp_path, monkeypatch
):
    pdf = tmp_path / "INFY.pdf"
    pdf.write_bytes(b"pretend pdf bytes")
    pages = ["", words(120), "short", words(700, "x")]
    monkeypatch.setattr(ingest_module, "read_pages", lambda path: pages)
    progress = []

    result = ingest_pdf(
        repo,
        EMBEDDER,
        pdf,
        symbol="INFY",
        fiscal_year=2026,
        title="Infosys AR",
        url="https://x.test/a.pdf",
        progress=lambda done, total: progress.append((done, total)),
    )
    assert (result.skipped, result.pages, result.empty_pages, result.passages) == (False, 4, 2, 4)
    assert progress[-1] == (4, 4)
    [doc] = repo.list_documents()
    assert (doc.symbol, doc.fiscal_year, doc.title) == ("INFY", 2026, "Infosys AR")
    # Page numbers are PDF page numbers from 1: page 2 gives one passage, page 4 gives three.
    assert [p.page for _, _, p in repo._passages] == [2, 4, 4, 4]

    again = ingest_pdf(
        repo, EMBEDDER, pdf, symbol="INFY", fiscal_year=2026, title="Infosys AR", url="u"
    )
    assert again.skipped and len(repo.list_documents()) == 1


def test_ingest_refuses_a_company_that_is_not_listed(repo, tmp_path):
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"x")
    with pytest.raises(ValueError, match="sync companies"):
        ingest_pdf(repo, EMBEDDER, pdf, symbol="NOSUCH", fiscal_year=2026, title="t", url="u")


# --- the search_filings tool ------------------------------------------------------------


@pytest.fixture
def filings_ctx(repo):
    store(
        repo,
        "INFY",
        2026,
        [(10, REVENUE), (20, RISK)],
        title="Infosys Integrated Annual Report 2025-26",
    )

    def no_network(request):
        raise AssertionError("unexpected request")

    return ToolContext(
        repo=repo, fetcher=make_fetcher(no_network), now=lambda: NOW, embedder=EMBEDDER
    )


def test_search_filings_returns_citable_passages_with_page_links(filings_ctx):
    result = run_tool(
        filings_ctx,
        "search_filings",
        {"symbol": "infy", "query": "cybersecurity risk", "fiscal_year": 2026},
    )
    assert not result.is_error
    source, text = result.items[0]
    assert source.kind == "filing" and source.locator == "PDF page 20"
    assert source.url == "https://x.test/INFY2026.pdf#page=20"
    assert source.title == "Infosys Integrated Annual Report 2025-26, PDF page 20"
    assert "cybersecurity" in text
    assert "PDF page numbers" in result.summary and "units" in result.summary


def test_search_filings_names_what_is_available_when_it_cannot_search(filings_ctx):
    unloaded = run_tool(
        filings_ctx, "search_filings", {"symbol": "TCS", "query": "risk", "fiscal_year": None}
    )
    assert unloaded.is_error and "INFY (FY2026)" in unloaded.summary

    wrong_year = run_tool(
        filings_ctx, "search_filings", {"symbol": "INFY", "query": "risk", "fiscal_year": 2024}
    )
    assert wrong_year.is_error and "Loaded: FY2026" in wrong_year.summary

    unknown = run_tool(
        filings_ctx, "search_filings", {"symbol": "NOSUCH", "query": "risk", "fiscal_year": None}
    )
    assert unknown.is_error and "resolve_company" in unknown.summary


def test_search_filings_without_an_embedder_says_so(repo):
    ctx = ToolContext(
        repo=repo, fetcher=make_fetcher(lambda r: httpx.Response(500)), now=lambda: NOW
    )
    result = run_tool(
        ctx, "search_filings", {"symbol": "INFY", "query": "risk", "fiscal_year": None}
    )
    assert result.is_error and "not set up" in result.summary


def test_an_empty_report_search_can_be_cited(filings_ctx):
    filings_ctx.repo.search_by_vector = lambda *args, **kwargs: []  # nothing matches by meaning
    result = run_tool(
        filings_ctx, "search_filings", {"symbol": "INFY", "query": "zzzz", "fiscal_year": None}
    )
    assert not result.is_error and [s.kind for s, _ in result.items] == ["search"]


# --- command line and downloads ------------------------------------------------------------


def test_command_line_arguments_accept_null_and_integers_for_search_filings():
    from mra.cli import _parse_tool_args
    from mra.tools import filings

    schema = filings.DEFINITION["input_schema"]
    assert (
        _parse_tool_args(["symbol=INFY", "query=margin", "fiscal_year=2026"], schema)["fiscal_year"]
        == 2026
    )
    assert _parse_tool_args(["fiscal_year=null"], schema) == {"fiscal_year": None}


def test_fetcher_can_download_bytes():
    fetcher = make_fetcher(lambda r: httpx.Response(200, content=b"%PDF-1.7 data"))
    assert fetcher.get_bytes("https://example.test/a.pdf") == b"%PDF-1.7 data"
