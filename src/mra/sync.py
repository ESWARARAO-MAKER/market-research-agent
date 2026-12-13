"""Jobs that copy public data into the database.

Tools read announcements and prices from the database, not from the network, so
an answer never waits on NSE. These jobs are run on a schedule to keep it fresh.
"""

from __future__ import annotations

from datetime import date, timedelta

from mra.db.repo import Repo
from mra.sources import nse
from mra.sources.http import Fetcher, NotFound


def sync_companies(repo: Repo, fetcher: Fetcher) -> int:
    return repo.upsert_companies(nse.fetch_equity_list(fetcher))


def sync_announcements(repo: Repo, fetcher: Fetcher) -> tuple[int, int]:
    """Store the feed's current items. Returns (items in feed, items that were new)."""
    items = nse.fetch_announcements(fetcher, repo.all_companies())
    return len(items), repo.add_announcements(items)


def sync_prices(repo: Repo, fetcher: Fetcher, today: date, days: int) -> list[date]:
    """Load daily prices for the last `days` calendar days that are not stored yet.

    Weekends are skipped without a request. A missing file (holiday, or today's file
    not published yet) is skipped. Returns the days that were loaded.
    """
    stored = repo.price_days()
    loaded = []
    for offset in range(days):
        day = today - timedelta(days=offset)
        if day.weekday() >= 5 or day in stored:
            continue
        try:
            prices = nse.fetch_bhavcopy(fetcher, day)
        except NotFound:
            continue
        if prices:
            repo.upsert_prices(prices)
            loaded.append(day)
    return loaded
