"""
JARVIS V2.1 — 10 SAFE tool implementations.
All tools are read-only or narrowly-scoped writes (memory, timers).
No shell execution, no file writes outside jarvis data dir.
"""

import json
import logging
import os
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

TZ = ZoneInfo("Europe/Vilnius")
TIMERS_PATH = os.path.expanduser("~/.local/share/jarvis/timers.json")

# Whitelisted app name → (launch_cmd_or_None, kwin_script_or_None, window_match)
_APP_MAP = {
    "discord": {
        "kwin_script": os.path.expanduser("~/.local/bin/focus-discord.js"),
        "kwin_name": "focus-discord-temp",
        "launch": "/usr/bin/discord",
        "check": "discord",
    },
    "ytm": {
        "kwin_script": os.path.expanduser("~/.local/bin/focus-ytm.js"),
        "kwin_name": "focus-ytm-temp",
        "launch_args": ["brave-browser", "--app=https://music.youtube.com"],
        "wmctrl_match": "brave-music.youtube.com",
    },
    "browser": {"launch": "brave-browser", "check": "brave-browser"},
    "davinci": {
        "launch_args": ["/opt/resolve/bin/resolve"],
        "fallback_launch": "resolve",
        "check": "resolve",
    },
    "files": {"launch": "dolphin", "check": "dolphin"},
    "terminal": {"launch": "kitty", "check": "kitty"},
}

_DURATION_RE = re.compile(
    r"(?:(\d+)\s*h(?:ours?)?)?\s*(?:(\d+)\s*m(?:in(?:utes?)?)?)?\s*(?:(\d+)\s*s(?:ec(?:onds?)?)?)?",
    re.IGNORECASE,
)


# ================================================================== definitions

def get_tool_definitions() -> list[dict]:
    """Return Anthropic-format tool definitions for all 10 SAFE tools."""
    return [
        {
            "name": "get_weather",
            "description": "Get current weather for a location. If location is omitted, uses Joseph's default location (Vilnius, Lithuania).",
            "input_schema": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": "City or 'City, Country'. Omit for Vilnius default.",
                    }
                },
            },
        },
        {
            "name": "get_time",
            "description": "Get the current local time and date in Joseph's timezone (Europe/Vilnius).",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "media_control",
            "description": "Control media playback or system volume.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["play", "pause", "next", "previous", "volume_up", "volume_down", "mute", "unmute"],
                        "description": "The media action to perform.",
                    }
                },
                "required": ["action"],
            },
        },
        {
            "name": "open_app",
            "description": "Launch or focus one of the whitelisted applications.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "enum": ["discord", "ytm", "browser", "davinci", "files", "terminal"],
                        "description": "Application to open.",
                    }
                },
                "required": ["name"],
            },
        },
        {
            "name": "save_memory",
            "description": (
                "Append a durable fact to the memory file. Use for things that still matter in a week — "
                "preferences, projects, environment changes — not ephemeral state."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["identity", "environment", "services", "projects", "preferences", "people", "recent"],
                    },
                    "fact": {
                        "type": "string",
                        "description": "One fact in plain prose, max 280 chars.",
                    },
                },
                "required": ["category", "fact"],
            },
        },
        {
            "name": "read_memory",
            "description": (
                "Re-read the memory file or a single section. The full file is already in your context at session start — "
                "only call this if you suspect memory changed mid-session."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["identity", "environment", "services", "projects", "preferences", "people", "recent"],
                        "description": "Section to read. Omit for full file.",
                    }
                },
            },
        },
        {
            "name": "search_web",
            "description": "Search the web for current information you do not know from training or memory. Use sparingly.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query, max 200 chars.",
                    }
                },
                "required": ["query"],
            },
        },
        {
            "name": "set_timer",
            "description": "Set a timer with a label. Fires a KDE desktop notification when it expires.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "duration": {
                        "type": "string",
                        "description": "Duration string like '25m', '1h30m', '10s'. Must be 5s–24h.",
                    },
                    "label": {
                        "type": "string",
                        "description": "What the timer is for, max 60 chars.",
                    },
                },
                "required": ["duration", "label"],
            },
        },
        {
            "name": "check_system",
            "description": "Read a system metric. Read-only.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "enum": ["disk", "ram", "cpu", "uptime", "gpu_vram"],
                    }
                },
                "required": ["metric"],
            },
        },
        {
            "name": "cancel_hot_window",
            "description": "End the current conversation window. Call when Joseph signals he is done (says 'thanks', 'that's all', 'done', etc.).",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "add_task",
            "description": "Add an item to Joseph's to-do list. Use for 'add a task', 'remind me to', 'put X on my list'. This is a plain to-do, not a timed reminder.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "The task in plain words, max 200 chars.",
                    },
                    "tag": {
                        "type": "string",
                        "description": "Optional one-word category like 'home', 'editing', 'admin'. Omit if none fits.",
                    },
                },
                "required": ["text"],
            },
        },
        {
            "name": "list_tasks",
            "description": "Read back the open items on Joseph's to-do list. Use for 'what's on my list', 'what do I need to do'.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "tag": {
                        "type": "string",
                        "description": "Optional category to filter by. Omit for the whole list.",
                    }
                },
            },
        },
        {
            "name": "complete_task",
            "description": "Mark a to-do item done. Use for 'mark X done', 'cross off X', 'I finished X'.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "description": {
                        "type": "string",
                        "description": "Enough words from the task to identify it, e.g. 'the ISP one'.",
                    }
                },
                "required": ["description"],
            },
        },
    ]


