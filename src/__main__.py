"""
JARVIS V2.1 — main entry point.
Hot window state machine: IDLE → LISTENING → HOT (follow-up) → IDLE.
"""

import logging
import os
import re
import signal
import sys
import threading
import time

from . import config as cfg_mod
from . import duck
from . import notify as notify_mod
from . import voice as voice_mod
from . import wake as wake_mod
from . import audit
from .brain import Brain
from .cost import CostTracker
from .history import ConversationHistory
from .timer_watcher import TimerWatcher
from .tts import TTSLayer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
log = logging.getLogger("jarvis")

_END_PHRASES = re.compile(
    r"\b(that'?s?\s+all|thanks|thank\s+you|done|stop\s+listening|we'?re\s+good|jarvis\s+off|goodbye|bye)\b",
    re.IGNORECASE,
)

_AMBIENT_IGNORE = re.compile(
    r"^(yeah|yes|no|okay|ok|hmm+|uh+|um+|oh|ah|right|sure|cool|nice)\.?$",
    re.IGNORECASE,
)


def _read_api_key(secrets) -> str:
    key = secrets.get("anthropic_key") or os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        log.error("No Anthropic API key found. Set anthropic_key in ~/.config/jarvis/secrets")
        sys.exit(1)
    return key


def main() -> None:
    cfg, secrets = cfg_mod.load()
    api_key = _read_api_key(secrets)

    # Eager-load STT model
    print("[jarvis] loading STT model...")
    voice = voice_mod.VoiceLayer(cfg)
    voice.load()
    print("[jarvis] STT ready.")

    # Load TTS
    print("[jarvis] loading TTS...")
    tts = TTSLayer(cfg)
    tts.load()
    if tts.enabled:
        print("[jarvis] TTS ready.")
    else:
        print("[jarvis] WARNING: no TTS engine loaded. Responses will be silent.")

    # V2.1 brain infrastructure
    cost_tracker = CostTracker(
        warn_usd=cfg.cost.warn_usd,
        stop_usd=cfg.cost.stop_usd,
    )
    history = ConversationHistory()
    brain = Brain(api_key=api_key, cost_tracker=cost_tracker, history=history)

    # Timer watcher (background)
    timer_watcher = TimerWatcher()
    timer_watcher.start()

    # Wake trigger → event
    wake_event = threading.Event()
    wake_source: list[str] = ["?"]

    def on_wake(source: str) -> None:
        if wake_event.is_set():
            return
        wake_source[0] = source
        wake_event.set()

    wake = wake_mod.WakeLayer(cfg, on_wake)
    wake.start()

    def shutdown(sig, frame) -> None:
        print("\n[jarvis] shutting down.")
        timer_watcher.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    print("JARVIS V2.1 up — three triggers armed.", flush=True)
    print("  clap twice  |  say 'Hey Jarvis'  |  Alt+Space", flush=True)
    print(flush=True)

    while True:
        # ---------------------------------------------------------------- IDLE
        if not wake_event.wait(timeout=1.0):
            continue
        wake_event.clear()
        source = wake_source[0]

        audit.log("wake", {"trigger": _map_source(source)})
        duck.on_wake()

        # ---------------------------------------------------------- LISTENING (first turn)
        response_text, close_window = _listen_and_respond(
            voice, tts, brain, cost_tracker, cfg, wake, source, history
        )

        if close_window or response_text is None:
            duck.on_close()
            wake.unsuspend()
            print()
            continue

        # ------------------------------------------------------------ HOT WINDOW
        _run_hot_window(voice, tts, brain, cost_tracker, cfg, wake)

        duck.on_close()
        wake.unsuspend()
        print()


