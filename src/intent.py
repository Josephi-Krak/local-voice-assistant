import re

from .core import all_plugins, Ctx

_WAKE_RE = re.compile(
    r"^(?:hey\s+jarvis|jarvis|ok\s+jarvis)[,.\s]*",
    re.IGNORECASE,
)


def strip_wake(text: str) -> str:
    return _WAKE_RE.sub("", text).strip()


def dispatch(raw: str, ctx: Ctx) -> str | None:
    text = strip_wake(raw)
    if not text:
        return None

    ctx.state.last_command = text

    # L1: literal triggers always before regex; within each group longest first
    plugins = sorted(
        all_plugins(),
        key=lambda p: (not p["regex"], max(len(t) for t in p["triggers"])),
        reverse=True,
    )
    for p in plugins:
        if _l1_matches(text, p):
            result = p["fn"](text, ctx)
            ctx.state.last_intent = p["name"]
            return result

    if not ctx.cfg.intent.l2_enabled:
        return None

    # L2: Haiku classifier
    from . import claude as _claude
    intent_name, _ = _claude.l2_classify(text, ctx)
    if intent_name:
        for p in all_plugins():
            if p["name"] == intent_name:
                ctx.state.last_intent = intent_name
                return p["fn"](text, ctx)

    if not ctx.cfg.intent.l3_enabled:
        return "I don't have a handler for that, Joseph."

    # L3: Sonnet free-form
    return _claude.l3_freeform(text, ctx)


def _l1_matches(text: str, p: dict) -> bool:
    for trigger in p["triggers"]:
        if p["regex"]:
            if re.search(trigger, text, re.IGNORECASE):
                return True
        else:
            # word-boundary match so "play" doesn't hit "display"
            pattern = r"\b" + re.escape(trigger.lower()) + r"\b"
            if re.search(pattern, text.lower()):
                return True
    return False
