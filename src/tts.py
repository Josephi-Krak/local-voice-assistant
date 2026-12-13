"""
JARVIS V2.1 TTS layer.
Primary: F5-TTS local (GPU, voice cloning from reference.wav).
Fallback: piper en_GB-alan-medium (CPU, always available).

Sentence-level streaming: synthesize sentence N+1 while speaking sentence N.
"""

import io
import logging
import os
import queue
import re
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

from .config import Config

log = logging.getLogger(__name__)

REFERENCE_WAV = os.path.expanduser("~/.local/share/jarvis/data/voice/reference.wav")
REFERENCE_TXT = os.path.expanduser("~/.local/share/jarvis/data/voice/reference.txt")

_SENTENCE_RE = re.compile(r'(?<=[.!?])\s+')


def split_sentences(text: str) -> list[str]:
    parts = _SENTENCE_RE.split(text.strip())
    return [p.strip() for p in parts if p.strip()]


class TTSLayer:
    def __init__(self, cfg: Config):
        self._cfg = cfg
        self._f5 = None
        self._f5_ref_text: str | None = None
        self._piper_voice = None

    @property
    def enabled(self) -> bool:
        return self._piper_voice is not None or self._f5 is not None

    def load(self) -> None:
        """Try to load F5-TTS; always load piper as fallback."""
        self._load_piper()
        self._load_f5tts()

    def speak(self, text: str) -> None:
        if not text or not text.strip():
            return
        sentences = split_sentences(text)
        if not sentences:
            return

        # Gate the wake detector and (optionally) mute the mic source for the
        # duration of playback, so JARVIS doesn't hear / wake itself.
        from . import state
        mute = bool(getattr(self._cfg.audio, "mute_mic_on_tts", True))
        state.set_speaking(True)
        if mute:
            _set_mic_mute(True)
        try:
            if self._f5 is not None and Path(REFERENCE_WAV).exists():
                self._speak_f5_streaming(sentences)
            elif self._piper_voice is not None:
                self._speak_piper(" ".join(sentences))
            else:
                log.warning("no TTS engine available")
        finally:
            if mute:
                _set_mic_mute(False)
            state.set_speaking(False)

    # ------------------------------------------------------------------ F5-TTS

    def _load_f5tts(self) -> None:
        try:
            from f5_tts.api import F5TTS
            import torch

            device = "cuda" if torch.cuda.is_available() else "cpu"
            if device == "cpu":
                log.info("F5-TTS loading on CPU (no CUDA available)")
            else:
                log.info("F5-TTS loading on GPU (CUDA %s)", torch.version.cuda)

            self._f5 = F5TTS(device=device)
            self._f5_ref_text = self._get_ref_text()
            log.info("F5-TTS loaded (device=%s)", device)
        except ImportError:
            log.info("f5-tts not installed — using piper only")
        except Exception as e:
            log.warning("F5-TTS failed to load (%s) — using piper fallback", e)

    def _get_ref_text(self) -> str | None:
        """Get or transcribe the reference wav text."""
        ref_txt_path = Path(REFERENCE_TXT)
        if ref_txt_path.exists():
            return ref_txt_path.read_text(encoding="utf-8").strip()

        ref_wav = Path(REFERENCE_WAV)
        if not ref_wav.exists():
            return None

        # Transcribe reference wav using faster-whisper
        try:
            from faster_whisper import WhisperModel
            model = WhisperModel("base", device="cpu", compute_type="int8")
            segments, _ = model.transcribe(str(ref_wav), language="en")
            text = " ".join(s.text for s in segments).strip()
            ref_txt_path.write_text(text, encoding="utf-8")
            log.info("reference wav transcribed: %r", text[:60])
            return text
        except Exception as e:
            log.warning("reference wav transcription failed: %s", e)
            return None

    def _speak_f5_streaming(self, sentences: list[str]) -> None:
        """Synthesize sentence N+1 while playing sentence N."""
        if not self._f5_ref_text:
            log.warning("F5-TTS has no reference text — falling back to piper")
            self._speak_piper(" ".join(sentences))
            return

        audio_q: queue.Queue[bytes | None] = queue.Queue(maxsize=2)

        def synth_worker():
            for s in sentences:
                if not s:
                    continue
                try:
                    wav_data = self._f5_synth(s)
                    audio_q.put(wav_data)
                except Exception as e:
                    log.warning("F5 synth failed for sentence: %s", e)
                    try:
                        wav_data = self._piper_synth(s)
                        audio_q.put(wav_data)
                    except Exception:
                        pass
            audio_q.put(None)

        t = threading.Thread(target=synth_worker, daemon=True)
        t.start()

        while True:
            wav_data = audio_q.get()
            if wav_data is None:
                break
            _play_wav_bytes(wav_data)

        t.join(timeout=10)

    def _f5_synth(self, text: str) -> bytes:
        wav_arr, sr, _ = self._f5.infer(
            ref_file=REFERENCE_WAV,
            ref_text=self._f5_ref_text,
            gen_text=text,
            show_info=lambda *a, **k: None,
        )
        return _array_to_wav_bytes(wav_arr, sr)

    # ------------------------------------------------------------------ piper

    def _load_piper(self) -> None:
        if not getattr(self._cfg.tts, "piper_enabled", True):
            return
        voice_path = os.path.expanduser(
            getattr(self._cfg.tts, "piper_voice_path",
                    "~/.local/share/jarvis/data/piper/en_GB-alan-medium.onnx")
        )
        if not os.path.exists(voice_path):
            log.warning("piper voice not found at %s", voice_path)
            return
        try:
            from piper.voice import PiperVoice
            self._piper_voice = PiperVoice.load(voice_path)
            log.info("piper voice loaded: %s", os.path.basename(voice_path))
        except Exception as e:
            log.warning("piper failed to load: %s", e)

    def _speak_piper(self, text: str) -> None:
        try:
            wav_data = self._piper_synth(text)
            _play_wav_bytes(wav_data)
        except Exception as e:
            log.warning("piper speak failed: %s", e)

    def _piper_synth(self, text: str) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            self._piper_voice.synthesize_wav(text, wav)
        return buf.getvalue()


# ------------------------------------------------------------------ helpers

def _set_mic_mute(mute: bool) -> None:
    """Mute/unmute the default mic source via wpctl (mirrors media_control in tools.py)."""
    try:
        subprocess.run(
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1" if mute else "0"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except Exception as e:
        log.debug("mic mute toggle failed: %s", e)


def _play_wav_bytes(data: bytes) -> None:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(data)
        tmp = f.name
    try:
        subprocess.run(
            ["paplay", "--volume=42000", tmp],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    finally:
        os.unlink(tmp)


def _array_to_wav_bytes(arr, sr: int) -> bytes:
    """Convert numpy float32 array to WAV bytes."""
    import numpy as np
    import soundfile as sf

    buf = io.BytesIO()
    arr_np = np.array(arr)
    if arr_np.dtype != np.float32:
        arr_np = arr_np.astype(np.float32)
    sf.write(buf, arr_np, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()
