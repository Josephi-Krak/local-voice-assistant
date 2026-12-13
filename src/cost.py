"""
Daily cost tracker for JARVIS V2.1.
State persisted to cost_state.json, reset at local midnight.
$2/day warn, $5/day hard stop.
"""

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

STATE_PATH = os.path.expanduser("~/.local/share/jarvis/cost_state.json")
TZ = ZoneInfo("Europe/Vilnius")

# Pricing per million tokens (USD)
_PRICING = {
    "claude-sonnet-4-6": {
        "input": 3.00,
        "output": 15.00,
        "cache_write": 3.75,
        "cache_read": 0.30,
    },
    "claude-haiku-4-5-20251001": {
        "input": 0.80,
        "output": 4.00,
        "cache_write": 1.00,
        "cache_read": 0.08,
    },
}

WARN_USD = 2.0
STOP_USD = 5.0


class CostTracker:
    def __init__(self, warn_usd: float = WARN_USD, stop_usd: float = STOP_USD):
        self.warn_usd = warn_usd
        self.stop_usd = stop_usd
        self._state = self._load()
        self._warned = False

    def add(self, model: str, usage) -> dict:
        """
        Record token usage from an Anthropic API response.
        usage: anthropic Usage object with input_tokens, output_tokens,
               cache_creation_input_tokens, cache_read_input_tokens.
        Returns {"dollars": float, "today": float, "warn": bool, "stop": bool}
        """
        self._reset_if_new_day()

        pricing = _PRICING.get(model, _PRICING["claude-sonnet-4-6"])

        input_tok = getattr(usage, "input_tokens", 0) or 0
        output_tok = getattr(usage, "output_tokens", 0) or 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0

        # cache_write and cache_read are subsets of input_tokens in Anthropic billing
        # Regular (non-cached) input = input_tokens - cache_write - cache_read
        regular_input = max(0, input_tok - cache_write - cache_read)

        cost = (
            regular_input * pricing["input"] / 1_000_000
            + output_tok * pricing["output"] / 1_000_000
            + cache_write * pricing["cache_write"] / 1_000_000
            + cache_read * pricing["cache_read"] / 1_000_000
        )

        self._state["dollars"] += cost
        self._state["input_tokens"] += input_tok
        self._state["output_tokens"] += output_tok
        self._save()

        warn = self._state["dollars"] >= self.warn_usd and not self._warned
        if warn:
            self._warned = True

        return {
            "dollars": round(cost, 6),
            "today": round(self._state["dollars"], 4),
            "warn": warn,
            "stop": self._state["dollars"] >= self.stop_usd,
        }

    def today_usd(self) -> float:
        self._reset_if_new_day()
        return self._state["dollars"]

    def is_stopped(self) -> bool:
        self._reset_if_new_day()
        return self._state["dollars"] >= self.stop_usd

    def reset(self) -> None:
        self._state = self._fresh_state()
        self._warned = False
        self._save()
        log.info("cost tracker manually reset")

    # ------------------------------------------------------------------ private

    def _fresh_state(self) -> dict:
        return {
            "date": datetime.now(TZ).strftime("%Y-%m-%d"),
            "input_tokens": 0,
            "output_tokens": 0,
            "dollars": 0.0,
        }

    def _load(self) -> dict:
        try:
            data = json.loads(Path(STATE_PATH).read_text())
            today = datetime.now(TZ).strftime("%Y-%m-%d")
            if data.get("date") != today:
                return self._fresh_state()
            return data
        except Exception:
            return self._fresh_state()

    def _save(self) -> None:
        try:
            Path(STATE_PATH).write_text(json.dumps(self._state, indent=2))
        except Exception as e:
            log.warning("cost state save failed: %s", e)

    def _reset_if_new_day(self) -> None:
        today = datetime.now(TZ).strftime("%Y-%m-%d")
        if self._state.get("date") != today:
            self._state = self._fresh_state()
            self._warned = False
            self._save()
