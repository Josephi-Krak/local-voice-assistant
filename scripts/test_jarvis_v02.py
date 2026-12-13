import json
import sys
import types
from unittest.mock import patch
import pytest

sys.path.insert(0, str(__import__("pathlib").Path.home() / "scripts"))
import jarvis_v02 as j


def test_malformed_tool_args_does_not_crash(capsys):
    bad_tc = [{"id": "tc1", "type": "function",
               "function": {"name": "read_file", "arguments": "{not json"}}]
    msgs = [{"role": "system", "content": "x"}, {"role": "user", "content": "y"}]
    call_count = {"n": 0}

    def fake(messages, tier=j.DEFAULT_TIER, tools=None):
        call_count["n"] += 1
        return ("ok", bad_tc) if call_count["n"] == 1 else ("done", [])

    with patch.object(j, "ask_ollama_chat", side_effect=fake):
        result = j.run_with_tools(msgs, tier=j.DEFAULT_TIER)

    assert "done" in result
    err = capsys.readouterr().err
    assert "malformed args" in err
