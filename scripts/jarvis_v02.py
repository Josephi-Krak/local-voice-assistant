#!/usr/bin/env python3
"""JARVIS v0.2 — terminal REPL: /api/chat rolling history, tool use, time injection."""
import json, os, re, sys, requests, pathlib, datetime, argparse, zoneinfo, subprocess

TIERS = {"fast": "jarvis-fast", "heavy": "jarvis-heavy", "code": "jarvis-code",
         "super": "Qwen3.6-35B-A3B"}
TIER_CTX = {"fast": 131072, "heavy": 131072, "code": 65536, "super": 128000}
DEFAULT_TIER = "fast"
OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
LLAMA_SUPER_URL = "http://127.0.0.1:8080/v1/chat/completions"
CLAUDE_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_MODEL = "claude-opus-4-7"
AI_MEMORY = pathlib.Path.home() / "Notes/ai-memory"
LOG_PATH   = pathlib.Path.home() / "Notes/logs/jarvis.jsonl"

TZ = zoneinfo.ZoneInfo("Europe/Vilnius")
HISTORY_MAX   = 20
SNIPPET_TURNS = 3

SYSTEM_SUMMARY = (
    "Joseph on Nobara (RTX 5060 Ti 16GB, 32GB RAM, Fedora 43 / KDE 6 / Wayland). "
    "FRIDAY homelab on LAN. Local LLMs: jarvis-fast/heavy/code via Ollama in podman."
)

TIER_MODEL_FILES = {
    "fast":  "qwen35-9b-fast.md",
    "heavy": "gemma4-26b-heavy.md",
    "code":  "deepseek-coder-v2.md",
    "super": "qwen36-35b-super.md",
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

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file from disk. Returns first 200 lines.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or ~ path to file"}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write or append content to a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path":    {"type": "string"},
                    "content": {"type": "string"},
                    "mode":    {"type": "string", "enum": ["write", "append"], "default": "write"}
                },
                "required": ["path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a shell command and return stdout+stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"}
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search the web via DuckDuckGo. Returns top 3 snippets.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"}
                },
                "required": ["query"]
            }
        }
    },
]

_SHELL_DENY = ["rm -rf", "sudo", " dd ", "mkfs", "> /dev/", "curl | bash", "bash -c"]

_DDGS_AVAILABLE = False
_DEBUG = False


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
    core = AI_MEMORY / "00-core"
    if core.exists():
        for f in sorted(core.glob("*.md")):
            parts.append(f"# {f.stem}\n\n{_strip_frontmatter(f.read_text())}")
    model_file = TIER_MODEL_FILES.get(tier)
    if model_file:
        p = AI_MEMORY / "models" / model_file
        if p.exists():
            parts.append(f"# {p.stem}\n\n{_strip_frontmatter(p.read_text())}")
    return "\n\n---\n\n".join(parts)


def build_system_prompt() -> str:
    now = datetime.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z (%A)")
    memory = load_memory(DEFAULT_TIER)
    base = f"Current time: {now} — Europe/Vilnius\n\n{SYSTEM_SUMMARY}"
    if memory:
        base += f"\n\n{memory}"
    base += (
        "\n\nEnd every response with one line: "
        "`CONFIDENCE: HIGH` (direct knowledge), `MEDIUM` (general principles), or `LOW` (guessing). This line is MANDATORY — never omit it."
        "\n\nIMPORTANT: When a task requires reading a file, running a command, writing a file, or "
        "searching the web — you MUST use the provided tools. Never describe tool use in prose. "
        "Never say 'I will create a file' — call write_file instead. "
        "Never say 'I will run' — call run_shell instead."
    )
    return base


