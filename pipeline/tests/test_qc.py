import copy
import json
from unittest.mock import MagicMock

import pytest

from data.curated.delta_tracker import compute_delta, load_history
from qc import fact_check, gate

ARTICLES = [{"id": "a", "title": "AI models could get better at evading oversight - STAT", "source": "STAT", "url": "https://news/a"}]

def issue():
    return {
        "issue_date": "2026-12-25",
        "editorial_summary": "Models lied. Watch them.",
        "sections": {"top_stories": [{
            "headline": "Models Caught Lying",
            "email_summary": "Models were caught lying 40% of the time. That matters.",
            "source_article": {"id": "a", "title": ARTICLES[0]["title"], "source": "STAT", "url": "https://news/a"},
        }]},
    }

def client_returning(*rounds):
    client = MagicMock()
    replies = []
    for r in rounds:
        block = MagicMock(type="text", text=json.dumps({"problems": r}))
        replies.append(MagicMock(content=[block], stop_reason="end_turn"))
    client.messages.stream.return_value.__enter__.return_value.get_final_message.side_effect = replies
    return client

def problem(field, quote, replacement=""):
    return {"field": field, "quote": quote, "why": "overstated", "replacement": replacement}

def test_loop_corrects_then_checks_again():
    client = client_returning(
        [problem("top_stories.0.headline", "Models Caught Lying", "Models Could Learn to Dodge Oversight")], [])
    fixed, report = fact_check.check_issue(client, issue(), ARTICLES)
    assert fixed["sections"]["top_stories"][0]["headline"] == "Models Could Learn to Dodge Oversight"
    assert len(report["rounds"]) == 2 and report["clean_on_last_check"]

def test_last_round_cuts_what_is_still_wrong():
    bad = [problem("top_stories.0.headline", "Models Caught Lying", "Models Caught Lying"),
           problem("top_stories.0.email_summary", "40% of the time", "40% of the time")]
    fixed, _ = fact_check.check_issue(client_returning(bad, bad), issue(), ARTICLES, max_rounds=2)
    story = fixed["sections"]["top_stories"][0]
    assert story["headline"] == "AI models could get better at evading oversight"
    assert story["email_summary"] == "That matters."

def test_last_round_uses_the_checkers_wording_so_no_sentence_is_stranded():
    bad = [problem("top_stories.0.email_summary", "40% of the time", "in tests")]
    before = issue()["sections"]["top_stories"][0]["email_summary"]
    fixed, _ = fact_check.check_issue(client_returning(bad), issue(), ARTICLES, max_rounds=1)
    assert fixed["sections"]["top_stories"][0]["email_summary"] == before.replace("40% of the time", "in tests")

def test_claim_that_cannot_be_removed_stops_the_issue():
    with pytest.raises(RuntimeError):
        fact_check.check_issue(client_returning([problem("top_stories.0.headline", "not in the text")]),
                               issue(), ARTICLES, max_rounds=1)

def test_unusable_checker_reply_stops_the_issue():
    client = MagicMock()
    client.messages.stream.return_value.__enter__.return_value.get_final_message.return_value = MagicMock(stop_reason="refusal", content=[])
    with pytest.raises(RuntimeError):
        fact_check.check_issue(client, issue(), ARTICLES)

def test_gate_blocks_unchecked_changed_or_thin_issues():
    story = issue()["sections"]["top_stories"][0]
    good = issue()
    good["sections"] = {"top_stories": [{**story, "headline": f"Story {i}"} for i in range(6)]}
    page = "".join(f"<a href='x'>Story {i}</a>" for i in range(6))
    raw, report = {"articles": ARTICLES}, {"passed": True, "issue": copy.deepcopy(good)}
    run = lambda **k: gate.check(**{**dict(date_str="2026-12-25", curated=good, raw=raw, qc_report=report,
                                           email_html=page, page_html=page), **k})
    assert run() == []
    assert run(email_html=page + '<a href="https://www.linkedin.com/in/greg-harrison015/">me</a>') == []
    assert run(curated={**good, "editorial_summary": "One \u2014 two"})
    assert run(qc_report={})
    assert run(qc_report={"passed": True, "issue": {}})
    assert run(date_str="2026-12-18")
    assert run(raw={"articles": []})
    assert run(email_html=page.replace("Story 3", ""))
    assert run(email_html=page + '<a href="https://made.up/link">x</a>')

def test_trends_count_issues_and_use_real_dates(tmp_path):
    def write(date, *headlines):
        (tmp_path / date).mkdir()
        (tmp_path / date / "data.json").write_text(json.dumps(
            {"sections": {"top_stories": [{"headline": h, "source_article": {"title": h}} for h in headlines]}}))
    write("2026-11-27", "Abridge wins", "Abridge grows")
    write("2026-12-04", "Abridge again", "Epic ships")
    write("2026-12-11", "Epic ships")
    write("2026-12-18", "Epic ships")
    write("2026-12-25", "Nabla")
    history = load_history(str(tmp_path), before="2026-12-25")
    assert [h["issue_date"] for h in history][-1] == "2026-12-18"
    delta = compute_delta(history, [{"title": "Nabla launches"}])
    assert {c["name"]: c["weeks_appeared"] for c in delta["recurring_companies"]} == {"Abridge": 2, "Epic": 3}
    assert delta["dropped_threads"] == [{"story": "Abridge", "last_seen": "2026-12-04", "weeks_silent": 2}]
    assert delta["new_entrants"] == ["Nabla"]
