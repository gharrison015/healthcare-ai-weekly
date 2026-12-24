import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from bulletin.velocity_detector import extract_entities
from pipeline import backfill_end

ROOT = Path(__file__).resolve().parents[2]

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".github" / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def test_company_names_match_whole_words_only():
    assert extract_entities("They say they train on metadata") == set()
    assert extract_entities("EY and ChatGPT") == {"ey", "gpt"}
    publish = load("publish_issue")
    assert publish.detect_firm({"headline": "They surveyed hospitals"}) is None
    assert publish.detect_firm({"headline": "EY buys a startup"}) == "EY"
    assert publish.detect_firm({"headline": "PwC signs AWS deal", "so_what": "Deloitte should worry"}) == "PwC"
    assert publish.detect_firm({"headline": "FTI hires AI lead", "so_what": "Deloitte should worry"}) is None

def test_manifest_stays_newest_first_after_backfill(tmp_path):
    path = tmp_path / "issues.json"
    path.write_text(json.dumps([{"date": "2026-12-25"}, {"date": "2026-11-13"}]))
    load("publish_issue").upsert_manifest(path, {"date": "2026-11-20"})
    assert [e["date"] for e in json.loads(path.read_text())] == ["2026-12-25", "2026-11-20", "2026-11-13"]

def test_unreachable_subscriber_database_is_an_error(monkeypatch):
    send = load("send_newsletter")
    def down(*a, **k):
        raise TimeoutError("down")
    monkeypatch.setattr(send.urllib.request, "urlopen", down)
    monkeypatch.setattr(send.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError):
        send.fetch_subscribers("https://db.example", "key")

def test_backfill_only_applies_to_past_dates():
    now = datetime(2026, 12, 25, 14, tzinfo=timezone.utc)
    assert backfill_end("2026-12-25", now) is None
    assert backfill_end("2026-12-18", now) == datetime(2026, 12, 18, 12, tzinfo=timezone.utc)

def test_backfill_workflow_cannot_email():
    text = (ROOT / ".github/workflows/backfill-issue.yml").read_text(encoding="utf-8")
    for forbidden in ("secrets.RESEND", "secrets.SUPABASE", "send_newsletter", "resend_issue"):
        assert forbidden not in text

def test_rehearsal_cannot_reach_subscribers():
    text = (ROOT / ".github/workflows/newsletter-rehearsal.yml").read_text(encoding="utf-8")
    for forbidden in ("secrets.SUPABASE", "send_newsletter", "resend_issue", "contents: write"):
        assert forbidden not in text

def test_nothing_is_sent_before_the_checks():
    text = (ROOT / ".github/workflows/weekly-newsletter.yml").read_text(encoding="utf-8")
    assert text.index("--stage qc") < text.index("qc.gate") < text.index("send_newsletter.py")
