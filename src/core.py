import re
import subprocess
from typing import Callable, Any

from .config import Config, Secrets
from . import state as _state_mod


_PLUGINS: list[dict] = []


def plugin(triggers: list[str], regex: bool = False):
    def deco(fn: Callable):
        _PLUGINS.append({"fn": fn, "name": fn.__name__, "triggers": triggers, "regex": regex})
        return fn
    return deco


def all_plugins() -> list[dict]:
    return _PLUGINS


class Ctx:
    def __init__(self, cfg: Config, secrets: Secrets):
        self.cfg = cfg
        self.secrets = secrets
        self.state = _state_mod.get()
        # wake ref injected by __main__ after WakeLayer is created
        self.wake = None

    def run(self, cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
        return subprocess.run(cmd, check=False, **kwargs)
