"""
JARVIS V2.1 — Media ducking on wake.
Pauses or ducks media when JARVIS activates, restores on hot window close.
"""

import logging
import subprocess
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

# Players that should be paused (music/video)
_PAUSE_PLAYERS = {"spotify", "brave", "chromium", "firefox", "mpv", "vlc", "rhythmbox"}
# Players that should be ducked to 30% (calls/communication)
_DUCK_PLAYERS = {"discord", "zoom", "teams", "slack"}
# Players that should be left alone (games)
_IGNORE_PLAYERS = {"steam", "gamescope"}

_DUCK_VOLUME = "30%"
_RESTORE_DELAY_S = 0.3


@dataclass
class _DuckState:
    paused_players: list[str] = field(default_factory=list)
    ducked: bool = False
    pre_duck_volume: str | None = None


_state = _DuckState()


def on_wake() -> None:
    """Called when JARVIS wakes. Pauses or ducks active media."""
    global _state
    _state = _DuckState()

    try:
        active = _get_active_players()
        for player in active:
            player_lower = player.lower()
            classification = _classify_player(player_lower)

            if classification == "pause":
                try:
                    r = subprocess.run(["playerctl", "-p", player, "status"],
                                       capture_output=True, text=True, timeout=2)
                    if r.stdout.strip() == "Playing":
                        subprocess.run(["playerctl", "-p", player, "pause"],
                                       capture_output=True, timeout=2)
                        _state.paused_players.append(player)
                        log.debug("paused player: %s", player)
                except Exception as e:
                    log.debug("could not pause %s: %s", player, e)

            elif classification == "duck":
                _duck_volume()

    except Exception as e:
        log.debug("duck.on_wake error: %s", e)


def on_close() -> None:
    """Called when hot window closes. Restores media."""
    import time
    time.sleep(_RESTORE_DELAY_S)

    try:
        for player in _state.paused_players:
            try:
                subprocess.run(["playerctl", "-p", player, "play"],
                               capture_output=True, timeout=2)
                log.debug("resumed player: %s", player)
            except Exception as e:
                log.debug("could not resume %s: %s", player, e)

        if _state.ducked:
            _restore_volume()

    except Exception as e:
        log.debug("duck.on_close error: %s", e)


# ------------------------------------------------------------------ helpers

def _get_active_players() -> list[str]:
    try:
        r = subprocess.run(["playerctl", "-l"], capture_output=True, text=True, timeout=2)
        return [p.strip() for p in r.stdout.strip().split("\n") if p.strip()]
    except Exception:
        return []


def _classify_player(name: str) -> str:
    for p in _IGNORE_PLAYERS:
        if p in name:
            return "ignore"
    for p in _DUCK_PLAYERS:
        if p in name:
            return "duck"
    for p in _PAUSE_PLAYERS:
        if p in name:
            return "pause"
    return "duck"  # unknown: duck at 50%


def _duck_volume() -> None:
    try:
        r = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
                           capture_output=True, text=True, timeout=2)
        _state.pre_duck_volume = r.stdout.strip()
        subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", _DUCK_VOLUME],
                       capture_output=True, timeout=2)
        _state.ducked = True
        log.debug("volume ducked to %s", _DUCK_VOLUME)
    except Exception as e:
        log.debug("duck volume failed: %s", e)


def _restore_volume() -> None:
    try:
        if _state.pre_duck_volume and "MUTED" not in _state.pre_duck_volume:
            # Extract the numeric value, e.g. "Volume: 1.00" → "1.00"
            parts = _state.pre_duck_volume.split()
            vol = parts[-1] if parts else "1.00"
            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", vol],
                           capture_output=True, timeout=2)
            log.debug("volume restored to %s", vol)
        _state.ducked = False
    except Exception as e:
        log.debug("restore volume failed: %s", e)