def _listen_and_respond(
    voice, tts, brain, cost_tracker, cfg, wake, source, history
) -> tuple[str | None, bool]:
    """
    Record one utterance, send to brain, speak response.
    Returns (response_text, close_hot_window).
    response_text is None if nothing was heard.
    Speaks a cost warning TTS if the $2 daily threshold was just crossed.
    """
    wake.suspend()
    notify_mod.listening(source)
    time.sleep(0.25)

    stt_start = time.monotonic()
    text = ""
    try:
        audio = voice.record()
        text = voice.transcribe(audio)
    except Exception as e:
        log.error("STT error: %s", e)
        audit.log("error", {"where": "stt", "message": str(e), "recoverable": True})

    if text:
        stt_dur = int((time.monotonic() - stt_start) * 1000)
        audit.log("stt", {"transcript": text, "confidence": 0.0, "duration_ms": stt_dur})
        print(f"[heard]: {text}")
    else:
        print("[heard]: (nothing clear)")
        return None, False

    # Check for stop cost limit
    if cost_tracker.is_stopped():
        response = "I've hit today's budget. Local tools still work — try again tomorrow."
        _speak_and_audit(tts, response)
        return response, True

    # Send to brain
    try:
        response, close_window, cost_warn = brain.process(text)
    except Exception as e:
        log.exception("brain.process error")
        audit.log("error", {"where": "brain", "message": str(e), "recoverable": True})
        response = "Something went wrong. Try again."
        close_window = False
        cost_warn = False

    if response:
        print(f"[jarvis]: {response}")
        _speak_and_audit(tts, response)

    if cost_warn:
        tts.speak("Heads up — approaching today's API budget.")

    return response, close_window


def _run_hot_window(voice, tts, brain, cost_tracker, cfg, wake) -> None:
    """
    Stay hot for up to cfg.hot_window.max_s, listening for follow-ups.
    Closes on: end phrase, silence timeout, max time, two consecutive misses.
    """
    timeout_s = cfg.hot_window.timeout_s
    max_s = cfg.hot_window.max_s
    clip_s = cfg.hot_window.clip_s

    hot_start = time.monotonic()
    last_heard = time.monotonic()
    miss_count = 0
    close_reason = "silence"

    print(f"[hot window open — {timeout_s:.0f}s follow-up]")

    while True:
        elapsed = time.monotonic() - hot_start

        if elapsed >= max_s:
            close_reason = "max"
            break

        since_last = time.monotonic() - last_heard
        if since_last >= timeout_s:
            close_reason = "silence"
            break

        # Record a short clip, check for speech
        try:
            audio = voice.record(duration=clip_s)
            text = voice.transcribe(audio)
        except Exception as e:
            log.debug("hot window STT error: %s", e)
            text = ""

        if not text:
            miss_count += 1
            if cfg.hot_window.two_miss_close and miss_count >= 2:
                close_reason = "two_misses"
                break
            continue

        miss_count = 0
        last_heard = time.monotonic()
        print(f"[hot heard]: {text}")

        # Host-side end phrase check (redundant to Claude's cancel_hot_window)
        if _END_PHRASES.search(text):
            _speak_and_audit(tts, "Right.")
            audit.log("hot_window_close", {"reason": "phrase"})
            return

        # Ignore obvious ambient noise
        stripped = text.strip().rstrip(".,!?")
        if _AMBIENT_IGNORE.match(stripped):
            miss_count += 1
            continue

        if cost_tracker.is_stopped():
            _speak_and_audit(tts, "I've hit today's budget.")
            break

        try:
            response, close_window, cost_warn = brain.process(text)
        except Exception as e:
            log.exception("hot window brain error")
            audit.log("error", {"where": "brain_hot", "message": str(e), "recoverable": True})
            response = "Something went wrong."
            close_window = False
            cost_warn = False

        if response:
            print(f"[jarvis]: {response}")
            _speak_and_audit(tts, response)

        if cost_warn:
            tts.speak("Heads up — approaching today's API budget.")

        if close_window:
            audit.log("hot_window_close", {"reason": "phrase"})
            return

        # Reset miss count after a successful exchange
        miss_count = 0

    print(f"[hot window closed: {close_reason}]")
    audit.log("hot_window_close", {"reason": close_reason})


def _speak_and_audit(tts, text: str) -> None:
    tts_start = time.monotonic()
    tts.speak(text)
    tts_dur = int((time.monotonic() - tts_start) * 1000)
    audit.log("tts", {
        "engine": "f5tts" if tts._f5 is not None else "piper",
        "text_length": len(text),
        "duration_ms": tts_dur,
    })


def _map_source(source: str) -> str:
    return {"word": "wake_word", "clap": "clap", "hotkey": "hotkey"}.get(source, source)


if __name__ == "__main__":
    main()
