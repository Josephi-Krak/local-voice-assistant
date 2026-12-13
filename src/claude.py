import json
import logging

import anthropic

from .core import all_plugins, Ctx

log = logging.getLogger(__name__)


def _client(ctx: Ctx) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=ctx.secrets.get("anthropic_key"))


def l2_classify(text: str, ctx: Ctx) -> tuple[str | None, float]:
    intent_lines = []
    for p in all_plugins():
        intent_lines.append(f"{p['name']}: {', '.join(p['triggers'][:4])}")

    system = (
        "You are a voice assistant intent classifier. "
        "Given available intents and user text, respond with JSON only: "
        '{"intent": "<name or null>", "confidence": <0.0-1.0>}. '
        "Return null if no intent fits with confidence >= 0.6."
    )
    prompt = "Intents:\n{}\n\nUser said: {!r}".format("\n".join(intent_lines), text)

    try:
        resp = _client(ctx).messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=64,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = resp.content[0].text.strip()
        # strip markdown code fences if Haiku wraps the JSON
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data = json.loads(raw.strip())
        intent = data.get("intent")
        confidence = float(data.get("confidence", 0.0))
        if intent and confidence >= 0.6:
            return intent, confidence
    except Exception as e:
        log.warning("L2 classify failed: %s", e)
    return None, 0.0


def l3_freeform(text: str, ctx: Ctx) -> str:
    system = (
        "You are JARVIS, Joseph's personal PC assistant. "
        "Be casual, chill, and direct — like a smart friend who happens to know everything. "
        "Keep it short (1-3 sentences). No filler words, no 'Sure!' or 'Of course!'. "
        "A little dry humor is fine. Address him as Joseph occasionally but not every response. "
        "No emojis. If you don't know something just say so straight up. "
        "IMPORTANT: your responses are spoken aloud via text-to-speech. "
        "Never use URLs, domain names, symbols, or markdown — plain spoken English only."
    )
    try:
        resp = _client(ctx).messages.create(
            model="claude-sonnet-4-6",
            max_tokens=150,
            system=system,
            messages=[{"role": "user", "content": text}],
        )
        return resp.content[0].text.strip()
    except Exception as e:
        log.warning("L3 freeform failed: %s", e)
        return "I didn't catch that, Joseph."
