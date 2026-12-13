import threading
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class JARVISState:
    current_activity: str = "Default"
    focus_active: bool = False
    focus_ends_at: Optional[float] = None   # monotonic timestamp
    last_command: Optional[str] = None
    last_intent: Optional[str] = None


_state = JARVISState()


def get() -> JARVISState:
    return _state


# --- speaking gate -------------------------------------------------------
# Set while TTS is playing so the wake detector won't trigger on JARVIS's own
# voice. Belt-and-suspenders alongside wake.suspend() during conversations.
_speaking = threading.Event()


def set_speaking(val: bool) -> None:
    if val:
        _speaking.set()
    else:
        _speaking.clear()


def is_speaking() -> bool:
    return _speaking.is_set()