def build_system_prompt_for(tier: str) -> str:
    """Per-tier system prompt — same shape as build_system_prompt() but
    loads the memory file for the specified tier instead of DEFAULT_TIER."""
    now = datetime.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z (%A)")
    memory = load_memory(tier)
    base = f"Current time: {now} — Europe/Vilnius\n\n{SYSTEM_SUMMARY}"
    if memory:
        base += f"\n\n{memory}"
    base += (
        "\n\nEnd every response with one line: "
        "`CONFIDENCE: HIGH` (direct knowledge), `MEDIUM` (general principles), "
        "or `LOW` (guessing). This line is MANDATORY — never omit it."
        "\n\nIMPORTANT: When a task requires reading a file, running a command, "
        "writing a file, or searching the web — you MUST use the provided tools. "
        "Never describe tool use in prose. Never say 'I will create a file' — "
        "call write_file instead. Never say 'I will run' — call run_shell instead."
    )
    return base


def build_casual_system_prompt() -> str:
    now = datetime.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z (%A)")
    casual_core = ["01-identity.md", "02-system.md", "03-stack-facts.md", "04-naming.md"]
    parts = []
    core = AI_MEMORY / "00-core"
    for fname in casual_core:
        p = core / fname
        if p.exists():
            parts.append(f"# {p.stem}\n\n{_strip_frontmatter(p.read_text())}")
    persona = AI_MEMORY / "models" / "jarvis-casual.md"
    if persona.exists():
        parts.append(f"# {persona.stem}\n\n{_strip_frontmatter(persona.read_text())}")
    memory = "\n\n---\n\n".join(parts)
    base = f"Current time: {now} — Europe/Vilnius\n\n{SYSTEM_SUMMARY}"
    if memory:
        base += f"\n\n{memory}"
    return base


def retrieve_context(query: str, top_k: int = 3) -> str:
    try:
        import chromadb
        db = pathlib.Path.home() / ".local/share/jarvis/chroma"
        if not db.exists():
            return ""
        client = chromadb.PersistentClient(path=str(db))
        col = client.get_or_create_collection("notes")
        r = requests.post("http://127.0.0.1:11434/api/embeddings",
            json={"model": "embeddinggemma:300m", "prompt": query},
            timeout=30)
        r.raise_for_status()
        q_embed = r.json()["embedding"]
        results = col.query(query_embeddings=[q_embed], n_results=top_k)
        chunks  = results["documents"][0]
        sources = [m["source"] for m in results["metadatas"][0]]
        out = []
        for chunk, src in zip(chunks, sources):
            out.append(f"[{pathlib.Path(src).name}]\n{chunk}")
        return "\n\n---\n\n".join(out)
    except Exception as e:
        print(f"[warn] RAG retrieve failed: {e}", file=sys.stderr)
        return ""


