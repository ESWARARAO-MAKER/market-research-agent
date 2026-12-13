from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta

import httpx

from mra import sync
from mra.models import DailyPrice
from mra.sources import nse
from mra.sources.http import NotFound  # noqa: F401 - documents what sync relies on
from mra.tools.company import rank
from mra.tools.context import ToolContext
from mra.tools.registry import TOOL_DEFINITIONS, run_tool

from .conftest import NOW, fixture_text, make_fetcher

# --- tool definitions -------------------------------------------------------


def test_every_tool_definition_is_strict_and_closed():
    assert [d["name"] for d in TOOL_DEFINITIONS] == [
        "resolve_company",
        "get_announcements",
        "get_news",
        "get_market_data",
        "search_filings",
    ]
    for definition in TOOL_DEFINITIONS:
        schema = definition["input_schema"]
        assert definition["strict"] is True
        assert schema["additionalProperties"] is False
        assert sorted(schema["required"]) == sorted(schema["properties"])


# --- resolve_company --------------------------------------------------------


def test_resolve_by_symbol_name_and_partial_name(repo):
    companies = repo.all_companies()
    assert rank("infy", companies)[0].symbol == "INFY"
    assert rank("HDFC Bank", companies)[0].symbol == "HDFCBANK"
    assert rank("Reliance Industries Ltd", companies)[0].symbol == "RELIANCE"
    assert rank("glenmark pharma", companies)[0].symbol == "GLENMARK"


def test_resolve_ambiguous_name_returns_all_candidates(ctx):
    result = run_tool(ctx, "resolve_company", {"query": "tata"})
    assert not result.is_error
    for symbol in ("TATASTEEL", "TATAPOWER", "TCS"):
        assert symbol in result.summary


def test_resolve_unknown_company_is_an_error(ctx):
    result = run_tool(ctx, "resolve_company", {"query": "zzz nothing"})
    assert result.is_error


# --- get_announcements ------------------------------------------------------


def test_announcements_tool_lists_filings_with_sources(ctx):
    items = nse.parse_announcements(fixture_text("announcements.xml"), ctx.repo.all_companies())
    ctx.repo.add_announcements(items)

    result = run_tool(ctx, "get_announcements", {"symbol": "jindalpoly", "days": 7})
    text, sources = result.render(first_id=4)

    assert not result.is_error
    assert [s.id for s in sources] == ["S4", "S5", "S6"]  # two filings, then the coverage record
    assert [s.kind for s in sources] == ["announcement", "announcement", "coverage"]
    assert "[S4] 2026-12-13 | Pendency of any litigation" in text
    # Newest first.
    assert sources[0].url.endswith(".xml") and sources[1].url.endswith(".pdf")


def test_announcements_outside_the_window_are_left_out(ctx):
    items = nse.parse_announcements(fixture_text("announcements.xml"), ctx.repo.all_companies())
    old = [replace(a, published_at=a.published_at - timedelta(days=40)) for a in items]
    ctx.repo.add_announcements(old)

    result = run_tool(ctx, "get_announcements", {"symbol": "GLENMARK", "days": 30})
    assert not result.is_error
    assert [src.kind for src, _ in result.items] == ["search"]
    assert "No NSE announcements are stored" in result.summary


def test_unknown_symbol_tells_the_model_what_to_do_next(ctx):
    result = run_tool(ctx, "get_announcements", {"symbol": "NOPE", "days": 7})
    assert result.is_error
    assert "resolve_company" in result.summary


# --- get_news ---------------------------------------------------------------


def test_news_tool_queries_gdelt_once_then_uses_the_cache(repo):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text=fixture_text("gdelt.json"))

    ctx = ToolContext(repo=repo, fetcher=make_fetcher(handler), now=lambda: NOW)

    first = run_tool(ctx, "get_news", {"symbol": "TATASTEEL", "days": 7})
    second = run_tool(ctx, "get_news", {"symbol": "TATASTEEL", "days": 7})

    assert len(requests) == 1
    assert requests[0].url.params["query"] == '"Tata Steel" sourcecountry:IN sourcelang:english'
    assert requests[0].url.params["timespan"] == "7d"
    assert first.render() == second.render()
    text, sources = first.render()
    assert sources[0].kind == "news" and sources[0].publisher == "freepressjournal.in"
    assert "[S1] 2026-12-07 | freepressjournal.in | India Electric Car Registrations" in text


def test_news_tool_keeps_an_empty_answer_only_briefly(repo):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text="{}")

    clock = [NOW]
    ctx = ToolContext(repo=repo, fetcher=make_fetcher(handler), now=lambda: clock[0])

    assert "No news headlines" in run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7}).summary
    run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    assert len(calls) == 1  # still cached

    clock[0] = NOW + timedelta(minutes=11)
    run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    assert len(calls) == 2  # asked again after ten minutes


