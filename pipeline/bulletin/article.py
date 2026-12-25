"""Read the article behind a bulletin, so the writer never works from a headline."""

import json
from datetime import date

import requests
import trafilatura

MIN_CHARS = 900      # shorter than this is a paywall stub, cookie wall or error page
MAX_CHARS = 30_000
MAX_BYTES = 5_000_000
MAX_AGE_DAYS = 30
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; HealthcareAIWeekly/1.0; +https://healthcareaibrief.com)"}


class Unreadable(Exception):
    """The article could not be opened or is not usable as a source."""


def extract(html, today=None):
    """Return {"title", "date", "text"} from a page, or raise Unreadable."""
    raw = trafilatura.extract(html, output_format="json", with_metadata=True, include_comments=False)
    page = json.loads(raw) if raw else {}
    text = (page.get("text") or "").strip()
    if len(text) < MIN_CHARS:
        raise Unreadable(f"only {len(text)} characters of article text")
    published = page.get("date") or ""
    try:
        age = ((today or date.today()) - date.fromisoformat(published)).days
    except ValueError:
        age = 0
    if age > MAX_AGE_DAYS:
        raise Unreadable(f"old story, published {published}")
    return {"title": page.get("title") or "", "date": published, "text": text[:MAX_CHARS]}


def fetch_article(url):
    if not url.startswith(("http://", "https://")):
        raise Unreadable("not a web address")
    try:
        with requests.get(url, headers=HEADERS, timeout=(10, 20), stream=True) as resp:
            if resp.status_code != 200:
                raise Unreadable(f"site answered {resp.status_code}")
            if "html" not in resp.headers.get("Content-Type", "").lower():
                raise Unreadable("not a web page")
            body = b""
            for chunk in resp.iter_content(65536):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise Unreadable("page too large")
    except requests.RequestException as e:
        raise Unreadable(type(e).__name__) from e
    return extract(body)