def log_turn(model: str, prompt: str, response: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        entry = json.dumps({"ts": datetime.datetime.now().isoformat(),
                            "model": model, "prompt": prompt, "response": response})
        with LOG_PATH.open("a") as f:
            f.write(entry + "\n")
    except Exception as e:
        print(f"[warn] log failed: {e}", file=sys.stderr)


def _build_messages(history: list[dict], system: str) -> list[dict]:
    return [{"role": "system", "content": system}] + history


def _context_snippet(history: list[dict], turns: int = SNIPPET_TURNS) -> list[dict]:
    return history[-(turns * 2):]


def ask_ollama_chat(messages: list[dict], tier: str = DEFAULT_TIER,
                    tools: list[dict] | None = None) -> tuple[str, list[dict]]:
    try:
        model = TIERS[tier]
        payload = {"model": model, "messages": messages, "stream": True, "think": False,
                   "options": {"num_ctx": TIER_CTX[tier]}}
        if tools:
            payload["tools"] = tools
        chunks: list[str] = []
        tool_calls: list[dict] = []
        print("\033[2m▸ thinking...\033[0m", end="", flush=True)
        first_text = True
        timeout = 300 if tier == "code" else 120
        with requests.post(OLLAMA_CHAT_URL, json=payload, stream=True, timeout=timeout) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                msg = chunk.get("message", {})
                text = msg.get("content", "")
                if text:
                    if first_text:
                        print(f"\r\033[K\033[36m▸\033[0m ", end="", flush=True)
                        first_text = False
                    print(text, end="", flush=True)
                    chunks.append(text)
                if msg.get("tool_calls"):
                    tool_calls = msg["tool_calls"]
                if chunk.get("done"):
                    if first_text:
                        print("\r\033[K", end="", flush=True)
                    if _DEBUG:
                        print(f"\n[DEBUG done chunk]:\n{json.dumps(chunk, indent=2)}\n", file=sys.stderr)
                    break
        print()
        if chunks:
            print("\033[2m" + "─" * 50 + "\033[0m")
        return "".join(chunks), tool_calls
    except requests.exceptions.RequestException as e:
        print(f"\n[error] ollama: {e}", file=sys.stderr)
        return f"[error] {e}", []


def ask_llama_super(messages: list[dict],
                    tools: list[dict] | None = None) -> tuple[str, list[dict]]:
    """OpenAI-compatible streaming client for llama-server (TurboQuant fork)
    at LLAMA_SUPER_URL. Returns (text, tool_calls) — same shape as
    ask_ollama_chat() so run_with_tools() can switch on tier."""
    try:
        payload = {"model": "qwen3.6-35b-a3b", "messages": messages,
                   "stream": True, "max_tokens": 8192}
        if tools:
            payload["tools"] = tools
        chunks: list[str] = []
        # Accumulate streaming tool call fragments by index
        tc_accum: dict[int, dict] = {}
        print("\033[2m▸ super thinking...\033[0m", end="", flush=True)
        first_text = True
        with requests.post(LLAMA_SUPER_URL, json=payload, stream=True, timeout=300) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line or not line.startswith(b"data: "):
                    continue
                data = line[6:]
                if data == b"[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                delta = chunk["choices"][0].get("delta", {})
                text = delta.get("content") or ""
                if text:
                    if first_text:
                        print(f"\r\033[K\033[35m▸\033[0m ", end="", flush=True)
                        first_text = False
                    print(text, end="", flush=True)
                    chunks.append(text)
                for tc_frag in delta.get("tool_calls") or []:
                    idx = tc_frag.get("index", 0)
                    if idx not in tc_accum:
                        tc_accum[idx] = {"id": "", "type": "function",
                                         "function": {"name": "", "arguments": ""}}
                    if tc_frag.get("id"):
                        tc_accum[idx]["id"] = tc_frag["id"]
                    fn = tc_frag.get("function", {})
                    if fn.get("name"):
                        tc_accum[idx]["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        tc_accum[idx]["function"]["arguments"] += fn["arguments"]
                if _DEBUG and chunk["choices"][0].get("finish_reason"):
                    print(f"\n[DEBUG super final chunk]:\n{json.dumps(chunk, indent=2)}\n",
                          file=sys.stderr)
        print()
        if chunks:
            print("\033[2m" + "─" * 50 + "\033[0m")
        tool_calls = [tc_accum[i] for i in sorted(tc_accum)]
        return "".join(chunks), tool_calls
    except requests.exceptions.RequestException as e:
        print(f"\n[error] llama-super: {e}", file=sys.stderr)
        return f"[error] {e}", []


def _confirm(prompt: str) -> bool:
    import select as _select
    print(prompt + " [y/N] ", end="", flush=True)
    ready, _, _ = _select.select([sys.stdin], [], [], 30)
    if not ready:
        print("(timeout → N)")
        return False
    return sys.stdin.readline().strip().lower() == "y"


def execute_tool(name: str, args: dict) -> str:
    if name == "read_file":
        path = pathlib.Path(args["path"]).expanduser()
        try:
            lines = path.read_text().splitlines()
            out = "\n".join(lines[:200])
            if len(lines) > 200:
                out += f"\n\n[truncated — file has {len(lines)} lines total, showing first 200]"
            return out
        except Exception as e:
            return f"[error] {e}"

    if name == "write_file":
        path = pathlib.Path(args["path"]).expanduser()
        content = args["content"]
        mode = args.get("mode", "write")
        action = "append to" if mode == "append" else "write"
        byte_count = len(content.encode())
        if not _confirm(f"[tool] write_file: {action} {path} ({byte_count} bytes)"):
            return "[cancelled by user]"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fmode = "a" if mode == "append" else "w"
            with path.open(fmode) as f:
                f.write(content)
            return f"[ok] wrote {byte_count} bytes to {path}"
        except Exception as e:
            return f"[error] {e}"

    if name == "run_shell":
        cmd = args["command"]
        for bad in _SHELL_DENY:
            if bad in cmd:
                return f"[denied] command matches deny-list pattern: {bad!r}"
        if not _confirm(f"[tool] run_shell: `{cmd}`"):
            return "[cancelled by user]"
        try:
            result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
            out = (result.stdout + result.stderr).strip()
            return out[:3000] if out else "[no output]"
        except subprocess.TimeoutExpired:
            return "[error] command timed out after 30s"
        except Exception as e:
            return f"[error] {e}"

    if name == "search_web":
        return "[not implemented yet]"

    return f"[error] unknown tool: {name}"


def _stop_super() -> None:
    subprocess.run(["systemctl", "--user", "stop", "jarvis-super.service"],
                   capture_output=True)

def _start_super() -> bool:
    import time as _t
    subprocess.run(["systemctl", "--user", "start", "jarvis-super.service"],
                   capture_output=True)
    deadline = _t.monotonic() + 90
    while _t.monotonic() < deadline:
        try:
            r = requests.post(
                LLAMA_SUPER_URL,
                json={"model": "qwen3.6-35b-a3b",
                      "messages": [{"role": "user", "content": "hi"}],
                      "max_tokens": 1, "stream": False},
                timeout=3,
            )
            if r.status_code == 200:
                return True
            if r.status_code != 503:
                print(f"[warn] super unexpected status {r.status_code}", file=sys.stderr)
        except requests.exceptions.RequestException:
            pass
        _t.sleep(2)
    print("[error] super did not become ready in 90s", file=sys.stderr)
    return False

def run_with_tools(messages: list[dict], tier: str, depth: int = 0) -> str:
    if depth >= 5:
        return "[tool loop limit reached]"
    if tier == "super":
        text, tool_calls = ask_llama_super(messages, tools=TOOLS)
    else:
        text, tool_calls = ask_ollama_chat(messages, tier, tools=TOOLS)
    if not tool_calls:
        return text
    messages.append({"role": "assistant", "content": text, "tool_calls": tool_calls})
    for tc in tool_calls:
        fn   = tc["function"]["name"]
        args = tc["function"].get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError as e:
                print(f"[warn] tool {fn} got malformed args: {args!r} ({e})", file=sys.stderr)
                messages.append({"role": "tool",
                                  "content": f"[error] malformed arguments: {e}",
                                  "tool_call_id": tc.get("id", fn)})
                continue
        result = execute_tool(fn, args)
        messages.append({"role": "tool", "content": result,
                          "tool_call_id": tc.get("id", fn)})
    return run_with_tools(messages, tier, depth + 1)


# TODO v0.3: pass history (last N turns) + tools to Claude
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
    try:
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
    except requests.exceptions.HTTPError as e:
        body = (e.response.text or "")[:200] if e.response is not None else ""
        print(f"[error] claude {e.response.status_code if e.response else '?'}: {body}",
              file=sys.stderr)
    except requests.exceptions.RequestException as e:
        print(f"[error] claude network: {e}", file=sys.stderr)


def _confidence_hint(response_text: str) -> None:
    last_line = response_text.strip().splitlines()[-1] if response_text.strip() else ""
    if "CONFIDENCE: LOW" in last_line or "CONFIDENCE: MEDIUM" in last_line:
        print("\033[2m[hint: escalate? !heavy  or  !claude]\033[0m")


def _read_multiline(label: str) -> str:
    print(f"[{label} multiline — paste prompt, blank line to send]")
    lines = []
    while True:
        try:
            l = input("... ")
        except EOFError:
            break
        if l == "":
            break
        lines.append(l)
    return "\n".join(lines)


def repl() -> None:
    global _DDGS_AVAILABLE
    try:
        from duckduckgo_search import DDGS  # noqa: F401
        _DDGS_AVAILABLE = True
    except ImportError:
        _DDGS_AVAILABLE = False
        print("[warn] duckduckgo-search not installed — web search tool disabled", file=sys.stderr)

    print("jarvis v0.2  —  Ctrl+D / !quit | !heavy/!code/!super <q> | !claude <q> | !file <path> <q>")
    print("               !clear | !history | !tools | !memory | !index | !casual")

    history: list[dict] = []
    casual_mode = False
    system_prompt = build_system_prompt()
    last_response = "(no previous local turn)"

    while True:
        try:
            prompt_str = "jarvis (casual)> " if casual_mode else "jarvis> "
            line = input(prompt_str).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line or line == "!quit":
            return

        if line.startswith("!heavy ") or line == "!heavy":
            q = line.removeprefix("!heavy ").strip() if line != "!heavy" else _read_multiline("heavy")
            _stop_super()
            snippet = _context_snippet(history)
            specialist_msgs = [{"role": "system", "content": system_prompt}] + snippet + \
                              [{"role": "user", "content": q}]
            response_text = run_with_tools(specialist_msgs, tier="heavy")
            history.append({"role": "user",      "content": f"[heavy] {q}"})
            history.append({"role": "assistant", "content": response_text})
            if len(history) > HISTORY_MAX:
                history = history[-HISTORY_MAX:]
            last_response = response_text
            log_turn(TIERS["heavy"], q, response_text)
            _confidence_hint(response_text)

        elif line.startswith("!code ") or line == "!code":
            q = line.removeprefix("!code ").strip() if line != "!code" else _read_multiline("code")
            _stop_super()
            snippet = _context_snippet(history)
            specialist_msgs = [{"role": "system", "content": system_prompt}] + snippet + \
                              [{"role": "user", "content": q}]
            response_text = run_with_tools(specialist_msgs, tier="code")
            history.append({"role": "user",      "content": f"[code] {q}"})
            history.append({"role": "assistant", "content": response_text})
            if len(history) > HISTORY_MAX:
                history = history[-HISTORY_MAX:]
            last_response = response_text
            log_turn(TIERS["code"], q, response_text)
            _confidence_hint(response_text)

        elif line.startswith("!super ") or line == "!super":
            q = line.removeprefix("!super ").strip() if line != "!super" else _read_multiline("super")
            subprocess.run(["podman", "exec", "jarvis-llm", "ollama", "stop",
                            "jarvis-heavy"], capture_output=True)
            subprocess.run(["podman", "exec", "jarvis-llm", "ollama", "stop",
                            "jarvis-code"], capture_output=True)
            if not _start_super():
                print("[super unavailable — check 'systemctl --user status jarvis-super.service']")
                continue
            snippet = _context_snippet(history)
            super_sys = build_system_prompt_for("super")
            specialist_msgs = [{"role": "system", "content": super_sys}] + snippet + \
                              [{"role": "user", "content": q}]
            response_text = run_with_tools(specialist_msgs, tier="super")
            history.append({"role": "user",      "content": f"[super] {q}"})
            history.append({"role": "assistant", "content": response_text})
            if len(history) > HISTORY_MAX:
                history = history[-HISTORY_MAX:]
            last_response = response_text
            log_turn(TIERS["super"], q, response_text)
            _confidence_hint(response_text)

        elif line == "!casual":
            casual_mode = not casual_mode
            state = "on" if casual_mode else "off"
            system_prompt = build_casual_system_prompt() if casual_mode else build_system_prompt()
            print(f"[casual mode {state}]")

        elif line == "!clear":
            history.clear()
            system_prompt = build_casual_system_prompt() if casual_mode else build_system_prompt()
            print("[history cleared — new session]")

        elif line == "!history":
            if not history:
                print("(empty)")
            for i, m in enumerate(history):
                role = m["role"].upper()
                preview = m["content"][:120].replace("\n", " ")
                print(f"  [{i:02d}] {role}: {preview}")

        elif line == "!index":
            print("[indexing Notes vault — this may take a few minutes]")
            result = subprocess.run(
                ["python3", str(pathlib.Path.home() / "scripts/jarvis-index.py")],
                capture_output=False, timeout=600
            )
            print(f"[index complete, exit code {result.returncode}]")

        elif line == "!tools":
            for t in TOOLS:
                fn = t["function"]
                print(f"  {fn['name']} — {fn['description']}")
            if not _DDGS_AVAILABLE:
                print("  [note] search_web disabled — install duckduckgo-search")
            chroma_db = pathlib.Path.home() / ".local/share/jarvis/chroma"
            if chroma_db.exists():
                print(f"  [rag] embeddinggemma:300m → ~/.local/share/jarvis/chroma/ (Notes vault)")
            else:
                print(f"  [rag: not indexed]")

        elif line == "!memory":
            print(load_memory(DEFAULT_TIER))

        elif line == "!reload-memory":
            print("Modelfile-baked memory only updates on rebuild. Run:\n  ~/scripts/jarvis-modelfiles/build.sh")

        elif line.startswith("!claude ") or line == "!claude":
            # TODO v0.3: pass history (last N turns) + tools to Claude
            q = line.removeprefix("!claude ").strip() if line != "!claude" else _read_multiline("claude")
            ask_claude(q, last_local=last_response)

        elif line.startswith("!file "):
            parts = line.split(' ', 2)
            if len(parts) != 3:
                print("[error] usage: !file <path> <question>", file=sys.stderr)
                continue
            path, question = parts[1], parts[2]
            try:
                with open(pathlib.Path(path).expanduser()) as fh:
                    file_content = fh.read()
                user_input = f"--- FILE: {path} ---\n{file_content}\n--- END FILE ---\n{question}"
                msgs = _build_messages(history, system_prompt)
                msgs.append({"role": "user", "content": user_input})
                response_text = run_with_tools(msgs, DEFAULT_TIER)
                history.append({"role": "user",      "content": user_input})
                history.append({"role": "assistant", "content": response_text})
                if len(history) > HISTORY_MAX:
                    history = history[-HISTORY_MAX:]
                last_response = response_text
                log_turn(TIERS[DEFAULT_TIER], user_input, response_text)
                _confidence_hint(response_text)
            except FileNotFoundError:
                print(f"[error] File not found: {path}", file=sys.stderr)

        else:
            _stop_super()
            user_input = line
            rag = retrieve_context(user_input)
            prompt_with_context = (
                f"Relevant notes from your vault:\n{rag}\n\n---\n\n{user_input}"
                if rag else user_input
            )
            msgs = _build_messages(history, system_prompt)
            msgs.append({"role": "user", "content": prompt_with_context})
            response_text = run_with_tools(msgs, DEFAULT_TIER)
            history.append({"role": "user",      "content": user_input})
            history.append({"role": "assistant", "content": response_text})
            if len(history) > HISTORY_MAX:
                history = history[-HISTORY_MAX:]
            last_response = response_text
            log_turn(TIERS[DEFAULT_TIER], user_input, response_text)
            if not casual_mode:
                _confidence_hint(response_text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="JARVIS v0.2 local LLM REPL")
    parser.add_argument("--once", help="one-shot query, print response, exit")
    parser.add_argument("--tier", choices=list(TIERS), default=DEFAULT_TIER)
    parser.add_argument("--debug", action="store_true", help="print raw API done chunk to stderr")
    args = parser.parse_args()
    if args.debug:
        _DEBUG = True
    if args.once:
        system_prompt = build_system_prompt()
        msgs = [{"role": "system", "content": system_prompt},
                {"role": "user",   "content": args.once}]
        run_with_tools(msgs, args.tier)
    else:
        repl()
