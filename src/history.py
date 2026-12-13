"""
Rolling conversation history for JARVIS V2.1.
- 10 turns in RAM (one turn = user message + assistant response)
- When count > 10, oldest 5 are summarized via Haiku 4.5 into a [earlier context] note
- No disk persistence — resets on restart
"""

import logging
from typing import Any

log = logging.getLogger(__name__)

MAX_TURNS = 10
SUMMARIZE_AT = 10  # summarize when we exceed this
KEEP_RECENT = 5    # after summarize, keep this many turns verbatim


class ConversationHistory:
    def __init__(self):
        self._turns: list[dict] = []
        self._summary: str | None = None

    def add_turn(self, user_content: Any, assistant_content: Any) -> None:
        """
        Record a completed turn.
        user_content and assistant_content are already in Anthropic message format
        (str or list of content blocks).
        """
        self._turns.append({"user": user_content, "assistant": assistant_content})
        if len(self._turns) > SUMMARIZE_AT:
            self._summarize_old()

    def get_messages(self) -> list[dict]:
        """
        Return the conversation history as a list of Anthropic message dicts,
        ready to include in a messages= parameter.
        If there's a summary, it's prepended as a user message followed by
        a brief assistant acknowledgment.
        """
        msgs: list[dict] = []

        if self._summary:
            msgs.append({
                "role": "user",
                "content": f"[earlier context]\n{self._summary}",
            })
            msgs.append({
                "role": "assistant",
                "content": "Understood.",
            })

        for turn in self._turns:
            msgs.append({"role": "user", "content": turn["user"]})
            msgs.append({"role": "assistant", "content": turn["assistant"]})

        return msgs

    def clear(self) -> None:
        self._turns.clear()
        self._summary = None

    # ------------------------------------------------------------------ private

    def _summarize_old(self) -> None:
        """Summarize oldest turns via Haiku, collapse them into self._summary."""
        to_summarize = self._turns[:-KEEP_RECENT]
        self._turns = self._turns[-KEEP_RECENT:]

        try:
            import anthropic
            import os

            api_key = os.environ.get("ANTHROPIC_API_KEY") or _read_secret()
            client = anthropic.Anthropic(api_key=api_key)

            conversation_text = _turns_to_text(to_summarize)
            if self._summary:
                conversation_text = f"[previous summary]\n{self._summary}\n\n[new turns]\n{conversation_text}"

            resp = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=300,
                system=(
                    "You are summarizing a voice assistant conversation. "
                    "Produce a compact 2-4 sentence summary of what was discussed and any key facts established. "
                    "Focus on facts Joseph shared and decisions made. Skip pleasantries."
                ),
                messages=[{"role": "user", "content": conversation_text}],
            )
            self._summary = resp.content[0].text.strip()
            log.debug("history summarized: %d turns → %d chars", len(to_summarize), len(self._summary))
        except Exception as e:
            # On failure, just drop the old turns — better than crashing
            log.warning("history summarization failed: %s", e)
            if self._summary:
                self._summary += f" [earlier context omitted due to summarization error]"


def _turns_to_text(turns: list[dict]) -> str:
    lines = []
    for t in turns:
        u = t["user"] if isinstance(t["user"], str) else "[complex content]"
        a = t["assistant"] if isinstance(t["assistant"], str) else "[tool call response]"
        lines.append(f"Joseph: {u}\nJARVIS: {a}")
    return "\n\n".join(lines)


def _read_secret() -> str | None:
    import os
    path = os.path.expanduser("~/.config/jarvis/secrets")
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line.startswith("anthropic_key="):
                    return line.split("=", 1)[1]
    except Exception:
        pass
    return None
