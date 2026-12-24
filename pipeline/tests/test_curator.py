import json
from curator.curator_agent import build_curator_prompt, validate_curated_output

def test_build_curator_prompt_includes_all_parts():
    articles = [{"id": "1", "title": "Test", "source": "Test", "summary": "Test AI story"}]
    persona = "You are a healthcare AI consultant."
    guardrails = {"sections": {"top_stories": {"min_count": 3}}, "global_rules": ["rule1"]}
    feedback = "## 2026-04-04\n- More VBC depth"
    delta = None

    prompt = build_curator_prompt(articles, persona, guardrails, feedback, delta)
    assert "healthcare AI consultant" in prompt
    assert "Test AI story" in prompt
    assert "More VBC depth" in prompt
    assert "rule1" in prompt

def test_build_curator_prompt_includes_delta_when_present():
    articles = [{"id": "1", "title": "Test", "source": "Test", "summary": "Test"}]
    persona = "Persona"
    guardrails = {"sections": {}, "global_rules": []}
    feedback = ""
    delta = {"recurring_companies": [{"name": "Abridge", "weeks_appeared": 3}]}

    prompt = build_curator_prompt(articles, persona, guardrails, feedback, delta)
    assert "Abridge" in prompt
    assert "3" in prompt

def test_validate_curated_output_catches_missing_sections():
    guardrails = {
        "sections": {
            "top_stories": {"min_count": 3, "required_fields": ["headline"]},
            "vbc_watch": {"min_count": 1, "required_fields": ["headline"]},
            "ma_partnerships": {"min_count": 1, "required_fields": ["headline"]},
            "did_you_know": {"min_count": 2, "required_fields": ["headline"]}
        },
        "global_rules": []
    }
    output = {
        "sections": {
            "top_stories": [{"headline": "A"}, {"headline": "B"}, {"headline": "C"}],
            "vbc_watch": [],
            "ma_partnerships": [{"headline": "D"}],
            "did_you_know": [{"headline": "E"}, {"headline": "F"}]
        }
    }
    errors = validate_curated_output(output, guardrails)
    assert any("vbc_watch" in e for e in errors)

def test_validate_curated_output_passes_valid():
    guardrails = {
        "sections": {
            "top_stories": {"min_count": 1, "required_fields": ["headline"]},
        },
        "global_rules": []
    }
    output = {
        "sections": {
            "top_stories": [{"headline": "A"}],
        }
    }
    errors = validate_curated_output(output, guardrails)
    assert len(errors) == 0


def test_request_json_retries_truncated_reply():
    from unittest.mock import MagicMock
    from curator.curator_agent import request_json
    def reply(text):
        message = MagicMock()
        message.content = [MagicMock(text=text)]
        return message
    client = MagicMock()
    final = client.messages.stream.return_value.__enter__.return_value.get_final_message
    final.side_effect = [reply('{"a": "cut o'), reply('```json\n{"a": 1}\n```')]
    assert request_json(client, "p") == {"a": 1}


def test_links_come_from_the_collected_article():
    from curator.curator_agent import pin_source_links
    articles = [{"id": "a", "url": "https://news/x--RIGHT?oc=5"}]
    curated = {"sections": {"top_stories": [
        {"headline": "ok", "source_article": {"id": "a", "url": "https://news/x,WRONG"}},
        {"headline": "invented", "source_article": {"id": "zzz", "url": "https://nowhere"}},
    ]}}
    stories = pin_source_links(curated, articles)["sections"]["top_stories"]
    assert [s["source_article"]["url"] for s in stories] == ["https://news/x--RIGHT?oc=5"]
