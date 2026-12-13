"""
JARVIS V2.1 — Background timer watcher.
Reads timers.json every 10s, fires notify-send on expiry, removes fired timers.
"""

import json
import logging
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .tools import TIMERS_PATH

log = logging.getLogger(__name__)

_CHECK_INTERVAL_S = 10


class TimerWatcher:
    def __init__(self):
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="jarvis-timers")
        self._thread.start()
        log.info("timer watcher started")

    def stop(self) -> None:
        self._stop_event.set()

    def _run(self) -> None:
        while not self._stop_event.wait(timeout=_CHECK_INTERVAL_S):
            try:
                self._check_timers()
            except Exception as e:
                log.warning("timer check error: %s", e)

    def _check_timers(self) -> None:
        path = Path(TIMERS_PATH)
        if not path.exists():
            return

        try:
            timers = json.loads(path.read_text())
        except Exception:
            return

        now = datetime.now(timezone.utc)
        remaining = []
        fired_any = False

        for t in timers:
            try:
                fires_at = datetime.fromisoformat(t["fires_at"])
                if fires_at.tzinfo is None:
                    fires_at = fires_at.replace(tzinfo=timezone.utc)

                if now >= fires_at:
                    self._fire(t)
                    fired_any = True
                else:
                    remaining.append(t)
            except Exception as e:
                log.warning("timer entry error: %s — %s", t, e)

        if fired_any:
            try:
                path.write_text(json.dumps(remaining, indent=2))
            except Exception as e:
                log.warning("could not save timers: %s", e)

    def _fire(self, timer: dict) -> None:
        label = timer.get("label", "Timer")
        timer_id = timer.get("id", "?")
        log.info("timer fired: %s (%s)", label, timer_id)
        subprocess.Popen(
            ["notify-send", "-t", "0", "-i", "alarm", "JARVIS", f"Timer: {label}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
