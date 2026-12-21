"""Research and scriptwriting with Claude."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from .config import MODEL, channel
from .models import Research, Script

M = TypeVar("M", bound=BaseModel)

# Server-side fallback: if a request is declined by a safety classifier
# (rare for history, but possible on wars/atrocities), the API retries on a
# fallback model inside the same call. Remove these two lines to opt out.
BETAS = ["server-side-fallback-2026-07-01"]
FALLBACKS = "default"

_client: anthropic.Anthropic | None = None


def llm_available() -> bool:
    """True when Claude API credentials are configured. HCM_LLM=off forces the free path."""
    if os.getenv("HCM_LLM", "").lower() == "off":
        return False
    if any(os.getenv(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")):
        return True
    return (Path.home() / ".config" / "anthropic").exists()  # `ant auth login` profile


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()  # picks up `ant auth login` or ANTHROPIC_API_KEY
    return _client


def _check(resp) -> None:
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined this request: {resp.stop_details}")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("Response hit max_tokens; raise the limit or shorten the request.")


def structured(prompt: str, schema: type[M], system: str, effort: str = "high") -> M:
    """One call that returns a validated Pydantic object."""
    # Streamed so long scripts never hit the SDK's 10-minute non-streaming limit.
    with client().beta.messages.stream(
        model=MODEL,
        max_tokens=64000,
        system=system,
        thinking={"type": "adaptive"},
        output_config={"effort": effort},
        betas=BETAS,
        fallbacks=FALLBACKS,
        messages=[{"role": "user", "content": prompt}],
        output_format=schema,
    ) as stream:
        resp = stream.get_final_message()
    _check(resp)
    return resp.parsed_output


RESEARCH_SYSTEM = """You are a meticulous history researcher for a documentary YouTube channel.
Use web search to gather facts from reliable sources: academic and museum sites, encyclopedias
(Britannica, Wikipedia as a starting point only), primary-source archives, reputable books and journals.
Prefer sources that cite evidence. Note where historians disagree. Never invent quotes, dates or numbers."""


def research_request(topic: str) -> str:
    return (
        f"Research this topic for a 10-minute narrative documentary: {topic}\n\n"
        "Write thorough notes: background, a dated timeline, key people, causes, the turning point, "
        "consequences, lesser-known details that make good storytelling, disputed points, and a "
        "numbered source list with URLs. Tag every fact with its source number."
    )


def research_notes(topic: str) -> str:
    """Free-form research with the web search tool. Returns notes with URLs."""
    messages: list[dict] = [{"role": "user", "content": research_request(topic)}]
    tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": 12}]
    for _ in range(6):  # continue while the server pauses a long tool turn
        with client().beta.messages.stream(
            model=MODEL, max_tokens=64000, system=RESEARCH_SYSTEM,
            thinking={"type": "adaptive"}, output_config={"effort": "high"},
            betas=BETAS, fallbacks=FALLBACKS, tools=tools, messages=messages,
        ) as stream:
            resp = stream.get_final_message()
        if resp.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": resp.content})
            continue
        _check(resp)
        return "\n".join(b.text for b in resp.content if b.type == "text")
    raise RuntimeError("Research did not finish after several continuations.")


def research(topic: str) -> Research:
    notes = research_notes(topic)
    return structured(
        f"Topic: {topic}\n\nResearch notes:\n{notes}\n\n"
        "Convert these notes into the structured research record. Keep only facts the notes support; "
        "give each source a short id like s1, s2 and reference those ids from facts.",
        Research,
        system=RESEARCH_SYSTEM,
        effort="medium",
    )


SCRIPT_SYSTEM = """You write narration for an original history explainer channel.
Delivery style: a brisk, conversational explainer. One confident narrator talking straight to the viewer,
quick and clear, with dry humour where it fits naturally, never padded. Momentum matters more than drama.
Every video must feel authored, not templated: choose a structure that fits THIS story
(in medias res, mystery, countdown, two perspectives, object-led, etc.) and vary openings.
Write for the ear, as a skilled human narrator would speak it:
- Mix short and longer sentences; use contractions (it's, didn't) and the occasional question to the viewer.
- Spell out years and numbers the way they are said ("fourteen fifty-three", "about a hundred and eighty").
- No abbreviations, symbols, brackets, URLs or lists in narration; expand names on first use.
- Use commas and full stops to set the pace; put the key word at the end of the sentence.
- Concrete images, one idea per scene.
- Scenes are picture cuts inside one continuous narration, not separate paragraphs: let a thought carry
  across a cut ("...and that's when it went wrong." / "Because the walls..."), and avoid ending every
  scene on a big dramatic line.
- No filler: no "in this video", "let's dive in", "stay tuned", no recapping what was just said.
Only state facts present in the research; flag disputed points as disputed. No fabricated quotes."""


def write_script(research: Research) -> Script:
    return structured(script_prompt(research), Script, system=SCRIPT_SYSTEM, effort="high")


def script_prompt(research: Research) -> str:
    ch = channel()
    lf, reels = ch["long_form"], ch["reels"]
    words = lf["target_minutes"] * lf["words_per_minute"]
    prompt = f"""Channel style bible:
{json.dumps(ch, indent=2)}

Research (JSON):
{research.model_dump_json(indent=2)}

Write the script.
- Long form: about {words} words of narration across 25-45 scenes of 1-3 sentences each.
- Open with a hook in the first 10 seconds; give the story an arc with a turning point and a payoff.
- Each scene: narration, a visual brief, 2-4 image search queries that would find REAL historical
  images on Wikimedia Commons (paintings, maps, engravings, photographs, artifacts; include names, places,
  years), optional short on-screen text (a date, a place), and the source ids backing it.
- Chapters: 4-8, pointing at scene indexes; the first starts at scene 0.
- Description: 2 short paragraphs, then a 'Sources' list with URLs. Image credits are added later.
- {reels['count']} reels of about {reels['target_seconds']} seconds each. Each reel must stand alone, open
  on a surprising fact or question within 2 seconds, and use its own scenes (index from 0).
- 3 title options under 70 characters, curiosity-driven but accurate, no clickbait lies.
"""
    return prompt


def manual_prompt(stage: str, topic: str, research: Research | None = None) -> str:
    """A self-contained prompt to paste into ChatGPT (free), Gemini, claude.ai or any chatbot.

    The reply must be JSON matching the schema; save it and load it with `hcm import`.
    """
    if stage == "research":
        system, body, schema = RESEARCH_SYSTEM, research_request(topic), Research
    elif stage == "script":
        if research is None:
            raise ValueError("The script prompt needs research.json first.")
        system, body, schema = SCRIPT_SYSTEM, script_prompt(research), Script
    else:
        raise ValueError("stage must be research or script")
    web = ("Search the web for this. Every source must be a real page you actually found, with its real URL.\n\n"
           if stage == "research" else "")
    return (
        f"{system}\n\n{web}{body}\n\n"
        "OUTPUT FORMAT (important): reply with ONE JSON object and nothing else. No introduction, no notes, "
        "no markdown. If your answer would be long, keep going until the JSON is complete. "
        "It must validate against this JSON Schema:\n"
        f"{json.dumps(schema.model_json_schema(), separators=(',', ':'))}\n"
    )
