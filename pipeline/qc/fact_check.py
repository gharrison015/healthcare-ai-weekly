"""Fact-check loop: check every claim against the sources, correct, check again.

Runs between the curator and the generator. A second, stronger model reads the
whole issue beside the collected articles and returns the exact words that the
sources do not support, with corrected wording. Corrections are applied and the
issue is checked again until it comes back clean. Anything still flagged on the
last round is replaced with the checker's own wording, or cut if it has none,
so the flagged words are never sent.
"""

import copy
import json
import re

from curator.curator_agent import strip_em_dashes

MODEL = "claude-opus-5-6"
EFFORT = "medium"
MAX_TOKENS = 64000
MAX_ROUNDS = 4  # headlines still wrong on the last round fall back to the source title

STORY_FIELDS = ["headline", "email_summary", "one_liner", "so_what", "risk_angle",
                "consulting_signal", "deep_dive_notes", "explainer"]

SCHEMA = {
    "type": "object",
    "properties": {
        "problems": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "quote": {"type": "string"},
                    "why": {"type": "string"},
                    "replacement": {"type": "string"},
                },
                "required": ["field", "quote", "why", "replacement"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["problems"],
    "additionalProperties": False,
}

RULES = """You are the fact checker for a weekly healthcare AI newsletter read by health system executives and consultants. The writer saw only the articles below, and most of them are just a headline. The writer tends to overstate those headlines and to fill gaps with invented detail. Nobody reviews the issue after you, so find every claim that a reader who opened the source could call wrong or made up.

Report a problem when the text:
- claims more than the source: "could" turned into "did", a plan into a done deal, an investigation or allegation into guilt, one study into proof, one organization into "every" or "most";
- states a specific fact that no article supports: a number, date, amount, name, quote, motive, cause, product feature, contract term, study finding, or what an unread article says or shows;
- credits a claim to the wrong organization or publication, or joins two articles into a link that neither one reports;
- says something negative about a named company or person beyond what the source reports;
- has a headline that its own cited source does not support, even if another article does, since readers click through to that source;
- talks about how the newsletter is made or how little the writer saw ("the headline does not say", "the summary does not explain", "not tracked in prior issues"). Cut it, or turn it into a question worth asking;
- makes a claim about earlier weeks that the list of past headlines does not support.

Do NOT report:
- opinion, prediction, advice, analogy or rhetorical questions that a reader will plainly take as the writer's view, however blunt;
- well-known background that does not depend on this week's news (for example, that Epic is a major EHR vendor);
- tone, style, grammar, repetition, or emphasis you would merely word differently.

For each problem give:
- field: the field name exactly as shown in square brackets, without the brackets;
- quote: the shortest run of words that has to change, copied character for character from that field. For a headline, quote the whole headline;
- why: one short sentence;
- replacement: text that drops into the same place, supported by the sources, reads naturally with the words around it, and keeps the direct voice. Plain sentences, no em dashes. Headlines stay under 12 words. Never mention headlines, summaries, sources you could not read, or this fact check. Use an empty string to delete the quote.

If everything holds up, return an empty list. That is the right answer for a clean issue."""


def text_fields(curated):
    """Yield (name, container, key) for every piece of published text."""
    if isinstance(curated.get("editorial_summary"), str):
        yield "editorial_summary", curated, "editorial_summary"
    for section, stories in curated.get("sections", {}).items():
        for i, story in enumerate(stories):
            for key in STORY_FIELDS:
                if isinstance(story.get(key), str) and story[key].strip():
                    yield f"{section}.{i}.{key}", story, key
    for block, keys in (("trend_watch", ["emerging_signal"]), ("linkedin_seed", ["top_story", "hook", "angle"])):
        for key in keys:
            if isinstance((curated.get(block) or {}).get(key), str):
                yield f"{block}.{key}", curated[block], key


def format_articles(articles):
    lines = []
    for a in articles:
        summary = re.sub(r"\s+", " ", a.get("summary") or "").replace("&nbsp;", " ").strip()
        line = f"- {a['id']} | {a.get('source', '')} | {a.get('published_date', '')} | {a.get('title', '')}"
        # Google News items repeat the title as the summary.
        if summary and not summary.startswith(a.get("title", "")[:40]):
            line += f" | {summary}"
        lines.append(line)
    return "\n".join(lines)


def format_issue(curated):
    cited = {}
    for section, stories in curated.get("sections", {}).items():
        for i, story in enumerate(stories):
            source = story.get("source_article") or {}
            cited[f"{section}.{i}"] = f"{source.get('id')} | {source.get('source')} | {source.get('title')}"
    lines, seen = [], set()
    for name, container, key in text_fields(curated):
        story = name.rsplit(".", 1)[0]
        if story in cited and story not in seen:
            seen.add(story)
            lines.append(f"\n## {story}\nCited source: {cited[story]}")
        lines.append(f"[{name}] {container[key]}")
    return "\n".join(lines)


def find_problems(client, curated, articles, past_headlines, attempts=3):
    system = [
        {"type": "text", "text": RULES},
        {"type": "text",
         "text": f"# THIS WEEK'S ARTICLES (id | publication | date | title | summary)\n\n{format_articles(articles)}"
                 f"\n\n# HEADLINES FROM PAST ISSUES\n\n" + ("\n".join(past_headlines) or "none"),
         "cache_control": {"type": "ephemeral"}},
    ]
    for attempt in range(1, attempts + 1):
        with client.messages.stream(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=system,
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": f"# ISSUE TO CHECK\n{format_issue(curated)}"}],
        ) as stream:
            response = stream.get_final_message()
        print(f"Fact checker: {response.usage.output_tokens} tokens, stop_reason={response.stop_reason}")
        if response.stop_reason == "end_turn":
            text = next(b.text for b in reversed(response.content) if b.type == "text")
            return json.loads(text)["problems"]
        print(f"::warning title=Fact check::attempt {attempt} gave no usable answer ({response.stop_reason})")
    raise RuntimeError("fact checker gave no usable answer, issue not verified")


def cut_sentences(text, quote):
    """Remove every sentence that overlaps the quote."""
    start = text.find(quote)
    if start < 0:
        return text
    end = start + len(quote)
    kept, pos = [], 0
    for sentence in re.split(r"(?<=[.!?])(\s+)", text):
        if pos >= end or pos + len(sentence) <= start:
            kept.append(sentence)
        pos += len(sentence)
    return re.sub(r"\s{2,}", " ", "".join(kept)).strip()


def apply_problems(curated, problems, cut=False):
    """Apply corrections in place. Returns the problems that could not be placed."""
    fields = {name: (container, key) for name, container, key in text_fields(curated)}
    unplaced = []
    for p in problems:
        container, key = fields.get(p["field"].strip("[]"), (None, None))
        if container is None or not p["quote"] or p["quote"] not in (container[key] or ""):
            unplaced.append(p)
            continue
        # Cutting a whole sentence strands the ones after it ("That is a smart
        # bet."), so even on the last round the checker's wording is preferred.
        if not cut or (key != "headline" and p["quote"] not in p["replacement"]):
            new = container[key].replace(p["quote"], p["replacement"], 1)
            container[key] = strip_em_dashes(re.sub(r" {2,}", " ", new)).strip()
        elif key == "headline":
            source = container["source_article"]
            container[key] = strip_em_dashes(source["title"].removesuffix(f" - {source.get('source')}"))
        else:
            container[key] = cut_sentences(container[key], p["quote"])
    return unplaced


def drop_empty_stories(curated):
    """Drop stories that lost their headline or email text to corrections."""
    for section, stories in curated.get("sections", {}).items():
        body = "one_liner" if section == "did_you_know" else "email_summary"
        kept = [s for s in stories if (s.get("headline") or "").strip() and (s.get(body) or "").strip()]
        for s in stories:
            if s not in kept:
                print(f"::warning title=Fact check::dropped story with nothing left to say: {s.get('headline')}")
        curated["sections"][section] = kept


def check_issue(client, curated, articles, past_headlines=(), max_rounds=MAX_ROUNDS):
    """Check and correct until clean. Returns (corrected issue, report)."""
    curated = copy.deepcopy(curated)
    rounds = []
    for number in range(1, max_rounds + 1):
        problems = find_problems(client, curated, articles, list(past_headlines))
        last = number == max_rounds
        unplaced = apply_problems(curated, problems, cut=last)
        rounds.append({"round": number, "action": "final" if last else "reworded",
                       "problems": problems, "unplaced": len(unplaced)})
        print(f"Fact check round {number}: {len(problems)} problem(s)")
        for p in problems:
            print(f"  [{p['field']}] {p['quote'][:120]!r}: {p['why']}")
        if not problems:
            break
        if last and unplaced:
            raise RuntimeError(f"{len(unplaced)} unsupported claim(s) could not be removed")
        drop_empty_stories(curated)
    return curated, {"passed": True, "clean_on_last_check": not rounds[-1]["problems"], "rounds": rounds}