def test_news_tool_reports_rate_limiting_as_an_error_result(repo):
    busy = "Please limit requests to one every 5 seconds."
    ctx = ToolContext(
        repo=repo, fetcher=make_fetcher(lambda r: httpx.Response(200, text=busy)), now=lambda: NOW
    )
    result = run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    assert result.is_error
    assert "Please limit requests" in result.summary
    assert ctx.repo.cache_get("news:INFY:7", NOW) is None  # failures are never cached


def test_news_tool_turns_a_source_failure_into_an_error_result(repo):
    ctx = ToolContext(
        repo=repo, fetcher=make_fetcher(lambda r: httpx.Response(503)), now=lambda: NOW
    )
    result = run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    assert result.is_error
    assert "could not get its data" in result.summary


# --- get_market_data --------------------------------------------------------


def _price(symbol: str, day: date, prev_close: float, close: float) -> DailyPrice:
    return DailyPrice(
        symbol=symbol,
        day=day,
        prev_close=prev_close,
        open=prev_close,
        high=max(prev_close, close) + 5,
        low=min(prev_close, close) - 5,
        close=close,
        volume=1000,
        delivery_pct=40.0,
    )


def test_market_data_reports_day_and_period_change(ctx):
    ctx.repo.upsert_prices(
        [
            _price("TCS", date(2026, 12, 9), 2500.0, 2600.0),
            _price("TCS", date(2026, 12, 10), 2600.0, 2670.10),
            _price("TCS", date(2026, 12, 11), 2670.10, 2646.60),
            _price("TCS", date(2026, 6, 1), 2000.0, 2100.0),  # outside the 1mo window
        ]
    )
    result = run_tool(ctx, "get_market_data", {"symbol": "TCS", "period": "1mo"})
    text, sources = result.render()

    assert not result.is_error
    assert "covering 3 trading day(s)" in text
    assert "2026-12-11 close ₹2,646.60 (-0.88% vs previous close ₹2,670.10)" in text
    assert "change since 2026-12-09: +1.79% (from ₹2,600.00)" in text
    assert "period high ₹2,675.10, low ₹2,495.00" in text
    assert sources[0].url.endswith("sec_bhavdata_full_11122026.csv")


def test_market_data_without_stored_prices_is_an_error(ctx):
    result = run_tool(ctx, "get_market_data", {"symbol": "INFY", "period": "1y"})
    assert result.is_error
    assert "No price data is stored" in result.summary


# --- registry safety --------------------------------------------------------


def test_run_tool_never_raises(ctx):
    assert run_tool(ctx, "no_such_tool", {}).is_error
    assert run_tool(ctx, "get_news", {"wrong": "input"}).is_error


# --- sync jobs --------------------------------------------------------------


def test_sync_prices_skips_weekends_stored_days_and_missing_files(repo):
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path.rsplit("_", 1)[-1])
        if "11122026" in request.url.path:
            return httpx.Response(200, text=fixture_text("bhavcopy.csv"))
        return httpx.Response(404)  # a holiday

    repo.upsert_prices([_price("TCS", date(2026, 12, 9), 1.0, 1.0)])  # already stored
    loaded = sync.sync_prices(repo, make_fetcher(handler), today=date(2026, 12, 13), days=6)

    # 13th and 12th are a weekend, the 9th is stored: only the 11th, 10th and 8th are asked for.
    assert requested == ["11122026.csv", "10122026.csv", "08122026.csv"]
    assert loaded == [date(2026, 12, 11)]
    assert repo.price_history("RELIANCE", date(2026, 12, 1))[0].close == 1284.70


def test_sync_announcements_counts_only_new_items(repo):
    fetcher = make_fetcher(lambda r: httpx.Response(200, text=fixture_text("announcements.xml")))
    assert sync.sync_announcements(repo, fetcher) == (4, 4)
    assert sync.sync_announcements(repo, fetcher) == (4, 0)


def test_announcements_say_when_the_records_start_after_the_window(ctx):
    items = nse.parse_announcements(fixture_text("announcements.xml"), ctx.repo.all_companies())
    ctx.repo.add_announcements(items)  # the oldest was published late on 12 December

    wide = run_tool(ctx, "get_announcements", {"symbol": "GLENMARK", "days": 30})
    assert "NOTE: this system only holds announcements from 2026-12-13 onward" in wide.summary
    assert "Do not say the company filed only these" in wide.summary

    empty = run_tool(ctx, "get_announcements", {"symbol": "TCS", "days": 30})
    assert "NOTE: this system only holds announcements" in empty.summary


def test_announcements_add_no_warning_when_the_records_cover_the_whole_window(ctx):
    items = nse.parse_announcements(fixture_text("announcements.xml"), ctx.repo.all_companies())
    ctx.repo.add_announcements(
        [replace(a, published_at=a.published_at - timedelta(days=40)) for a in items]
    )
    ctx.repo.add_announcements(items)  # records now reach back 40 days

    covered = run_tool(ctx, "get_announcements", {"symbol": "GLENMARK", "days": 7})
    assert "NOTE" not in covered.summary


