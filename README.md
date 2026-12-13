# Local voice assistant for Linux

A personal, voice-driven desktop assistant for a single Linux workstation. Wake
word → speech-to-text → a Claude-backed "brain" with a small set of safe tools →
local text-to-speech. Runs as a `systemd --user` service. The code package is
still called `jarvis`, its original working name.

> **Disclaimer:** Personal hobby project, built largely with Claude Code, shared
> for ideas — not as a turnkey product. It's wired to one specific machine
> (KDE Plasma 6 / Wayland, PipeWire, Fedora-family), so **it will not run
> as-is on your setup**. Expect to edit paths, swap the window-focus scripts,
> and adjust audio sources. MIT licensed; works on my machine, YMMV. Replies go
> through an API so they're not instant.

## What's here

- `src/` — the assistant package (`python -m jarvis`):
  - `voice.py` / `wake.py` / `tts.py` — audio in/out, wake word, STT, TTS
  - `brain.py` / `claude.py` / `history.py` — the Claude API loop + conversation state
  - `tools.py` / `plugins/` — the safe, narrowly-scoped tools (timers, memory,
    media control, app launching). No shell execution, no arbitrary file writes.
  - `memory.py` — a plain-markdown long-term memory file
  - `config.py` — dataclass-based config with YAML overrides
- `scripts/` — older standalone REPL prototypes (v0.1 / v0.2) kept for reference
- `systemd/` — the user service units

## Setup (rough outline)

1. `python -m venv .venv && .venv/bin/pip install -e .`
2. Copy `secrets.example` → `~/.config/jarvis/secrets` (chmod 600), add your
   Anthropic key (and Jellyfin key if you use media control).
3. Copy `config.example.yaml` → `~/.local/share/jarvis/config.yaml` and edit it
   for your machine — especially `jellyfin.base_url`, `cost.timezone`, and the
   TTS voice paths.
4. The Discord / YouTube-Music shortcuts call KWin focus scripts at
   `~/.local/bin/focus-{discord,ytm}.js`. Those are not included — supply your
   own or remove the `apps` plugin.
5. `systemctl --user enable --now jarvis` (see `systemd/jarvis.service`).

## Safety notes

- Secrets live in an external file (`~/.config/jarvis/secrets`), never in the
  repo. `config.yaml` and `memory.md` are gitignored — only the `*.example`
  versions are tracked.
- Tools are read-only or narrowly-scoped writes (memory, timers). There is no
  shell-exec tool by design.