# ================================================================== implementations

def get_weather(location: str | None = None) -> dict:
    import requests
    loc = (location or "Vilnius,Lithuania").strip()
    try:
        r = requests.get(
            f"https://wttr.in/{loc}",
            params={"format": "j1"},
            timeout=5,
        )
        r.raise_for_status()
        data = r.json()
        current = data["current_condition"][0]
        temp_c = int(current["temp_C"])
        feels_c = int(current["FeelsLikeC"])
        desc = current["weatherDesc"][0]["value"]
        area = data["nearest_area"][0]["areaName"][0]["value"]
        country = data["nearest_area"][0]["country"][0]["value"]
        return {
            "temp_c": temp_c,
            "feels_like_c": feels_c,
            "condition": desc,
            "location_resolved": f"{area}, {country}",
            "source": "wttr.in",
        }
    except Exception as e:
        return {"error": f"weather service unreachable: {e}"}


def get_time() -> dict:
    now = datetime.now(TZ)
    spoken = _format_time_spoken(now)
    return {
        "iso": now.isoformat(),
        "spoken": spoken,
        "day_of_week": now.strftime("%A"),
    }


def media_control(action: str) -> dict:
    valid = {"play", "pause", "next", "previous", "volume_up", "volume_down", "mute", "unmute"}
    if action not in valid:
        return {"ok": False, "action": action, "message": f"invalid action: {action}"}

    try:
        if action in ("play", "pause"):
            subprocess.run(["playerctl", action], capture_output=True, timeout=3)
        elif action == "next":
            subprocess.run(["playerctl", "next"], capture_output=True, timeout=3)
        elif action == "previous":
            subprocess.run(["playerctl", "previous"], capture_output=True, timeout=3)
        elif action == "volume_up":
            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%+"], capture_output=True, timeout=3)
        elif action == "volume_down":
            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"], capture_output=True, timeout=3)
        elif action == "mute":
            subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"], capture_output=True, timeout=3)
        elif action == "unmute":
            subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"], capture_output=True, timeout=3)
        return {"ok": True, "action": action, "message": f"{action} done"}
    except Exception as e:
        return {"ok": False, "action": action, "message": str(e)}


