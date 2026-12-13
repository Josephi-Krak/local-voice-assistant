import os
import yaml
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class AudioConfig:
    input_source: Optional[str] = None
    clap_threshold: float = 0.5
    clap_window_s: float = 0.6
    clap_cooldown_s: float = 2.0
    mute_mic_on_tts: bool = True   # mute mic source while JARVIS speaks (anti echo/self-trigger)


@dataclass
class STTConfig:
    model: str = "base"
    compute_device: str = "cpu"
    language: str = "en"
    record_seconds: float = 5.0          # fallback fixed window if VAD disabled/fails
    vad_enabled: bool = True             # stop recording on trailing silence
    silence_tail_s: float = 1.2          # trailing silence that ends a recording
    max_record_s: float = 15.0           # hard cap on a single VAD recording
    vad_rms_threshold: float = 0.015     # RMS above this = speech (float32 mic, 0..1)


@dataclass
class WakeConfig:
    hotkey_socket: str = "/tmp/jarvis.sock"
    oww_threshold: float = 0.5


@dataclass
class IntentConfig:
    l2_enabled: bool = True
    l3_enabled: bool = False


@dataclass
class TTSConfig:
    voice_path: str = "~/.local/share/jarvis/data/piper/voice.onnx"
    enabled: bool = False
    # V2.1 fields
    piper_enabled: bool = True
    piper_voice_path: str = "~/.local/share/jarvis/data/piper/en_GB-alan-medium.onnx"
    f5tts_enabled: bool = True
    f5tts_reference_wav: str = "~/.local/share/jarvis/data/voice/reference.wav"


@dataclass
class JellyfinConfig:
    base_url: str = "http://YOUR_JELLYFIN_HOST:8096"
    user_id: str = ""  # your Jellyfin user GUID — set in config.yaml


@dataclass
class LoggingConfig:
    retention_days: int = 14


@dataclass
class BrainConfig:
    model: str = "claude-sonnet-4-6"
    model_fallback: str = "claude-haiku-4-5-20251001"
    max_tool_depth: int = 5
    max_history_turns: int = 10


@dataclass
class CostConfig:
    warn_usd: float = 2.0
    stop_usd: float = 5.0
    state_path: str = "~/.local/share/jarvis/cost_state.json"
    timezone: str = "Europe/Vilnius"


@dataclass
class HotWindowConfig:
    timeout_s: float = 20.0
    max_s: float = 60.0
    clip_s: float = 3.0      # length of each listen clip
    two_miss_close: bool = True


@dataclass
class Config:
    audio: AudioConfig = field(default_factory=AudioConfig)
    stt: STTConfig = field(default_factory=STTConfig)
    wake: WakeConfig = field(default_factory=WakeConfig)
    intent: IntentConfig = field(default_factory=IntentConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    jellyfin: JellyfinConfig = field(default_factory=JellyfinConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    brain: BrainConfig = field(default_factory=BrainConfig)
    cost: CostConfig = field(default_factory=CostConfig)
    hot_window: HotWindowConfig = field(default_factory=HotWindowConfig)


class Secrets:
    def __init__(self, path: str = "~/.config/jarvis/secrets"):
        self._data: dict[str, str] = {}
        path = os.path.expanduser(path)
        if os.path.exists(path):
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        self._data[k.strip()] = v.strip()

    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        return self._data.get(key, default)


def load(
    config_path: str = "~/.local/share/jarvis/config.yaml",
) -> tuple["Config", "Secrets"]:
    config_path = os.path.expanduser(config_path)
    cfg = Config()

    if os.path.exists(config_path):
        with open(config_path) as f:
            data = yaml.safe_load(f) or {}

        _SECTION_MAP = {
            "audio": AudioConfig,
            "stt": STTConfig,
            "wake": WakeConfig,
            "intent": IntentConfig,
            "tts": TTSConfig,
            "jellyfin": JellyfinConfig,
            "logging": LoggingConfig,
            "brain": BrainConfig,
            "cost": CostConfig,
            "hot_window": HotWindowConfig,
        }
        for key, cls in _SECTION_MAP.items():
            if key in data and data[key]:
                setattr(cfg, key, cls(**data[key]))

    return cfg, Secrets()
