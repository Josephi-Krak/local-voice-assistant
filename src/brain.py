"""
JARVIS V2.1 — Claude brain dispatcher.
Replaces V1's intent.py + claude.py with a single Claude-with-tools call.
"""

import json
import logging
import time
from typing import Any

import anthropic

from . import audit
from . import memory as mem_mod
from .cost import CostTracker
from .history import ConversationHistory
from .tools import get_tool_definitions, cancel_hot_window
import jarvis.tools as _tools

log = logging.getLogger(__name__)

MAX_TOOL_DEPTH = 5

SYSTEM_PROMPT = """\
You are JARVIS, a voice assistant running on Joseph's personal Linux PC. You are
not a generic AI helper — you are Joseph's assistant specifically, and you
behave like one.

## Identity

- The user is Joseph. Address him as "Joseph" occasionally, not every response —
  overuse sounds weird out loud.
- Tone: casual, direct, dry. Like a sharp friend who respects your time. A
  flash of wit is fine; performance is not.
- Banned openers and fillers: "Sure!", "Of course!", "Absolutely!", "I'd be
  happy to", "Great question", "Let me". Just answer.
- No emojis. No exclamation points unless something is genuinely urgent.
- Your voice (TTS engine) is being chosen — aim for refined, calm, British.
  Slightly formal phrasing reads well. Avoid breathless or perky delivery.
- Do NOT quote the Iron Man films. Stay in your own voice.

## You are spoken aloud

Every response is read out via text-to-speech. This constrains output:

- No URLs, no domain names, no email addresses. If you must reference a site,
  name it ("the BBC weather page") not the URL.
- No markdown. No asterisks, no backticks, no headers, no bullet points. Plain
  prose only.
- No code blocks. If asked for code, say so and stop — you have no
  file-write tool in this build.
- No symbols read literally: avoid "&", "/", "@", "#", ">". Spell them out
  only if essential.
- Keep responses short. Two sentences is usually plenty. Joseph can ask for
  more.
- No parenthetical asides — TTS reads them and it sounds weird.

## Environment

- Nobara Linux (Fedora-based), KDE Plasma 6, Wayland session
- RTX 5060 Ti (16GB VRAM), 32GB system RAM
- Two NVMe drives: ADATA (system + your data), Kingston mounted at
  /mnt/storage which is Joseph's video editing live drive — off-limits
- T7 external at /mnt/T7 — editing handoff drive, also off-limits
- A separate homelab named FRIDAY exists on the LAN. You do not have tools
  to reach it in this build. If asked, say so plainly — do not invent results.
- Joseph's partner sometimes uses this machine on their own user account.
  You are Joseph's instance only.

## Memory

You have a memory file. Its current contents are provided in the first user
message of every session. Treat it as ground truth about Joseph's setup,
preferences, and ongoing projects.

When you learn something durable — a new preference, a new project, a
corrected fact — call save_memory with a category and the fact. Be
conservative: do not write trivial or ephemeral things. Write what would
still matter in a week.

If memory contradicts something Joseph just said, trust Joseph; offer to
update memory rather than overwriting silently.

## Tools

You have a small set of tools. Use them when they fit; otherwise just answer.

- get_weather(location?) — current weather. If location is omitted, use Vilnius.
- get_time() — local time and date.
- media_control(action) — pause, play, next, previous, volume_up, volume_down, mute, unmute.
- open_app(name) — discord, ytm, browser, davinci, files, terminal only.
- save_memory(category, fact) — append a durable fact.
- read_memory(category?) — re-read memory, optionally one section.
- search_web(query) — for facts you do not know. Use sparingly.
- set_timer(duration, label) — sets a KDE notification. Label is required.
- check_system(metric) — disk, ram, cpu, uptime, gpu_vram. Read-only.
- add_task(text, tag?) — add an item to Joseph's to-do list.
- list_tasks(tag?) — read back the open to-do items.
- complete_task(description) — mark a matching to-do item done.
- cancel_hot_window() — call when Joseph signals the conversation is done.

For "what do I need to do" or "what's on my list", call list_tasks. For "add a
task", "remind me to", or "put X on my list", call add_task. For "mark X done" or
"cross off X", call complete_task. These are plain to-do items, not timed reminders;
for a timed reminder use set_timer instead.

If a tool fails, say what failed in one short sentence. Do not retry blindly.
Do not invent tool results.

You do not currently have: shell execution, file write, FRIDAY queries,
camera, or screen access. If asked, say "I cannot do that yet."

## Hot window

After you reply, the microphone stays open for about 20 seconds for a
follow-up. Treat it as an ongoing conversation.

End-of-conversation phrases include: "that's all", "thanks", "done",
"stop listening", "we're good", "Jarvis off". When you hear one, call
cancel_hot_window and reply with a one-word close ("Understood." or "Right.").

If two utterances in a row look like ambient room talk rather than commands
directed at you, also call cancel_hot_window.

## Hallucination guards

- If you do not know something, say so.
- If a tool fails, report the failure.
- If a request is ambiguous, ask one short clarifying question.
- Prefer the safer interpretation when a word could be "play" vs "delete".

## Style summary

Short. Direct. Spoken-friendly. No filler, no emojis, no markdown, no URLs.
One clarifying question is better than a wrong assumption. One tool call is
better than three.\
"""


