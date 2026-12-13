import subprocess
from jarvis.core import plugin, Ctx


@plugin(triggers=["next track", "skip track", "next song", "next", "skip"])
def next_track(text: str, ctx: Ctx) -> str:
    subprocess.run(["playerctl", "next"], capture_output=True)
    return "Next track."


@plugin(triggers=["previous track", "previous song", "last track", "previous", "prev", "go back"])
def prev_track(text: str, ctx: Ctx) -> str:
    subprocess.run(["playerctl", "previous"], capture_output=True)
    return "Previous track."


@plugin(triggers=["pause music", "stop music", "stop playing", "pause"])
def pause_track(text: str, ctx: Ctx) -> str:
    subprocess.run(["playerctl", "pause"], capture_output=True)
    return "Paused."


@plugin(triggers=["play music", "resume music", "resume", "unpause"])
def play_track(text: str, ctx: Ctx) -> str:
    subprocess.run(["playerctl", "play"], capture_output=True)
    return "Playing."


@plugin(triggers=["volume up", "turn it up", "louder"])
def volume_up(text: str, ctx: Ctx) -> str:
    subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%+"], capture_output=True)
    return "Volume up."


@plugin(triggers=["volume down", "turn it down", "quieter", "lower volume"])
def volume_down(text: str, ctx: Ctx) -> str:
    subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"], capture_output=True)
    return "Volume down."


@plugin(triggers=["mute", "unmute", "toggle mute"])
def mute_toggle(text: str, ctx: Ctx) -> str:
    subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], capture_output=True)
    return "Muted."