def open_app(name: str) -> dict:
    app = _APP_MAP.get(name)
    if not app:
        return {"ok": False, "app": name, "message": f"'{name}' is not in the allowed app list"}

    try:
        # KWin toggle for Discord and YTM
        if "kwin_script" in app:
            _kwin_run(app["kwin_script"], app["kwin_name"])
            if "check" in app and not _is_running(app["check"]):
                if "launch" in app:
                    subprocess.Popen([app["launch"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "app": name, "message": f"{name} toggled"}

        # YTM: check wmctrl, launch if not open
        if name == "ytm":
            r = subprocess.run(["wmctrl", "-lx"], capture_output=True, text=True, timeout=3)
            if "brave-music.youtube.com" not in r.stdout:
                subprocess.Popen(app["launch_args"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "app": name, "message": "YouTube Music opened"}

        # Generic launch
        launch_cmd = app.get("launch_args") or ([app["launch"]] if "launch" in app else None)
        if not launch_cmd:
            return {"ok": False, "app": name, "message": "no launch command configured"}

        # Try primary launch command, fall back if binary not found
        try:
            subprocess.Popen(launch_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            if "fallback_launch" in app:
                subprocess.Popen([app["fallback_launch"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                raise

        return {"ok": True, "app": name, "message": f"{name} launched"}
    except Exception as e:
        return {"ok": False, "app": name, "message": str(e)}


def save_memory(category: str, fact: str) -> dict:
    from . import memory as mem
    result = mem.append(category, fact)
    return result


def read_memory(category: str | None = None) -> dict:
    from . import memory as mem
    if category:
        content = mem.load_section(category)
    else:
        content = mem.load()
    lines = content.split("\n")
    return {
        "content": content,
        "sections": [l[2:] for l in lines if l.startswith("# ")],
        "total_lines": len(lines),
    }


def add_task(text: str, tag: str | None = None) -> dict:
    from . import tasks
    return tasks.add_task(text, tag)


def list_tasks(tag: str | None = None) -> dict:
    from . import tasks
    return tasks.list_tasks(tag=tag)


def complete_task(description: str) -> dict:
    from . import tasks
    return tasks.complete_task(match=description)


def search_web(query: str) -> dict:
    if len(query) > 200:
        query = query[:200]
    try:
        from duckduckgo_search import DDGS
        with DDGS() as ddgs:
            raw = list(ddgs.text(query, max_results=4))
        results = [
            {"title": r.get("title", ""), "snippet": r.get("body", "")}
            for r in raw
        ]
        # Build a brief summary for Claude (no URLs — TTS can't speak them)
        snippets = " ".join(r["snippet"][:120] for r in results[:3] if r["snippet"])
        return {"results": results, "summary": snippets[:500]}
    except ImportError:
        return {"error": "search unavailable (duckduckgo-search not installed)"}
    except Exception as e:
        return {"error": f"search unavailable: {e}"}


def set_timer(duration: str, label: str) -> dict:
    if len(label) > 60:
        return {"ok": False, "message": "label exceeds 60 chars"}

    seconds = _parse_duration(duration)
    if seconds is None:
        return {"ok": False, "message": f"could not parse duration: {duration!r}"}
    if not (5 <= seconds <= 86400):
        return {"ok": False, "message": "duration must be between 5 seconds and 24 hours"}

    now = datetime.now(TZ)
    fires_at = datetime.fromtimestamp(now.timestamp() + seconds, tz=TZ)
    timer_id = str(uuid.uuid4())[:8]

    timers = _load_timers()
    timers.append({
        "id": timer_id,
        "label": label,
        "fires_at": fires_at.isoformat(),
        "duration_s": seconds,
    })
    _save_timers(timers)

    return {"ok": True, "fires_at": fires_at.isoformat(), "timer_id": timer_id}


def check_system(metric: str) -> dict:
    valid = {"disk", "ram", "cpu", "uptime", "gpu_vram"}
    if metric not in valid:
        return {"metric": metric, "error": f"unknown metric: {metric}"}

    try:
        if metric == "disk":
            return _check_disk()
        elif metric == "ram":
            return _check_ram()
        elif metric == "cpu":
            return _check_cpu()
        elif metric == "uptime":
            return _check_uptime()
        elif metric == "gpu_vram":
            return _check_gpu_vram()
    except Exception as e:
        return {"metric": metric, "error": str(e)}


def cancel_hot_window() -> dict:
    # The actual hot-window closing is signaled via the _cancel_flag in brain.py
    return {"ok": True}


# ================================================================== helpers

def _kwin_run(script_path: str, plugin_name: str) -> None:
    base = ["gdbus", "call", "--session", "--dest", "org.kde.KWin",
            "--object-path", "/Scripting", "--method"]
    subprocess.run(base + ["org.kde.kwin.Scripting.loadScript", script_path, plugin_name],
                   capture_output=True, timeout=3)
    subprocess.run(base + ["org.kde.kwin.Scripting.start"],
                   capture_output=True, timeout=3)
    subprocess.run(base + ["org.kde.kwin.Scripting.unloadScript", plugin_name],
                   capture_output=True, timeout=3)


def _is_running(name: str) -> bool:
    return subprocess.run(["pgrep", "-x", name], capture_output=True).returncode == 0


def _parse_duration(s: str) -> int | None:
    """Parse '25m', '1h30m', '10s', '2h' etc. → seconds. Returns None if unparseable."""
    s = s.strip()
    m = _DURATION_RE.fullmatch(s)
    if not m or not any(m.groups()):
        return None
    hours = int(m.group(1) or 0)
    minutes = int(m.group(2) or 0)
    seconds = int(m.group(3) or 0)
    total = hours * 3600 + minutes * 60 + seconds
    return total if total > 0 else None


def _load_timers() -> list[dict]:
    try:
        return json.loads(Path(TIMERS_PATH).read_text())
    except Exception:
        return []


def _save_timers(timers: list[dict]) -> None:
    Path(TIMERS_PATH).parent.mkdir(parents=True, exist_ok=True)
    Path(TIMERS_PATH).write_text(json.dumps(timers, indent=2))


def _format_time_spoken(dt: datetime) -> str:
    hour = dt.hour
    minute = dt.minute
    am_pm = "in the morning" if hour < 12 else ("in the afternoon" if hour < 18 else "in the evening")
    h12 = hour % 12 or 12

    if minute == 0:
        time_str = f"{_num_to_words(h12)} o'clock {am_pm}"
    elif minute == 15:
        time_str = f"quarter past {_num_to_words(h12)} {am_pm}"
    elif minute == 30:
        time_str = f"half past {_num_to_words(h12)} {am_pm}"
    elif minute == 45:
        next_h = (h12 % 12) + 1
        time_str = f"quarter to {_num_to_words(next_h)} {am_pm}"
    elif minute < 30:
        time_str = f"{_num_to_words(minute)} past {_num_to_words(h12)} {am_pm}"
    else:
        time_str = f"{_num_to_words(60 - minute)} to {_num_to_words((h12 % 12) + 1)} {am_pm}"

    date_str = dt.strftime(f"on %A the {dt.day}{_ordinal(dt.day)} of %B")
    return f"{time_str}, {date_str}"


def _ordinal(n: int) -> str:
    if 11 <= n <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


_WORDS = [
    "", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen", "twenty", "twenty-one", "twenty-two",
    "twenty-three", "twenty-four", "twenty-five", "twenty-six", "twenty-seven",
    "twenty-eight", "twenty-nine", "thirty", "thirty-one", "thirty-two",
    "thirty-three", "thirty-four", "thirty-five", "thirty-six", "thirty-seven",
    "thirty-eight", "thirty-nine", "forty", "forty-one", "forty-two",
    "forty-three", "forty-four", "forty-five", "forty-six", "forty-seven",
    "forty-eight", "forty-nine", "fifty", "fifty-one", "fifty-two", "fifty-three",
    "fifty-four", "fifty-five", "fifty-six", "fifty-seven", "fifty-eight", "fifty-nine",
]


def _num_to_words(n: int) -> str:
    if 0 <= n < len(_WORDS):
        return _WORDS[n]
    return str(n)


def _check_disk() -> dict:
    r = subprocess.run(["df", "-BG", "/"], capture_output=True, text=True, timeout=5)
    lines = r.stdout.strip().split("\n")
    if len(lines) < 2:
        return {"metric": "disk", "error": "df parse failed"}
    parts = lines[1].split()
    total = parts[1].rstrip("G")
    used = parts[2].rstrip("G")
    avail = parts[3].rstrip("G")
    pct = parts[4].rstrip("%")
    spoken = f"{pct} percent used, {avail} gigabytes free of {total} total"
    return {"metric": "disk", "value_spoken": spoken, "raw": {"total_gb": total, "used_gb": used, "avail_gb": avail, "pct": pct}}


def _check_ram() -> dict:
    with open("/proc/meminfo") as f:
        lines = {l.split(":")[0]: l.split(":")[1].strip() for l in f if ":" in l}
    total_kb = int(lines.get("MemTotal", "0 kB").split()[0])
    avail_kb = int(lines.get("MemAvailable", "0 kB").split()[0])
    used_kb = total_kb - avail_kb
    pct = round(used_kb / total_kb * 100) if total_kb else 0
    spoken = f"{pct} percent used, {avail_kb // 1024} megabytes free of {total_kb // 1024} total"
    return {"metric": "ram", "value_spoken": spoken, "raw": {"total_mb": total_kb // 1024, "avail_mb": avail_kb // 1024, "pct": pct}}


def _check_cpu() -> dict:
    with open("/proc/loadavg") as f:
        parts = f.read().split()
    load1, load5, load15 = parts[0], parts[1], parts[2]
    spoken = f"load average {load1} over the last minute, {load5} over five minutes"
    return {"metric": "cpu", "value_spoken": spoken, "raw": {"load1": load1, "load5": load5, "load15": load15}}


def _check_uptime() -> dict:
    r = subprocess.run(["uptime", "-p"], capture_output=True, text=True, timeout=5)
    spoken = r.stdout.strip().replace("up ", "")
    return {"metric": "uptime", "value_spoken": spoken, "raw": {"uptime_str": spoken}}


def _check_gpu_vram() -> dict:
    r = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=5,
    )
    if r.returncode != 0:
        return {"metric": "gpu_vram", "error": "nvidia-smi unavailable"}
    parts = r.stdout.strip().split(",")
    used_mb = int(parts[0].strip())
    total_mb = int(parts[1].strip())
    free_mb = total_mb - used_mb
    pct = round(used_mb / total_mb * 100) if total_mb else 0
    spoken = f"{used_mb} of {total_mb} megabytes used, {free_mb} free, {pct} percent"
    return {"metric": "gpu_vram", "value_spoken": spoken, "raw": {"used_mb": used_mb, "total_mb": total_mb, "free_mb": free_mb}}
