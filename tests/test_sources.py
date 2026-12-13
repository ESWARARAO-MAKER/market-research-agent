from __future__ import annotations

from datetime import date

import httpx
import pytest

from mra.sources import news, nse
from mra.sources.http import NotFound, SourceError

from .conftest import fixture_text, make_fetcher

# --- NSE company list -------------------------------------------------------


def test_equity_list_reads_symbol_name_and_isin():
    companies = nse.parse_equity_list(fixture_text("equity_list.csv"))
    by_symbol = {c.symbol: c for c in companies}
    assert len(companies) == 8
    assert by_symbol["INFY"].name == "Infosys Limited"
    assert by_symbol["INFY"].isin == "INE009A01021"


def test_equity_list_with_unknown_format_is_an_error():
    with pytest.raises(SourceError):
        nse.parse_equity_list("something,else\n1,2\n")


# --- NSE announcements ------------------------------------------------------


def test_announcements_are_parsed_and_matched_to_symbols():
    companies = nse.parse_equity_list(fixture_text("equity_list.csv"))
    items = nse.parse_announcements(fixture_text("announcements.xml"), companies)

    assert len(items) == 4
    glenmark = next(a for a in items if a.symbol == "GLENMARK")
    assert glenmark.company_name == "Glenmark Pharmaceuticals Limited"
    assert glenmark.published_at.isoformat() == "2026-12-13T04:03:18+05:30"
    assert glenmark.url.endswith(".pdf")
    assert "|SUBJECT:" not in glenmark.description


def test_announcement_name_matching_ignores_case():
    # The feed writes one item's company name in capitals inside the description,
    # and both Jindal items must still map to the same symbol through the title.
    companies = nse.parse_equity_list(fixture_text("equity_list.csv"))
    items = nse.parse_announcements(fixture_text("announcements.xml"), companies)
    assert [a.symbol for a in items].count("JINDALPOLY") == 2
    assert nse.normalise_name("JINDAL POLY FILMS LTD.") == "jindal poly films limited"


def test_announcement_from_unlisted_name_keeps_symbol_empty():
    companies = nse.parse_equity_list(fixture_text("equity_list.csv"))
    items = nse.parse_announcements(fixture_text("announcements.xml"), companies)
    tac = next(a for a in items if a.company_name == "TAC Infosec Limited")
    assert tac.symbol is None
    assert tac.subject == "General Updates"


def test_broken_announcements_feed_is_an_error():
    with pytest.raises(SourceError):
        nse.parse_announcements("<rss><channel><item>", [])


# --- NSE daily prices -------------------------------------------------------


def test_bhavcopy_rows_become_prices():
    prices = {p.symbol: p for p in nse.parse_bhavcopy(fixture_text("bhavcopy.csv"))}
    reliance = prices["RELIANCE"]
    assert reliance.day == date(2026, 12, 11)
    assert reliance.close == 1284.70
    assert reliance.prev_close == 1278.80
    assert reliance.volume == 13572546
    assert reliance.delivery_pct == 48.80


def test_bhavcopy_dash_means_no_delivery_figure():
    prices = {p.symbol: p for p in nse.parse_bhavcopy(fixture_text("bhavcopy.csv"))}
    assert prices["21STCENMGM"].delivery_pct is None


def test_bhavcopy_prefers_eq_series_and_skips_other_instruments():
    header = fixture_text("bhavcopy.csv").splitlines()[0]
    rows = [
        "ABC, BE, 11-Dec-2026, 10, 10, 11, 9, 10, 10.5, 10, 100, 1, 1, 50, 50",
        "ABC, EQ, 11-Dec-2026, 20, 20, 21, 19, 20, 20.5, 20, 200, 1, 1, 50, 25",
        "ABC, N1, 11-Dec-2026, 30, 30, 31, 29, 30, 30.5, 30, 300, 1, 1, 50, 25",
    ]
    prices = nse.parse_bhavcopy("\n".join([header, *rows]))
    assert len(prices) == 1
    assert prices[0].close == 20.5


def test_bhavcopy_url_uses_day_month_year():
    assert nse.bhavcopy_url(date(2026, 12, 11)).endswith("sec_bhavdata_full_11122026.csv")


# --- GDELT news -------------------------------------------------------------


def test_news_articles_are_parsed():
    items = news.parse_articles(fixture_text("gdelt.json"))
    assert len(items) == 1
    assert items[0].publisher == "freepressjournal.in"
    assert items[0].published_at.isoformat() == "2026-12-07T11:45:00+00:00"


def test_news_title_spacing_is_repaired():
    raw = "Registrations Surge 95 . 5 % To 33 , 420 Units In November ; Tata Leads"
    expected = "Registrations Surge 95.5% To 33,420 Units In November; Tata Leads"
    assert news.clean_title(raw) == expected


def test_news_search_name_drops_limited():
    assert news.search_name("Tata Steel Limited") == "Tata Steel"
    assert news.search_name("Some Co Ltd.") == "Some Co"


def test_news_plain_text_reply_is_an_error():
    with pytest.raises(SourceError, match="Please limit requests"):
        news.parse_articles("Please limit requests to one every 5 seconds.")


def test_news_empty_reply_means_no_articles():
    assert news.parse_articles("{}") == []


# --- shared HTTP client -----------------------------------------------------


def test_fetcher_retries_a_busy_server_then_succeeds():
    replies = iter([httpx.Response(503), httpx.Response(200, text="ok")])
    fetcher = make_fetcher(lambda request: next(replies))
    assert fetcher.get_text("https://example.test/data") == "ok"


def test_fetcher_gives_up_after_repeated_failures():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500)

    with pytest.raises(SourceError, match=r"did not respond after 3 attempt\(s\)"):
        make_fetcher(handler).get_text("https://example.test/data")
    assert len(calls) == 3


def test_fetcher_reports_missing_resource_without_retrying():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(404)

    with pytest.raises(NotFound):
        make_fetcher(handler).get_text("https://example.test/missing")
    assert len(calls) == 1


def test_fetcher_does_not_retry_a_refusal():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(403)

    with pytest.raises(SourceError, match="refused"):
        make_fetcher(handler).get_text("https://example.test/blocked")
    assert len(calls) == 1


def test_fetcher_waits_between_requests_to_the_same_host():
    import mra.sources.http as http_module

    sleeps: list[float] = []
    time_now = [100.0]
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="ok")))
    fetcher = http_module.Fetcher(
        "test-agent",
        client=client,
        min_interval=1.0,
        sleep=sleeps.append,
        clock=lambda: time_now[0],
    )
    fetcher.get_text("https://example.test/a")
    time_now[0] += 0.25
    fetcher.get_text("https://example.test/b")
    assert sleeps == [0.75]


def test_fetcher_uses_a_longer_gap_for_hosts_that_ask_for_one():
    import mra.sources.http as http_module

    sleeps: list[float] = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="ok")))
    fetcher = http_module.Fetcher(
        "test-agent",
        client=client,
        host_intervals={"slow.test": 6.0},
        sleep=sleeps.append,
        clock=lambda: 50.0,
    )
    fetcher.get_text("https://slow.test/a")
    fetcher.get_text("https://slow.test/b")
    fetcher.get_text("https://example.test/a")
    fetcher.get_text("https://example.test/b")
    assert sleeps == [6.0, 1.0]


def test_fetcher_can_be_told_to_try_only_once():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503)

    with pytest.raises(SourceError, match="after 1 attempt"):
        make_fetcher(handler).get_text("https://example.test/data", attempts=1)
    assert len(calls) == 1
