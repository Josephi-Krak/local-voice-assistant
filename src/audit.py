"""
JSONL audit log for JARVIS V2.1.
Daily rotation, 30-day retention, sensitive content redacted.

Event schema: { "ts": ISO8601, "event": type, "data": {...} }

Event types and their data shapes:
  wake:             { trigger: "wake_word"|"clap"|"hotkey" }
  stt:              { transcript, confidence, duration_ms }
  llm_call:         { model, input_tokens, output_tokens, cost_usd, duration_ms }
  tool_call:        { name, args, result_summary, duration_ms, ok }
  tts:              { engine, text_length, duration_ms }
  error:            { where, message, recoverable }
  confirm:          { tool, args, decision: "yes"|"no"|"timeout" }
  hot_window_close: { reason: "phrase"|"silence"|"max"|"escape"|"two_misses" }
  save_memory:      { category, fact_preview }
"""

import json
import logging
import logging.handlers
import os
import re
from datetime import datetime, timezone
from pathlib import Path

LOG_PATH = os.path.expanduser("~/.local/share/jarvis/audit.log")
RETENTION_DAYS = 30

_REDACT_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9\-_]{20,}", re.IGNORECASE),
    re.compile(r"(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9+/]{40,}={0,2}"),  # base64-ish long strings
    re.compile(r"\b(?:[0-9]{4}[- ]?){3}[0-9]{4}\b"),  # credit card pattern
]


def _redact(text: str) -> str:
    for pat in _REDACT_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


def _make_handler() -> logging.handlers.TimedRotatingFileHandler:
    Path(LOG_PATH).parent.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.TimedRotatingFileHandler(
        LOG_PATH,
        when="midnight",
        interval=1,
        backupCount=RETENTION_DAYS,
        encoding="utf-8",
        utc=False,
    )
    h.suffix = "%Y-%m-%d"
    h.namer = lambda name: name + ".gz" if not name.endswith(".gz") else name
    h.rotator = _gzip_rotator
    h.setFormatter(logging.Formatter("%(message)s"))
    return h


def _gzip_rotator(source: str, dest: str) -> None:
    import gzip
    import shutil
    if not dest.endswith(".gz"):
        dest = dest + ".gz"
    with open(source, "rb") as f_in, gzip.open(dest, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)
    os.remove(source)


_logger: logging.Logger | None = None


def _get_logger() -> logging.Logger:
    global _logger
    if _logger is None:
        _logger = logging.getLogger("jarvis.audit")
        _logger.setLevel(logging.INFO)
        _logger.propagate = False
        _logger.addHandler(_make_handler())
    return _logger


def log(event_type: str, data: dict) -> None:
    """Write a single audit event. data values are redacted before write."""
    ts = datetime.now(timezone.utc).isoformat()
    safe_data = json.loads(_redact(json.dumps(data)))
    entry = {"ts": ts, "event": event_type, "data": safe_data}
    _get_logger().info(json.dumps(entry, ensure_ascii=False))
