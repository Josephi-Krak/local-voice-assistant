import fcntl
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

MEMORY_PATH = os.path.expanduser("~/.local/share/jarvis/memory.md")
SECTIONS = ["Identity", "Environment", "Services", "Projects", "Preferences", "People", "Recent"]
MAX_TOTAL_LINES = 500
RECENT_MAX = 50
TZ = ZoneInfo("Europe/Vilnius")

_BOOTSTRAP = """\
# Identity

Name: Joseph
Default location: Vilnius, Lithuania
Timezone: Europe/Vilnius
Voice: F5-TTS local, voice cloned from reference clip at ~/.local/share/jarvis/data/voice/reference.wav. Fallback to piper en_GB-alan-medium when F5-TTS unavailable.

# Environment

OS: Nobara Linux (Fedora-based), KDE Plasma 6, Wayland
CPU: Ryzen 7 8700F (8c/16t, 5GHz)
GPU: RTX 5060 Ti, 16GB VRAM
RAM: 32GB
System drive: ADATA NVMe 1TB
Editing drive: Kingston NVMe 1TB mounted at /mnt/storage — off-limits to JARVIS
Handoff drive: Samsung T7 external at /mnt/T7 — off-limits to JARVIS
JARVIS data path: ~/.local/share/jarvis/
Notes path: ~/Notes/

# Services

A homelab exists on LAN (Proxmox host, multiple LXCs/VMs). JARVIS does not have tools to reach the homelab in this build.
Media stack runs in a VM on the homelab: Jellyfin, Sonarr, Radarr, Prowlarr, qBittorrent.
AdGuard runs on the homelab at the network level.
Tailscale provides remote LAN access.

# Projects

JARVIS V2.1: this assistant — Claude API only, no Ollama, systemd user service. Currently in build.
Video editing: DaVinci Resolve 20.3.2 on Nobara. Live edits on /mnt/storage, handoff to /mnt/T7.
Homelab: Proxmox host. Router swap planned 2026-04-29.
Editing Workflow / Edit Mode: Meta+E focus mode spec written, Phase 1 not built yet.

# Preferences

Response style: short, direct, dry. No filler openers, no emojis, no markdown.
Music: typically YTM. Discord usage frequent.
Quiet hours: 23:30 weekdays, 01:30 weekends.

# People

(Example) Other household members may share this machine on separate user
accounts and run their own JARVIS instance with their own API key. This JARVIS
does not have their preferences or memory.

# Recent

"""


def _ensure_exists() -> None:
    path = Path(MEMORY_PATH)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_BOOTSTRAP, encoding="utf-8")
        os.chmod(MEMORY_PATH, 0o600)


def load() -> str:
    _ensure_exists()
    return Path(MEMORY_PATH).read_text(encoding="utf-8")


def load_section(category: str) -> str:
    """Return just the named section (heading + content)."""
    cat_title = _normalize(category)
    content = load()
    lines = content.split("\n")
    heading = f"# {cat_title}"
    result: list[str] = []
    in_section = False
    for line in lines:
        if line.rstrip() == heading:
            in_section = True
            result.append(line)
            continue
        if in_section:
            if line.startswith("# ") and line.rstrip() != heading:
                break
            result.append(line)
    return "\n".join(result)


def append(category: str, fact: str) -> dict:
    """Append a fact to the named section. Thread-safe via flock."""
    cat_title = _normalize(category)
    if cat_title not in SECTIONS:
        return {"ok": False, "error": f"unknown category: {category}"}
    if not fact or not fact.strip():
        return {"ok": False, "error": "fact is empty"}
    if len(fact) > 280:
        return {"ok": False, "error": "fact exceeds 280 chars"}

    _ensure_exists()

    with open(MEMORY_PATH, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            content = fh.read()
            lines = content.split("\n")

            if len(lines) >= MAX_TOTAL_LINES:
                return {"ok": False, "error": "memory full — please review and prune"}

            heading = f"# {cat_title}"

            # Find section start and end
            section_start = None
            for i, line in enumerate(lines):
                if line.rstrip() == heading:
                    section_start = i
                    break

            if section_start is None:
                return {"ok": False, "error": f"section {cat_title} not found"}

            # End = start of next section heading or EOF
            section_end = len(lines)
            for i in range(section_start + 1, len(lines)):
                if lines[i].startswith("# ") and lines[i].rstrip() != heading:
                    section_end = i
                    break

            # Compose fact line
            if cat_title == "Recent":
                date_str = datetime.now(TZ).strftime("%Y-%m-%d")
                fact_line = f"{date_str}: {fact}"

                # Count entries, evict oldest if at cap
                existing = [
                    (i, l) for i, l in enumerate(lines[section_start + 1:section_end], section_start + 1)
                    if l.strip() and not l.startswith("#")
                ]
                if len(existing) >= RECENT_MAX:
                    lines.pop(existing[0][0])
                    section_end -= 1
            else:
                fact_line = fact

            # Insert just before section_end
            lines.insert(section_end, fact_line)

            fh.seek(0)
            fh.write("\n".join(lines))
            fh.truncate()

            return {"ok": True, "line": section_end, "file_size_lines": len(lines)}
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _normalize(category: str) -> str:
    return category.strip().title()