def test_resolve_flags_an_exact_symbol_match_so_the_model_need_not_ask(ctx):
    from mra.models import Company

    ctx.repo.upsert_companies([Company("RPOWER", "Reliance Power Limited", "INE614G01033")])
    result = run_tool(ctx, "resolve_company", {"query": "reliance"})
    lines = result.summary.splitlines()
    assert lines[0] == "Exact symbol match for 'reliance': RELIANCE | Reliance Industries Limited"
    assert "RPOWER | Reliance Power Limited" in result.summary

    vague = run_tool(ctx, "resolve_company", {"query": "tata"})
    assert "Exact symbol match" not in vague.summary


def test_a_failed_news_source_is_not_retried_for_five_minutes(repo):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(429, text="Please limit requests to one every 5 seconds.")

    clock = [NOW]
    ctx = ToolContext(repo=repo, fetcher=make_fetcher(handler), now=lambda: clock[0])

    first = run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    second = run_tool(ctx, "get_news", {"symbol": "TCS", "days": 7})
    assert first.is_error and second.is_error
    assert "failed a moment ago" in second.summary
    assert len(requests) == 1  # the second question did not wait for the source

    clock[0] = NOW + timedelta(minutes=6)
    run_tool(ctx, "get_news", {"symbol": "TCS", "days": 7})
    assert len(requests) == 2  # tried again after five minutes


def test_a_coverage_limit_and_an_empty_search_can_be_cited(ctx):
    items = nse.parse_announcements(fixture_text("announcements.xml"), ctx.repo.all_companies())
    ctx.repo.add_announcements(items)

    with_data = run_tool(ctx, "get_announcements", {"symbol": "GLENMARK", "days": 30})
    text, sources = with_data.render()
    assert [s.kind for s in sources] == ["announcement", "coverage"]
    assert "[S2] Stored announcements begin on 2026-12-13; nothing earlier is held." in text

    nothing = run_tool(ctx, "get_announcements", {"symbol": "TCS", "days": 30})
    kinds = [src.kind for src, _ in nothing.items]
    assert kinds == ["search", "coverage"]
    assert nothing.items[0][0].title == "Search of stored NSE announcements for TCS, last 30 days"


def test_an_empty_news_search_can_be_cited(repo):
    ctx = ToolContext(
        repo=repo, fetcher=make_fetcher(lambda r: httpx.Response(200, text="{}")), now=lambda: NOW
    )
    result = run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    assert [src.kind for src, _ in result.items] == ["search"]


# --- GNews ----------------------------------------------------------------------------


def gnews_ctx(repo, handler, key="secret-key-123"):
    return ToolContext(repo=repo, fetcher=make_fetcher(handler), now=lambda: NOW, gnews_api_key=key)


def test_news_uses_gnews_when_a_key_is_set_and_counts_the_call(repo):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, text=fixture_text("gnews.json"))

    ctx = gnews_ctx(repo, handler)
    result = run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    assert (
        not result.is_error and len(result.items) == 1
    )  # the duplicate and the bad date are dropped
    source, text = result.items[0]
    assert (source.kind, source.publisher) == ("news", "Example Business")
    assert "gnews.io" in str(seen[0].url) and "q=%22Infosys" in str(seen[0].url)
    assert "from=2026-12-06T12%3A00%3A00Z" in str(seen[0].url)
    assert repo.api_calls("gnews", NOW.date()) == 1

    run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})  # served from the six-hour cache
    assert len(seen) == 1 and repo.api_calls("gnews", NOW.date()) == 1


def test_news_stops_at_the_daily_limit_without_calling_gnews(repo):
    for _ in range(100):
        repo.count_api_call("gnews", NOW.date())
    ctx = gnews_ctx(repo, lambda r: (_ for _ in ()).throw(AssertionError("must not call")))
    result = run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    assert result.is_error and "daily limit of 100 GNews calls" in result.summary


def test_the_gnews_key_never_appears_in_an_error(repo):
    ctx = gnews_ctx(repo, lambda r: httpx.Response(403, json={"errors": ["bad key"]}))
    result = run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7})
    assert result.is_error and "secret-key-123" not in result.summary
    assert repo.api_calls("gnews", NOW.date()) == 1  # a failed call still counts


def test_gnews_error_body_is_a_source_error(repo):
    ctx = gnews_ctx(repo, lambda r: httpx.Response(200, json={"errors": ["x"]}))
    assert run_tool(ctx, "get_news", {"symbol": "INFY", "days": 7}).is_error


def test_gnews_drops_the_same_headline_published_under_another_url():
    from mra.sources import gnews

    def article(url, title):
        return {
            "title": title,
            "url": url,
            "publishedAt": "2026-12-12T09:30:00Z",
            "source": {"name": "P"},
        }

    body = json.dumps(
        {
            "articles": [
                article("https://a/1", "Infosys wins deal"),
                article("https://b/2", "INFOSYS  wins deal"),
                article("https://c/3", "Other story"),
            ]
        }
    )
    assert [n.url for n in gnews.parse_articles(body)] == ["https://a/1", "https://c/3"]
