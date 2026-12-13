"""NSE public files: the company list, the announcements feed and the daily price file.

Each `parse_*` function turns the raw text into typed records and has no network
access, so it can be tested against saved files. Each `fetch_*` function downloads
the text and calls the parser.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from defusedxml import ElementTree

from mra.models import Announcement, Company, DailyPrice
from mra.sources.http import Fetcher, SourceError

IST = ZoneInfo("Asia/Kolkata")

EQUITY_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
ANNOUNCEMENTS_URL = "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"
BHAVCOPY_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{day}.csv"

# Share series that represent ordinary equity trading. Others (bonds, rights, ...) are skipped.
EQUITY_SERIES = ("EQ", "BE", "BZ")


def _rows(csv_text: str) -> list[dict[str, str]]:
    """Read a CSV whose headers and values are padded with spaces."""
    reader = csv.reader(io.StringIO(csv_text))
    try:
        header = [h.strip() for h in next(reader)]
    except StopIteration:
        return []
    return [dict(zip(header, (v.strip() for v in row), strict=False)) for row in reader if row]


# --- company list -----------------------------------------------------------


def parse_equity_list(csv_text: str) -> list[Company]:
    companies = []
    for row in _rows(csv_text):
        symbol, name, isin = row.get("SYMBOL"), row.get("NAME OF COMPANY"), row.get("ISIN NUMBER")
        if symbol and name and isin:
            companies.append(Company(symbol=symbol, name=name, isin=isin))
    if not companies:
        raise SourceError("NSE company list had no usable rows; the file format may have changed")
    return companies


def fetch_equity_list(fetcher: Fetcher) -> list[Company]:
    return parse_equity_list(fetcher.get_text(EQUITY_LIST_URL))


# --- announcements ----------------------------------------------------------


def normalise_name(name: str) -> str:
    """Make company names comparable: lower case, no punctuation, 'ltd' as 'limited'."""
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", name.lower())
    words = ["limited" if w == "ltd" else w for w in cleaned.split()]
    return " ".join(words)


def parse_announcements(xml_text: str, companies: list[Company]) -> list[Announcement]:
    """Parse the feed and attach the NSE symbol by matching the company name."""
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as exc:
        raise SourceError(f"NSE announcements feed is not valid XML: {exc}") from exc

    symbol_by_name = {normalise_name(c.name): c.symbol for c in companies}
    items = []
    for node in root.iter("item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        description = (node.findtext("description") or "").strip()
        published = (node.findtext("pubDate") or "").strip()
        if not (title and link and published):
            continue
        try:
            published_at = datetime.strptime(published, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
        except ValueError:
            continue
        body, _, subject = description.partition("|SUBJECT:")
        items.append(
            Announcement(
                company_name=title,
                symbol=symbol_by_name.get(normalise_name(title)),
                subject=subject.strip() or "Announcement",
                description=body.strip(),
                url=link,
                published_at=published_at,
            )
        )
    return items


def fetch_announcements(fetcher: Fetcher, companies: list[Company]) -> list[Announcement]:
    return parse_announcements(fetcher.get_text(ANNOUNCEMENTS_URL), companies)


# --- daily prices -----------------------------------------------------------


def _number(value: str | None) -> float | None:
    if value is None or value in ("", "-"):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_bhavcopy(csv_text: str) -> list[DailyPrice]:
    """Parse one day's price file. Keeps one row per symbol, preferring the EQ series."""
    by_symbol: dict[str, tuple[int, DailyPrice]] = {}
    for row in _rows(csv_text):
        series = row.get("SERIES", "")
        if series not in EQUITY_SERIES:
            continue
        numbers = [
            _number(row.get(column))
            for column in ("PREV_CLOSE", "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE")
        ]
        volume = _number(row.get("TTL_TRD_QNTY"))
        try:
            day = datetime.strptime(row.get("DATE1", ""), "%d-%b-%Y").date()
        except ValueError:
            continue
        if None in numbers or volume is None or not row.get("SYMBOL"):
            continue
        prev_close, open_, high, low, close = (n for n in numbers if n is not None)
        price = DailyPrice(
            symbol=row["SYMBOL"],
            day=day,
            prev_close=prev_close,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=int(volume),
            delivery_pct=_number(row.get("DELIV_PER")),
        )
        rank = EQUITY_SERIES.index(series)
        current = by_symbol.get(price.symbol)
        if current is None or rank < current[0]:
            by_symbol[price.symbol] = (rank, price)
    return [price for _, price in by_symbol.values()]


def bhavcopy_url(day: date) -> str:
    return BHAVCOPY_URL.format(day=day.strftime("%d%m%Y"))


def fetch_bhavcopy(fetcher: Fetcher, day: date) -> list[DailyPrice]:
    """Prices for one day. Raises `NotFound` on weekends, holidays and unpublished days."""
    return parse_bhavcopy(fetcher.get_text(bhavcopy_url(day)))
