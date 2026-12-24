import calendar
import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import feedparser
import requests

# (connect, read) seconds. feedparser.parse(url) has NO timeout, and one hung
# feed (McKinsey) killed every Friday run from 2026-11-20 to 2026-12-18.
# Always fetch with requests and hand feedparser the bytes.
FETCH_TIMEOUT = (10, 20)
HEADERS = {
    "User-Agent": "healthcare-ai-weekly/1.0 (+https://healthcareaibrief.com)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
}

# Google returns up to 100 hits per query, most relevant first. Cap them so
# the curator prompt stays a sane size.
MAX_PER_QUERY = 6
MAX_PER_SITE_SEARCH = 12

# A feed whose newest item is older than this has been abandoned.
STALE_AFTER_DAYS = 60

# Google answers bursts with errors, so limit parallel searches and retry.
SEARCH_SLOTS = threading.Semaphore(4)
SEARCH_RETRY_WAITS = (3, 8, 15)


def build_google_news_url(query, start=None, end=None):
    """Google News RSS search, optionally limited to a date window.

    after:/before: are whole days, so pad by a day each side; exact filtering
    happens in parse_feed_entry.
    """
    if start and end:
        after = (start - timedelta(days=1)).strftime("%Y-%m-%d")
        before = (end + timedelta(days=1)).strftime("%Y-%m-%d")
        query = f"{query} after:{after} before:{before}"
    return f"https://news.google.com/rss/search?q={quote(query)}&hl=en-US&gl=US&ceid=US:en"


def strip_html(text):
    return re.sub(r'<[^>]+>', '', text).strip()


def compute_window(max_age_days=7, end=None):
    end = end or datetime.now(timezone.utc)
    return end - timedelta(days=max_age_days), end


def _entry_datetime(entry):
    for field in ("published_parsed", "updated_parsed"):
        parsed = getattr(entry, field, None)
        if isinstance(parsed, tuple):  # struct_time is a tuple
            return datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
    # Fierce Healthcare: "Dec 23, 2026 11:57am", US Eastern, which feedparser
    # cannot read. A fixed UTC-5 is close enough for a weekly window.
    try:
        eastern = datetime.strptime(entry.get("published", ""), "%b %d, %Y %I:%M%p")
        return eastern.replace(tzinfo=timezone(timedelta(hours=-5)))
    except (TypeError, ValueError):
        return None


def parse_feed_entry(entry, source, keywords, max_age_days=7, end=None):
    """Return an article dict, or None if undated, out of window or off topic."""
    start, end = compute_window(max_age_days, end)
    published = _entry_datetime(entry)
    if published is None or not (start < published <= end):
        return None

    title = strip_html(entry.title) if hasattr(entry, "title") else ""
    link = entry.link if hasattr(entry, "link") else ""
    summary = strip_html(entry.get("summary", "")) if hasattr(entry, "get") else ""

    text = f"{title} {summary}".lower()
    matched = [kw for kw in keywords if re.search(r'\b' + re.escape(kw.lower()) + r'\b', text)]
    if not matched and not source.get("any_topic"):
        return None

    return {
        "id": str(uuid.uuid4()),
        "title": title,
        "source": source["name"],
        "source_tier": source["tier"],
        "url": link,
        "published_date": published.strftime("%Y-%m-%d"),
        "summary": summary[:500],
        "category": source["category"],
        "keywords_matched": matched,
    }


def _fetch(url):
    response = requests.get(url, headers=HEADERS, timeout=FETCH_TIMEOUT)
    response.raise_for_status()
    entries = feedparser.parse(response.content).entries
    if not entries:
        raise ValueError("no feed entries in response")
    dates = [d for d in map(_entry_datetime, entries) if d]
    if not dates:
        raise ValueError("no readable dates in feed")
    if datetime.now(timezone.utc) - max(dates) > timedelta(days=STALE_AFTER_DAYS):
        raise ValueError(f"feed is stale, newest item {max(dates):%Y-%m-%d}")
    return entries


def _parse_all(entries, source, keywords, max_age_days, end, limit=None):
    articles = []
    for entry in entries:
        article = parse_feed_entry(entry, source, keywords, max_age_days, end)
        if article:
            articles.append(article)
            if limit and len(articles) >= limit:
                break
    return articles


def _collect_source(source, keywords, max_age_days, end, backfill):
    """Collect one source. Returns (articles, warning or None).

    A source has a "url" (direct RSS), a "site" (Google News site search), or
    both. The site search stands in when RSS breaks, and for backfills, since
    RSS only holds recent items.
    """
    warning = None
    if source.get("url") and not backfill:
        try:
            return _parse_all(_fetch(source["url"]), source, keywords, max_age_days, end), None
        except Exception as e:
            warning = f"{source['name']}: RSS failed ({type(e).__name__}: {str(e)[:120]})"

    query = source.get("query") or source.get("site")
    if not query:
        return [], warning
    limit = MAX_PER_QUERY if source.get("query") else MAX_PER_SITE_SEARCH
    start, stop = compute_window(max_age_days, end)
    try:
        entries = feedparser.parse(_get_search(build_google_news_url(query, start, stop))).entries
    except Exception as e:
        failure = f"{source['name']}: search failed ({type(e).__name__}: {str(e)[:40]}) for {query}"
        return [], f"{warning}; {failure}" if warning else failure
    if warning:
        warning += ", used Google News search instead"
    return _parse_all(entries, source, keywords, max_age_days, end, limit), warning


def _get_search(url):
    # An empty result is normal for a quiet week, so only HTTP errors raise.
    for wait in (*SEARCH_RETRY_WAITS, None):
        try:
            with SEARCH_SLOTS:
                response = requests.get(url, headers=HEADERS, timeout=FETCH_TIMEOUT)
                response.raise_for_status()
                return response.content
        except requests.RequestException:
            if wait is None:
                raise
        time.sleep(wait)


def collect_rss(sources_path, max_age_days=7, end=None):
    """Collect articles for the window ending at `end` (default: now).

    Passing `end` means a backfill of a past issue.
    """
    with open(sources_path, encoding="utf-8") as f:
        config = json.load(f)

    backfill = end is not None
    _, end = compute_window(max_age_days, end)

    sources = list(config["feeds"])
    for query in config.get("google_news_queries", []):
        sources.append({"name": "Google News", "tier": "catch_all", "category": "core", "query": query})

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(
            lambda s: _collect_source(s, config["keywords"], max_age_days, end, backfill), sources))

    articles, seen_urls = [], set()
    for source, (found, warning) in zip(sources, results):
        if source["name"] != "Google News":
            print(f"  {source['name']}: {len(found)}")
        if warning:
            # "::warning::" surfaces on the GitHub Actions run page.
            print(f"::warning title=News source problem::{warning}")
        for article in found:
            if article["url"] not in seen_urls:
                seen_urls.add(article["url"])
                articles.append(article)
    return articles
