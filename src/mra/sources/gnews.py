"""News headlines from the GNews API (https://gnews.io).

Only the headline, publisher, date and link are used; article text is never stored.
The free plan allows 100 requests a day, so every call is counted (see the tool).
The API key is sent to GNews and nowhere else: it is not put in error messages or traces.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from mra.models import NewsItem
from mra.sources.http import Fetcher, SourceError
from mra.sources.news import clean_title, search_name

GNEWS_URL = "https://gnews.io/api/v4/search"
DAILY_LIMIT = 100  # the free plan
TIMEOUT = 10.0


def parse_articles(json_text: str) -> list[NewsItem]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise SourceError("GNews did not return data") from exc
    if "errors" in data:
        raise SourceError("GNews refused the request")
    items = []
    seen = set()  # URLs and headlines: syndicated stories repeat a title under another URL
    for article in data.get("articles", []):
        url, title = article.get("url"), article.get("title")
        publisher = (article.get("source") or {}).get("name")
        try:
            published_at = datetime.fromisoformat(
                article.get("publishedAt", "").replace("Z", "+00:00")
            )
        except ValueError:
            continue
        key = " ".join(title.lower().split())
        if not (url and title and publisher) or url in seen or key in seen:
            continue
        seen.update((url, key))
        items.append(
            NewsItem(
                title=clean_title(title),
                url=url,
                publisher=publisher,
                published_at=published_at.astimezone(UTC),
            )
        )
    return items


def fetch_news(
    fetcher: Fetcher,
    api_key: str,
    company_name: str,
    days: int,
    now: datetime,
    limit: int = 10,
) -> list[NewsItem]:
    """Recent English-language Indian headlines that name the company, newest first."""
    params = {
        "q": f'"{search_name(company_name)}"',
        "lang": "en",
        "country": "in",
        "max": str(limit),
        "sortby": "publishedAt",
        "from": (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "apikey": api_key,
    }
    return parse_articles(fetcher.get_text(GNEWS_URL, params=params, timeout=TIMEOUT, attempts=1))
