#!/usr/bin/env python3
"""JARVIS v0.1 — terminal REPL: Ollama local default, !claude escalation, !file context injection."""
import json, os, re, sys, requests, pathlib, datetime, argparse

TIERS = {"fast": "jarvis-fast", "heavy": "jarvis-heavy", "code": "jarvis-code"}
DEFAULT_TIER = "fast"
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
CLAUDE_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_MODEL = "claude-opus-4-7"
AI_MEMORY = pathlib.Path.home() / "Notes/ai-memory"
LOG_PATH   = pathlib.Path.home() / "Notes/logs/jarvis.jsonl"

SYSTEM_SUMMARY = (
    "Joseph on Nobara (RTX 5060 Ti 16GB, 32GB RAM, Fedora 43 / KDE 6 / Wayland). "
    "FRIDAY homelab on LAN. Local LLMs: jarvis-fast/heavy/code via Ollama in podman."
)

TIER_MODEL_FILES = {
    "fast":  "qwen35-9b-fast.md",
    "heavy": "gemma4-26b-heavy.md",
    "code":  "deepseek-coder-v2.md",
}

_FALLBACK_TEMPLATE = """\
System context: {system_summary}

I'm escalating from JARVIS local tiers. Here's the situation:

Question: {open_question}

What the local tier said:
{last_local_response}

Relevant notes that may help:
{relevant_notes}

Please give a direct answer. No filler. If you need to verify a path or command, say so rather than guessing.
"""


def _strip_frontmatter(txt: str) -> str:
    return re.sub(r'^---\n.*?\n---\n', '', txt, count=1, flags=re.DOTALL)


def _load_handoff_template() -> str:
    tmpl_path = AI_MEMORY / "claude/handoff-template.md"
    if not tmpl_path.exists():
        print("[warn] handoff-template.md not found, using fallback. Run Phase 1 to fix.", file=sys.stderr)
        return _FALLBACK_TEMPLATE
    m = re.search(r'```\n(.*?)\n```', tmpl_path.read_text(), re.DOTALL)
    return m.group(1) if m else _FALLBACK_TEMPLATE


def _find_relevant_notes(query: str) -> str:
    projects = pathlib.Path.home() / "Notes/projects"
    if not projects.exists():
        return "(no obvious matches)"
    q_lower = query.lower()
    matches = [
        str(p) for p in projects.iterdir()
        if any(w and w in q_lower for w in re.split(r'[-_]', p.name.lower()))
    ]
    return ", ".join(matches) if matches else "(no obvious matches)"


def load_memory(tier: str) -> str:
    parts = []
    for f in sorted((AI_MEMORY / "00-core").glob("*.md")):
        parts.append(f"# {f.stem}\n\n{_strip_frontmatter(f.read_text())}")
    model_file = TIER_MODEL_FILES.get(tier)
    if model_file:
        p = AI_MEMORY / "models" / model_file
        if p.exists():
            parts.append(f"# {p.stem}\n\n{_strip_frontmatter(p.read_text())}")
    return "\n\n---\n\n".join(parts)


def log_turn(model: str, prompt: str, response: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        entry = json.dumps({"ts": datetime.datetime.now().isoformat(),
                            "model": model, "prompt": prompt, "response": response})
        with LOG_PATH.open("a") as f:
            f.write(entry + "\n")
    except Exception as e:
        print(f"[warn] log failed: {e}", file=sys.stderr)


def ask_ollama(prompt: str, tier: str = DEFAULT_TIER) -> str:
    model = TIERS[tier]
    chunks: list[str] = []
    with requests.post(OLLAMA_URL, json={"model": model, "prompt": prompt, "stream": True, "think": False},
                       stream=True, timeout=120) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            chunk = json.loads(line)
            text = chunk.get("response", "")
            print(text, end="", flush=True)
            chunks.append(text)
            if chunk.get("done"):
                break
    print()
    response = "".join(chunks)
    log_turn(model, prompt, response)
    return response


def ask_claude(prompt: str, *, last_local: str = "(no previous local turn)") -> None:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("[error] ANTHROPIC_API_KEY not set", file=sys.stderr)
        return
    system = _load_handoff_template().format(
        system_summary=SYSTEM_SUMMARY,
        open_question=prompt,
        last_local_response=last_local,
        relevant_notes=_find_relevant_notes(prompt),
    )
    r = requests.post(
        CLAUDE_URL,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": CLAUDE_MODEL, "max_tokens": 1024, "system": system,
              "messages": [{"role": "user", "content": prompt}]},
        timeout=120,
    )
    r.raise_for_status()
    response = ""
    for block in r.json().get("content", []):
        if block.get("type") == "text":
            print(block["text"])
            response += block["text"]
    log_turn(CLAUDE_MODEL, prompt, response)


def repl() -> None:
    print("jarvis v0.1  —  Ctrl+D or !quit  |  !heavy/!code <q>  |  !claude <q>  |  !file <path> <q>  |  !memory  |  !reload-memory")
    current_tier = DEFAULT_TIER
    last_response = "(no previous local turn)"

    while True:
        try:
            line = input("jarvis> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line or line == "!quit":
            return

        if line.startswith("!heavy "):
            last_response = ask_ollama(line.removeprefix("!heavy ").strip(), tier="heavy")
        elif line.startswith("!code "):
            last_response = ask_ollama(line.removeprefix("!code ").strip(), tier="code")
        elif line == "!memory":
            print(load_memory(current_tier))
        elif line == "!reload-memory":
            print("Modelfile-baked memory only updates on rebuild. Run:\n  ~/scripts/jarvis-modelfiles/build.sh")
        elif line.startswith("!claude "):
            ask_claude(line.removeprefix("!claude ").strip(), last_local=last_response)
        elif line.startswith("!file "):
            parts = line.split(' ', 2)
            if len(parts) != 3:
                print("[error] usage: !file <path> <question>", file=sys.stderr)
                continue
            path, question = parts[1], parts[2]
            try:
                with open(path) as f:
                    file_content = f.read()
                prompt = f"--- FILE: {path} ---\n{file_content}\n--- END FILE ---\n{question}"
                last_response = ask_ollama(prompt, tier=current_tier)
            except FileNotFoundError:
                print(f"[error] File not found: {path}", file=sys.stderr)
        else:
            last_response = ask_ollama(line, tier=current_tier)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="JARVIS v0.1 local LLM REPL")
    parser.add_argument("--once", help="one-shot query, print response, exit")
    parser.add_argument("--tier", choices=list(TIERS), default=DEFAULT_TIER)
    args = parser.parse_args()
    if args.once:
        ask_ollama(args.once, tier=args.tier)
    else:
        repl()
