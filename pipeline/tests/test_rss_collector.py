from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from collector import rss_collector
from collector.rss_collector import parse_feed_entry, build_google_news_url, collect_rss

END = datetime(2026, 4, 3, 12, tzinfo=timezone.utc)

def test_parse_feed_entry_extracts_fields():
    entry = MagicMock()
    entry.title = "Epic launches AI-powered clinical agent"
    entry.link = "https://example.com/article"
    entry.get.return_value = "Epic announced a new clinical AI agent today."
    entry.published_parsed = (2026, 4, 2, 10, 0, 0, 2, 92, 0)

    source = {"name": "Fierce Healthcare", "tier": "core", "category": "core"}
    keywords = ["AI", "clinical"]

    result = parse_feed_entry(entry, source, keywords, end=END)
    assert result is not None
    assert result["title"] == "Epic launches AI-powered clinical agent"
    assert result["source"] == "Fierce Healthcare"
    assert result["source_tier"] == "core"
    assert result["category"] == "core"
    assert result["url"] == "https://example.com/article"
    assert "AI" in result["keywords_matched"]
    assert "id" in result

def test_parse_feed_entry_returns_none_when_no_keyword_match():
    entry = MagicMock()
    entry.title = "Hospital cafeteria menu updated"
    entry.link = "https://example.com/food"
    entry.get.return_value = "New salad bar options available."
    entry.published_parsed = (2026, 4, 2, 10, 0, 0, 2, 92, 0)

    source = {"name": "Becker's", "tier": "core", "category": "core"}
    keywords = ["AI", "machine learning"]

    result = parse_feed_entry(entry, source, keywords, end=END)
    assert result is None

def test_parse_feed_entry_filters_old_articles():
    entry = MagicMock()
    entry.title = "AI in healthcare roundup"
    entry.link = "https://example.com/old"
    entry.get.return_value = "Old AI news."
    entry.published_parsed = (2026, 1, 1, 10, 0, 0, 2, 1, 0)

    source = {"name": "STAT News", "tier": "core", "category": "core"}
    keywords = ["AI"]

    result = parse_feed_entry(entry, source, keywords, max_age_days=7, end=END)
    assert result is None

def test_build_google_news_url():
    query = '"artificial intelligence" AND "healthcare"'
    url = build_google_news_url(query)
    assert "news.google.com/rss/search" in url
    assert "healthcare" in url


def _rss(*items):
    body = "".join(f"<item><title>{t}</title><link>{l}</link>{d}</item>" for t, l, d in items)
    return f"<rss version='2.0'><channel><title>x</title>{body}</channel></rss>".encode()

APRIL_2 = "<pubDate>Thu, 02 Apr 2026 10:00:00 GMT</pubDate>"
APRIL_8 = "<pubDate>Wed, 08 Apr 2026 10:00:00 GMT</pubDate>"

class FakeResponse:
    def __init__(self, content):
        self.content = content
    def raise_for_status(self):
        pass

@pytest.fixture
def sources(tmp_path):
    path = tmp_path / "sources.json"
    path.write_text("""{"feeds": [{"name": "Dead", "url": "https://dead.example/rss", "site": "site:dead.example",
        "tier": "core", "category": "core"}], "google_news_queries": [], "keywords": ["AI"]}""")
    return str(path)

def test_every_request_has_a_timeout_and_dead_rss_falls_back_to_search(monkeypatch, capsys, sources):
    now = datetime.now(timezone.utc).strftime("<pubDate>%a, %d %b %Y %H:%M:%S GMT</pubDate>")
    urls = []
    def get(url, headers=None, timeout=None):
        assert timeout
        urls.append(url)
        if "dead.example/rss" in url:
            raise rss_collector.requests.ReadTimeout("hung")
        return FakeResponse(_rss(("AI news", "https://a", now)))
    monkeypatch.setattr(rss_collector.requests, "get", get)
    articles = collect_rss(sources)
    assert [a["source"] for a in articles] == ["Dead"]
    assert len(urls) == 2
    assert "::warning" in capsys.readouterr().out

def test_backfill_uses_dated_search_and_keeps_only_that_week(monkeypatch, sources):
    urls = []
    def get(url, headers=None, timeout=None):
        urls.append(url)
        return FakeResponse(_rss(("AI in week", "https://a", APRIL_2), ("AI later", "https://b", APRIL_8),
                                 ("AI undated", "https://c", "")))
    monkeypatch.setattr(rss_collector.requests, "get", get)
    assert [a["url"] for a in collect_rss(sources, end=END)] == ["https://a"]
    assert len(urls) == 1 and "after%3A2026-03-26%20before%3A2026-04-04" in urls[0]

def test_fierce_healthcare_date_format_is_read():
    entry = rss_collector.feedparser.parse(
        _rss(("AI news", "https://a", "<pubDate>Apr 02, 2026 11:57am</pubDate>"))).entries[0]
    assert rss_collector._entry_datetime(entry) == datetime(2026, 4, 2, 16, 57, tzinfo=timezone.utc)

def test_stale_feed_is_reported(monkeypatch):
    old = _rss(("AI news", "https://a", "<pubDate>Thu, 26 Aug 2021 10:00:00 GMT</pubDate>"))
    monkeypatch.setattr(rss_collector.requests, "get", lambda *a, **k: FakeResponse(old))
    with pytest.raises(ValueError, match="stale"):
        rss_collector._fetch("https://x")
