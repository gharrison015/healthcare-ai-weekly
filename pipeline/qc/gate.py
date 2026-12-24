"""Final gate: plain checks on the finished files, run right before the send.

Usage (from pipeline/): python -m qc.gate YYYY-MM-DD

No AI involved. Exits 1 if anything is wrong, which stops the send and
triggers the alert email.
"""

import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from qc.fact_check import text_fields

MIN_TOP_STORIES = 3
MIN_STORIES = 6
OWN_LINKS = ("https://healthcareaibrief.com", "https://www.healthcareaibrief.com",
             "https://www.linkedin.com/in/greg-harrison015/")


def words(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def check(date_str, curated, raw, qc_report, email_html, page_html):
    errors = []
    sections = curated.get("sections", {})
    stories = [s for items in sections.values() for s in items]
    if curated.get("issue_date") != date_str:
        errors.append(f"issue is dated {curated.get('issue_date')}, expected {date_str}")
    if not (qc_report or {}).get("passed"):
        errors.append("the fact check did not finish")
    elif qc_report.get("issue") != curated:
        errors.append("the issue changed after the fact check")
    if len(sections.get("top_stories", [])) < MIN_TOP_STORIES:
        errors.append(f"only {len(sections.get('top_stories', []))} top stories")
    if len(stories) < MIN_STORIES:
        errors.append(f"only {len(stories)} stories")
    if not (curated.get("editorial_summary") or "").strip():
        errors.append("no editorial summary")

    for name, container, key in text_fields(curated):
        if "\u2014" in container[key]:
            errors.append(f"em dash in {name}")

    known = {a["url"] for a in raw.get("articles", [])}
    headlines = [s.get("headline", "") for s in stories]
    for h in {h for h in headlines if headlines.count(h) > 1}:
        errors.append(f"headline used twice: {h}")
    for s in stories:
        if (s.get("source_article") or {}).get("url") not in known:
            errors.append(f"link is not from a collected article: {s.get('headline')}")
    for name, page in (("email", email_html), ("page", page_html)):
        text = words(page)
        for h in headlines:
            if words(h) not in text:
                errors.append(f"{name} is missing: {h}")
        if re.search(r"\{\{|\{%|\bundefined\b|>\s*None\s*<", page):
            errors.append(f"{name} has unfilled template text")
    for link in re.findall(r'href="(http[^"]+)"', email_html):
        link = html.unescape(link)
        if link not in known and not link.startswith(OWN_LINKS):
            errors.append(f"email has an unknown link: {link[:100]}")
    return errors


def main():
    date_str = sys.argv[1]
    datetime.strptime(date_str, "%Y-%m-%d")
    load = lambda p: json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).exists() else {}
    page = lambda p: Path(p).read_text(encoding="utf-8")
    errors = check(
        date_str,
        load(f"data/curated/{date_str}.json"),
        load(f"data/raw/{date_str}.json"),
        load(f"data/qc/{date_str}.json"),
        page(f"data/issues/{date_str}/email.html"),
        page(f"data/issues/{date_str}/index.html"),
    )
    for e in errors:
        print(f"::error title=Final gate::{e}")
    print("Final gate: " + (f"BLOCKED, {len(errors)} problem(s)" if errors else "passed"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
