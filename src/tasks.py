"""
JARVIS V2.1 — local to-do list, backed by a single markdown file Joseph owns.

One file: ~/Notes/todo.md. Voice reads/writes it now; a future Telegram bot can
write to the same file without a rebuild. Tasks only — no notes, no calendar,
no scheduled reminders. Mirrors the idioms in jarvis/memory.py (flock-safe append,
bootstrap-if-missing, Europe/Vilnius dates).
"""

import fcntl
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TODO_PATH = os.path.expanduser("~/Notes/todo.md")
TZ = ZoneInfo("Europe/Vilnius")
HEADING = "# Todo"
_BOOTSTRAP = "# Todo\n\n"

MAX_TEXT = 200

# - [ ] 2026-05-31 do the thing  #tag   /  - [x] ...
_TASK_RE = re.compile(r"^- \[(?P<done>[ xX])\]\s+(?P<body>.*\S)\s*$")
# strip a leading ISO date and a trailing #tag for spoken output
_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\s+")
_TAG_SUFFIX_RE = re.compile(r"\s+#\S+\s*$")


def _ensure_exists() -> None:
    path = Path(TODO_PATH)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_BOOTSTRAP, encoding="utf-8")


def _spoken_body(body: str) -> str:
    """A task line body with the date prefix and #tag suffix removed, for TTS."""
    s = _DATE_PREFIX_RE.sub("", body)
    s = _TAG_SUFFIX_RE.sub("", s)
    return s.strip()


def _join_spoken(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def add_task(text: str, tag: str | None = None) -> dict:
    """Append a new open task under the Todo heading."""
    text = (text or "").strip()
    if not text:
        return {"ok": False, "value_spoken": "I need something to add."}
    if len(text) > MAX_TEXT:
        return {"ok": False, "value_spoken": "That task is too long."}

    tag = (tag or "").strip().lstrip("#")
    date_str = datetime.now(TZ).strftime("%Y-%m-%d")
    line = f"- [ ] {date_str} {text}"
    if tag:
        line += f"  #{tag}"

    _ensure_exists()
    with open(TODO_PATH, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            content = fh.read()
            lines = content.split("\n")

            # Find the Todo heading; ensure it exists.
            heading_idx = None
            for i, ln in enumerate(lines):
                if ln.rstrip() == HEADING:
                    heading_idx = i
                    break
            if heading_idx is None:
                # No heading — prepend one.
                lines = [HEADING, ""] + lines
                heading_idx = 0

            # Ensure exactly one blank line sits right after the heading, so the
            # file stays human-readable (Joseph reads this first).
            if heading_idx + 1 >= len(lines) or lines[heading_idx + 1].strip() != "":
                lines.insert(heading_idx + 1, "")

            # Insert after the last existing task line in the section, keeping
            # newest at the bottom; otherwise right after the heading's blank line.
            insert_at = heading_idx + 2
            for i in range(heading_idx + 1, len(lines)):
                if lines[i].startswith("# ") and i != heading_idx:
                    break
                if _TASK_RE.match(lines[i]):
                    insert_at = i + 1

            lines.insert(insert_at, line)

            fh.seek(0)
            fh.write("\n".join(lines))
            fh.truncate()
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)

    return {"ok": True, "task": text, "value_spoken": f"Added: {text}."}


def list_tasks(include_done: bool = False, tag: str | None = None) -> dict:
    """Return open tasks (and done, if asked), with a TTS-friendly summary."""
    _ensure_exists()
    content = Path(TODO_PATH).read_text(encoding="utf-8")
    tag_filter = (tag or "").strip().lstrip("#").lower()

    tasks: list[dict] = []
    for ln in content.split("\n"):
        m = _TASK_RE.match(ln)
        if not m:
            continue
        done = m.group("done").lower() == "x"
        if done and not include_done:
            continue
        body = m.group("body")
        if tag_filter:
            tags = [t[1:].lower() for t in re.findall(r"#\S+", body)]
            if tag_filter not in tags:
                continue
        tasks.append({"done": done, "text": _spoken_body(body), "raw": body})

    open_tasks = [t for t in tasks if not t["done"]]
    spoken_items = [t["text"] for t in (tasks if include_done else open_tasks)]

    if not spoken_items:
        if tag_filter:
            summary = f"Nothing on your list tagged {tag_filter}."
        else:
            summary = "Your list is empty."
    else:
        n = len(spoken_items)
        noun = "thing" if n == 1 else "things"
        summary = f"{n} {noun}: {_join_spoken(spoken_items)}."

    return {
        "ok": True,
        "open_count": len(open_tasks),
        "tasks": tasks,
        "value_spoken": summary,
    }


def complete_task(match: str) -> dict:
    """Mark the single open task matching `match` (substring, case-insensitive) done."""
    needle = (match or "").strip().lower()
    if not needle:
        return {"ok": False, "value_spoken": "Which task should I mark done?"}

    _ensure_exists()
    with open(TODO_PATH, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            lines = fh.read().split("\n")
            hits = []  # (line_index, spoken_text)
            for i, ln in enumerate(lines):
                m = _TASK_RE.match(ln)
                if not m or m.group("done").lower() == "x":
                    continue
                body = m.group("body")
                if needle in body.lower():
                    hits.append((i, _spoken_body(body)))

            if not hits:
                return {"ok": False, "value_spoken": f"I couldn't find a task matching {match}."}
            if len(hits) > 1:
                return {"ok": False, "value_spoken": "That matches more than one task. Be more specific."}

            idx, spoken = hits[0]
            lines[idx] = lines[idx].replace("- [ ]", "- [x]", 1)

            fh.seek(0)
            fh.write("\n".join(lines))
            fh.truncate()
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)

    return {"ok": True, "value_spoken": f"Marked done: {spoken}."}
