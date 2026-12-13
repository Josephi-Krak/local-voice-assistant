import os
import re
import subprocess
from jarvis.core import plugin, Ctx

# ------------------------------------------------------------------ helpers

def _kwin_run(script_path: str, plugin_name: str) -> None:
    base = ["gdbus", "call", "--session", "--dest", "org.kde.KWin",
            "--object-path", "/Scripting", "--method"]
    subprocess.run(base + ["org.kde.kwin.Scripting.loadScript", script_path, plugin_name],
                   capture_output=True)
    subprocess.run(base + ["org.kde.kwin.Scripting.start"], capture_output=True)
    subprocess.run(base + ["org.kde.kwin.Scripting.unloadScript", plugin_name],
                   capture_output=True)


def _is_running(name: str) -> bool:
    return subprocess.run(["pgrep", "-x", name], capture_output=True).returncode == 0


# ------------------------------------------------------------------ specific

@plugin(triggers=["open discord", "toggle discord", "discord", "voice chat", "open voice chat", "this card", "disc cord", "disk cord", "discard"])
def toggle_discord(text: str, ctx: Ctx) -> str:
    _kwin_run(os.path.expanduser("~/.local/bin/focus-discord.js"), "focus-discord-temp")
    if not _is_running("discord"):
        subprocess.Popen(["/usr/bin/discord"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "Discord."


@plugin(triggers=["open youtube music", "youtube music", "open yt music", "yt music"])
def toggle_ytm(text: str, ctx: Ctx) -> str:
    _kwin_run(os.path.expanduser("~/.local/bin/focus-ytm.js"), "focus-ytm-temp")
    result = subprocess.run(["wmctrl", "-lx"], capture_output=True, text=True)
    if "brave-music.youtube.com" not in result.stdout:
        subprocess.Popen(
            ["brave-browser", "--app=https://music.youtube.com"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    return "YouTube Music."


@plugin(triggers=["open youtube", "youtube"])
def open_youtube(text: str, ctx: Ctx) -> str:
    subprocess.Popen(["xdg-open", "https://youtube.com"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "Opening YouTube."


# ------------------------------------------------------------------ generic

_APP_MAP = {
    "firefox": "firefox",
    "chrome": "google-chrome-stable",
    "chromium": "chromium-browser",
    "terminal": "kitty",
    "konsole": "konsole",
    "files": "dolphin",
    "file manager": "dolphin",
    "dolphin": "dolphin",
    "spotify": "spotify",
    "steam": "steam",
    "code": "code",
    "vscode": "code",
    "obs": "obs",
    "settings": "systemsettings",
}

_OPEN_RE = re.compile(r"(?:open|launch|start)\s+(.+)", re.IGNORECASE)


@plugin(triggers=[r"(?:open|launch|start)\s+\w+"], regex=True)
def open_app(text: str, ctx: Ctx) -> str:
    m = _OPEN_RE.search(text)
    if not m:
        return "Which application, Joseph?"
    name = m.group(1).strip().lower()
    cmd = _APP_MAP.get(name)
    if not cmd:
        return f"I don't have '{name}' mapped, Joseph."
    subprocess.Popen([cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"Opening {name}."
