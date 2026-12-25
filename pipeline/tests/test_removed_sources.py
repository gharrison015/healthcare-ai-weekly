import importlib.util
import json
from pathlib import Path

from consulting_intelligence.promoter import promote_bulletins

REPO = Path(__file__).resolve().parents[2]
URL = "https://example.com/accenture"


def _site(tmp_path):
    bulletins = tmp_path / "bulletins"
    consulting = tmp_path / "consulting-intelligence"
    bulletins.mkdir()
    consulting.mkdir()
    (bulletins / "a.json").write_text(json.dumps({
        "headline": "Accenture launches a clinical AI unit",
        "body": "Accenture launched a unit.",
        "source_url": URL,
        "timestamp": "2026-12-20T10:00:00Z",
    }))
    return bulletins, consulting


def test_promoter_does_not_bring_back_a_removed_entry(tmp_path):
    bulletins, consulting = _site(tmp_path)
    assert len(promote_bulletins(str(bulletins), str(consulting))) == 1
    (tmp_path / "removed_sources.json").write_text(json.dumps({"source_urls": [URL]}))
    assert promote_bulletins(str(bulletins), str(consulting)) == []


def test_bulletin_writer_treats_removed_sources_as_already_used(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "write_bulletins", REPO / ".github" / "scripts" / "write_bulletins.py")
    wb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wb)
    removed = tmp_path / "removed_sources.json"
    removed.write_text(json.dumps({"source_urls": [URL]}))
    monkeypatch.setattr(wb, "REMOVED_PATH", removed)
    monkeypatch.setattr(wb, "BULLETINS_DIR", tmp_path / "none")
    assert wb.load_existing_source_urls() == {URL}
