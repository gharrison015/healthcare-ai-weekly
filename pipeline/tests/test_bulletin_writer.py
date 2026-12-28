import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

from bulletin import verify
from bulletin.article import Unreadable, extract

REPO = Path(__file__).resolve().parents[2]
ARTICLE = {"title": "T", "date": "2026-12-24", "text": "Acme opened a program."}
DRAFT = {"headline": "Acme shuts down its program for clinics",
         "body": "Acme shut down a program for clinics this week. Health systems should ask what replaces it next year."}


def page(paragraphs, published="2026-12-24"):
    body = "".join(f"<p>Paragraph {i}. Acme opened a new clinical program for hospitals and described how it works.</p>"
                   for i in range(paragraphs))
    return (f'<html><head><title>Acme</title><meta property="article:published_time" content="{published}T10:00:00Z">'
            f"</head><body><article><h1>Acme</h1>{body}</article></body></html>")


def problem(quote, replacement, field="body"):
    return {"field": field, "quote": quote, "why": "wrong", "replacement": replacement}


def checker(monkeypatch, *rounds):
    rounds = iter(rounds)
    monkeypatch.setattr(verify, "find_problems", lambda *a: next(rounds))


def test_reads_a_real_article_and_refuses_stubs_and_old_stories():
    today = date(2026, 12, 25)
    assert "Paragraph 3" in extract(page(20), today)["text"]
    with pytest.raises(Unreadable):
        extract(page(2), today)
    with pytest.raises(Unreadable):
        extract(page(20, "2023-01-05"), today)


def test_corrected_bulletin_needs_a_clean_check(monkeypatch):
    checker(monkeypatch, [problem("shut down", "opened")], [])
    assert verify.check_bulletin(None, DRAFT, ARTICLE)["body"].startswith("Acme opened a program")


def test_bulletin_never_clean_is_not_published(monkeypatch):
    checker(monkeypatch, [problem("Acme", "Acme")], [problem("Acme", "Acme")], [problem("Acme", "Acme")])
    assert verify.check_bulletin(None, DRAFT, ARTICLE) is None


def test_correction_that_cannot_be_placed_is_not_published(monkeypatch):
    checker(monkeypatch, [problem("words that are not there", "x")])
    assert verify.check_bulletin(None, DRAFT, ARTICLE) is None


def test_story_that_does_not_belong_is_not_published(monkeypatch):
    checker(monkeypatch, [{"field": "topic", "quote": "", "why": "one person's posts", "replacement": ""}])
    assert verify.check_bulletin(None, DRAFT, ARTICLE) is None


@pytest.fixture
def wb(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("write_bulletins", REPO / ".github/scripts/write_bulletins.py")
    wb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wb)
    out = tmp_path / "bulletins"
    out.mkdir()
    for name, path in {"BULLETINS_DIR": out, "ARCHIVE_DIR": out / "archive", "REJECTED_PATH": out / "_rejected.json",
                       "REMOVED_PATH": tmp_path / "removed.json", "MANIFEST_PATH": tmp_path / "m" / "bulletins.json",
                       "CANDIDATES_PATH": tmp_path / "c.json"}.items():
        monkeypatch.setattr(wb, name, path)
    items = [{"title": "Thread", "url": "https://news.ycombinator.com/item?id=1"},
             {"title": "Blocked", "url": "https://netflix.com/blocked"},
             {"title": "Good", "url": "https://example.com/good"}]
    (tmp_path / "c.json").write_text(json.dumps([{"topic_key": "acme", "representative_items": items}]))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

    def fetch(url):
        if "blocked" in url:
            raise Unreadable("site answered 403")
        return ARTICLE
    monkeypatch.setattr(wb, "fetch_article", fetch)
    monkeypatch.setattr(wb, "draft_bulletin", lambda *a: dict(DRAFT))
    return wb


def published(wb):
    return [p.name for p in wb.BULLETINS_DIR.glob("*.json") if not p.name.startswith("_")]


def test_skips_unreadable_and_publishes_the_checked_version(wb, monkeypatch):
    monkeypatch.setattr(wb, "check_bulletin", lambda c, d, a: {**d, "headline": "Acme opens a program"})
    assert wb.main() == 0
    assert published(wb) == ["acme-good.json"]
    assert json.loads(wb.MANIFEST_PATH.read_text())["bulletins"][0]["headline"] == "Acme opens a program"


def test_failed_check_is_not_published_and_not_retried(wb, monkeypatch):
    calls = []
    monkeypatch.setattr(wb, "check_bulletin", lambda *a: calls.append(1))
    wb.main()
    wb.main()
    assert published(wb) == []
    assert len(calls) == 1


def test_run_goes_red_when_every_claude_call_fails(wb, monkeypatch):
    def broken(*a):
        raise RuntimeError("credit balance is too low")
    monkeypatch.setattr(wb, "check_bulletin", broken)
    assert wb.main() == 1
    assert published(wb) == []
    assert json.loads(wb.REJECTED_PATH.read_text()) == {}


def test_writer_is_told_which_stories_were_already_turned_down(wb, monkeypatch):
    items = [{"title": t, "url": f"https://example.com/{t}"} for t in ("First", "Second")]
    wb.CANDIDATES_PATH.write_text(json.dumps([{"topic_key": "acme", "representative_items": items}]))
    told = []
    monkeypatch.setattr(wb, "draft_bulletin", lambda c, a, u, turned_down: told.append(list(turned_down)))
    wb.main()
    assert told == [[], ["First"]]
