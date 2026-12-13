"""News headlines from the GDELT DOC API, an open index of world news.

Only the headline, publisher, date and link are used. Article text is never fetched
or stored.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from mra.models import NewsItem
from mra.sources.http import Fetcher, SourceError

GDELT_HOST = "api.gdeltproject.org"
GDELT_URL = f"https://{GDELT_HOST}/api/v2/doc/doc"
# GDELT asks clients to send at most one request every 5 seconds.
GDELT_MIN_INTERVAL = 6.0
# A tool the model is waiting on must fail fast: one try, ten seconds.
GDELT_TIMEOUT = 10.0


def clean_title(title: str) -> str:
    """GDELT puts spaces around punctuation ('95 . 5 %'). Put the text back together."""
    text = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", title)
    text = re.sub(r"(\d)\s*,\s*(\d{3})\b", r"\1,\2", text)
    text = re.sub(r"\s+([,.;:%?!])", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def search_name(company_name: str) -> str:
    """The name as newspapers write it: without 'Limited' or 'Ltd'."""
    return re.sub(r"\s+(limited|ltd\.?)$", "", company_name.strip(), flags=re.IGNORECASE)


def parse_articles(json_text: str) -> list[NewsItem]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError as exc:
        # GDELT answers with a plain sentence when a query is rejected or rate limited.
        raise SourceError(f"GDELT did not return data: {json_text[:120].strip()}") from exc
    items = []
    seen_urls = set()
    for article in data.get("articles", []):
        url, title, domain = article.get("url"), article.get("title"), article.get("domain")
        try:
            published_at = datetime.strptime(article.get("seendate", ""), "%Y%m%dT%H%M%SZ")
        except ValueError:
            continue
        if not (url and title and domain) or url in seen_urls:
            continue
        seen_urls.add(url)
        items.append(
            NewsItem(
                title=clean_title(title),
                url=url,
                publisher=domain,
                published_at=published_at.replace(tzinfo=UTC),
            )
        )
    return items


def fetch_news(fetcher: Fetcher, company_name: str, days: int, limit: int = 10) -> list[NewsItem]:
    """Recent English-language headlines from Indian publishers that name the company."""
    params = {
        "query": f'"{search_name(company_name)}" sourcecountry:IN sourcelang:english',
        "mode": "artlist",
        "format": "json",
        "timespan": f"{days}d",
        "maxrecords": str(limit),
        "sort": "datedesc",
    }
    return parse_articles(
        fetcher.get_text(GDELT_URL, params=params, timeout=GDELT_TIMEOUT, attempts=1)
    )
