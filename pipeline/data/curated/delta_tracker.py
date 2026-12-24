import json
import os
import re

from bulletin.velocity_detector import KNOWN_ENTITIES

HISTORY_ISSUES = 8
SECTIONS = ["top_stories", "vbc_watch", "ma_partnerships", "consulting_intelligence"]

def names_in(text):
    """Company names in one piece of text: known ones, plus words with
    capitals inside them (BrandNewCo, OpenEvidence)."""
    found = {e for e in KNOWN_ENTITIES
             if re.search(rf"(?<![a-z0-9]){re.escape(e)}(?![a-z0-9])", text.lower())}
    for word in re.findall(r"\b[A-Z][a-z]+[A-Z][A-Za-z]+\b", text):
        found.add(word.lower())
    return found

def display_names(texts):
    """Map lowercase name -> the way it is written in the news."""
    shown = {}
    for text in texts:
        for name in names_in(text):
            match = re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text, re.I)
            if match:
                shown.setdefault(name, match.group(0))
    return shown

def issue_texts(curated):
    return [t for section in SECTIONS for story in curated.get("sections", {}).get(section, [])
            for t in (story.get("headline", ""), (story.get("source_article") or {}).get("title", ""))]

def compute_delta(history, raw_articles):
    """Compare this week's articles with past issues, oldest issue first."""
    delta = {"weeks_analyzed": len(history), "recurring_companies": [], "recurring_themes": [],
             "new_entrants": [], "dropped_threads": []}
    if not history:
        return delta

    issues = [(c.get("issue_date", ""), display_names(issue_texts(c))) for c in history]
    shown, seen = {}, {}
    for position, (_, names) in enumerate(issues):
        for name, written in names.items():
            shown.setdefault(name, written)
            seen.setdefault(name, []).append(position)

    repeated = sorted((n for n in seen if len(seen[n]) >= 2), key=lambda n: (-len(seen[n]), n))
    delta["recurring_companies"] = [{"name": shown[n], "weeks_appeared": len(seen[n])} for n in repeated[:10]]
    delta["dropped_threads"] = [
        {"story": shown[n], "last_seen": issues[seen[n][-1]][0], "weeks_silent": len(issues) - 1 - seen[n][-1]}
        for n in repeated if len(issues) - 1 - seen[n][-1] >= 2
    ][:5]
    current = display_names([a.get("title", "") for a in raw_articles])
    delta["new_entrants"] = sorted(current[n] for n in current if n not in seen)[:10]
    return delta

def load_history(issues_dir, before=None, limit=HISTORY_ISSUES):
    """Load the last published issues, oldest first, dated before `before`."""
    if not os.path.isdir(issues_dir):
        return []
    dates = sorted(d for d in os.listdir(issues_dir)
                   if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and (before is None or d < before)
                   and os.path.exists(os.path.join(issues_dir, d, "data.json")))
    history = []
    for d in dates[-limit:]:
        with open(os.path.join(issues_dir, d, "data.json"), encoding="utf-8") as f:
            history.append({**json.load(f), "issue_date": d})
    return history

def past_headlines(history):
    return [f"{c['issue_date']}: {story.get('headline', '')}"
            for c in history for section in c.get("sections", {}).values() for story in section]
