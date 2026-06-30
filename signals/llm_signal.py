import os
import json
import re

from groq import Groq
from dotenv import load_dotenv

load_dotenv()

_client = None

PROMPT = """\
You are an expert content analyst specializing in identifying AI-generated text.

Carefully read the text below and evaluate the likelihood it was produced by an AI
system rather than written by a human.

Focus on:
1. Sentence rhythm — is it unusually uniform, or does it vary naturally?
2. Vocabulary — does it rely on predictable, "safe" word choices, or show genuine idiosyncrasy?
3. Structural logic — does the text flow organically or feel templated/assembled?
4. Authentic voice — does it contain the unexpected word choices, tonal shifts, or minor
   imperfections of genuine human expression?

Return ONLY a valid JSON object with no surrounding text:
{{
  "score": <number from 0.0 to 1.0 where 0.0 = clearly human-written, 1.0 = clearly AI-generated>,
  "rationale": "<one sentence describing the strongest signal you detected>"
}}

TEXT TO ANALYZE:
{text}"""


def _get_client() -> Groq:
    global _client
    if _client is None:
        api_key = os.environ.get("GROQ_API_KEY")
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is not set in environment")
        _client = Groq(api_key=api_key)
    return _client


def _extract_json(text: str) -> dict | None:
    """Pull the first {...} block out of a string and parse it."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass
    return None


def classify_with_llm(text: str) -> dict:
    """
    Calls Groq (llama-3.3-70b-versatile) and returns:
        {"score": float, "rationale": str}

    score: 0.0 = definitely human, 1.0 = definitely AI.
    Falls back to score=0.5 on any API or parse error so the pipeline
    degrades gracefully rather than crashing.
    """
    try:
        client = _get_client()
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": PROMPT.format(text=text)}],
            temperature=0.1,
            max_tokens=256,
        )
        raw = response.choices[0].message.content.strip()
        parsed = _extract_json(raw)

        if parsed is None:
            return {"score": 0.5, "rationale": "Could not parse LLM response"}

        score = float(parsed.get("score", 0.5))
        score = max(0.0, min(1.0, score))
        return {"score": score, "rationale": parsed.get("rationale", "")}

    except Exception as exc:
        return {"score": 0.5, "rationale": f"LLM signal unavailable: {exc}"}