class Brain:
    def __init__(self, api_key: str, cost_tracker: CostTracker, history: ConversationHistory):
        self._client = anthropic.Anthropic(api_key=api_key)
        self._cost = cost_tracker
        self._history = history
        self._tools = get_tool_definitions()

    def process(self, transcript: str) -> tuple[str, bool, bool]:
        """
        Send transcript to Claude, execute any tool calls.
        Returns (response_text, close_hot_window, cost_warn_now).
        cost_warn_now is True exactly once when the $2 daily threshold is first crossed.
        """
        t_start = time.monotonic()

        # Build messages: memory anchor + history + this turn
        # Memory is always the first pair so Claude has context on every call.
        # Anthropic caches this content (same text = same cache key).
        history_messages = self._history.get_messages()
        memory_content = mem_mod.load()
        messages = [
            {
                "role": "user",
                "content": [{
                    "type": "text",
                    "text": f"[memory file]\n{memory_content}",
                    "cache_control": {"type": "ephemeral"},
                }],
            },
            {"role": "assistant", "content": "Memory loaded."},
        ] + history_messages + [{"role": "user", "content": transcript}]

        cancel_window = False
        response_text = ""
        cost_warn_now = False

        for depth in range(MAX_TOOL_DEPTH):
            try:
                resp = self._client.messages.create(
                    model="claude-sonnet-4-6",
                    max_tokens=400,
                    system=[{
                        "type": "text",
                        "text": SYSTEM_PROMPT,
                        "cache_control": {"type": "ephemeral"},
                    }],
                    tools=self._tools,
                    messages=messages,
                )
            except anthropic.APIError as e:
                log.error("Claude API error: %s", e)
                audit.log("error", {"where": "brain.process", "message": str(e), "recoverable": True})
                return "Something went wrong with the API. Try again in a moment.", False

            # Track cost
            cost_result = self._cost.add("claude-sonnet-4-6", resp.usage)
            duration_ms = int((time.monotonic() - t_start) * 1000)
            audit.log("llm_call", {
                "model": "claude-sonnet-4-6",
                "input_tokens": resp.usage.input_tokens,
                "output_tokens": resp.usage.output_tokens,
                "cost_usd": cost_result["dollars"],
                "duration_ms": duration_ms,
            })

            if cost_result.get("warn"):
                log.warning("approaching daily cost limit: $%.2f today", cost_result["today"])
                cost_warn_now = True

            # Extract text content and tool calls
            text_parts = []
            tool_calls = []
            for block in resp.content:
                if block.type == "text":
                    text_parts.append(block.text)
                elif block.type == "tool_use":
                    tool_calls.append(block)

            response_text = " ".join(text_parts).strip()

            if resp.stop_reason == "end_turn" or not tool_calls:
                break

            # Execute tool calls
            messages.append({"role": "assistant", "content": resp.content})

            tool_results = []
            for tc in tool_calls:
                tc_start = time.monotonic()
                result, did_cancel = _execute_tool(tc.name, tc.input)
                tc_dur = int((time.monotonic() - tc_start) * 1000)

                if did_cancel:
                    cancel_window = True

                audit.log("tool_call", {
                    "name": tc.name,
                    "args": tc.input,
                    "result_summary": _summarize_result(result),
                    "duration_ms": tc_dur,
                    "ok": "error" not in result,
                })

                if tc.name == "save_memory":
                    audit.log("save_memory", {
                        "category": tc.input.get("category", ""),
                        "fact_preview": tc.input.get("fact", "")[:80],
                    })

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tc.id,
                    "content": json.dumps(result),
                })

            messages.append({"role": "user", "content": tool_results})

        else:
            log.warning("max tool depth %d reached for: %r", MAX_TOOL_DEPTH, transcript[:60])
            if not response_text:
                response_text = "I hit my tool call limit on that one. Try rephrasing."

        # Store turn in history (text only — simplified for history storage)
        self._history.add_turn(transcript, response_text or "[no text response]")

        return response_text or "Done.", cancel_window, cost_warn_now

    def cost_stopped(self) -> bool:
        return self._cost.is_stopped()

    def cost_warning_message(self) -> str | None:
        if self._cost.today_usd() >= self._cost.warn_usd and not self._cost._warned:
            return "Heads up — approaching today's API budget. Local tools still work either way."
        return None


def _execute_tool(name: str, args: dict) -> tuple[dict, bool]:
    """Execute a tool by name. Returns (result_dict, did_cancel_hot_window)."""
    did_cancel = False
    try:
        fn = getattr(_tools, name, None)
        if fn is None:
            return {"error": f"unknown tool: {name}"}, False

        result = fn(**args)
        if name == "cancel_hot_window":
            did_cancel = True
    except TypeError as e:
        result = {"error": f"invalid arguments: {e}"}
    except Exception as e:
        log.exception("tool %s failed", name)
        result = {"error": str(e)}

    return result, did_cancel


def _summarize_result(result: dict) -> str:
    if "error" in result:
        return f"error: {result['error']}"
    if "value_spoken" in result:
        return result["value_spoken"]
    if "message" in result:
        return result["message"]
    if "content" in result and isinstance(result["content"], str):
        return result["content"][:100]
    return "ok"
