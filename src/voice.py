import logging
import os
import tempfile

import numpy as np
import sounddevice as sd
import soundfile as sf

from .config import Config

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
_VAD_FRAME_S = 0.03  # 30ms analysis frames


class VoiceLayer:
    def __init__(self, cfg: Config):
        self._cfg = cfg
        self._model = None

    def load(self) -> None:
        from faster_whisper import WhisperModel
        self._model = WhisperModel(
            self._cfg.stt.model,
            device=self._cfg.stt.compute_device,
            compute_type="int8",
        )

    def record(self, duration: float | None = None, device=None) -> np.ndarray:
        """
        Record one utterance.

        - If `duration` is given (hot-window follow-up clips) or VAD is disabled,
          use the original fixed-length capture.
        - Otherwise capture until ~silence_tail_s of trailing silence, capped at
          max_record_s. Worst case (silence never detected) is a full max_record_s
          recording — no truncation — and Whisper's own vad_filter trims the tail.
        """
        dev = device or (self._cfg.audio.input_source or None)
        if duration is not None or not getattr(self._cfg.stt, "vad_enabled", True):
            return self._record_fixed(duration or self._cfg.stt.record_seconds, dev)
        try:
            return self._record_vad(dev)
        except Exception as e:
            log.warning("VAD record failed (%s) — falling back to fixed window", e)
            return self._record_fixed(self._cfg.stt.record_seconds, dev)

    def _record_fixed(self, seconds: float, device) -> np.ndarray:
        n_samples = int(SAMPLE_RATE * seconds)
        audio = sd.rec(
            n_samples,
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            device=device,
        )
        sd.wait()
        return audio.flatten()

    def _record_vad(self, device) -> np.ndarray:
        frame_n = int(SAMPLE_RATE * _VAD_FRAME_S)
        max_frames = int(self._cfg.stt.max_record_s / _VAD_FRAME_S)
        silence_needed = max(1, int(self._cfg.stt.silence_tail_s / _VAD_FRAME_S))
        threshold = float(self._cfg.stt.vad_rms_threshold)
        # If speech never starts, give up early-ish so we don't always sit the full cap.
        no_speech_giveup = int(4.0 / _VAD_FRAME_S)

        collected: list[np.ndarray] = []
        silence_run = 0
        speech_started = False

        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=frame_n,
            device=device,
        ) as stream:
            for i in range(max_frames):
                block, _overflowed = stream.read(frame_n)
                mono = block[:, 0].copy()
                collected.append(mono)
                rms = float(np.sqrt(np.mean(mono * mono))) if mono.size else 0.0

                if rms >= threshold:
                    speech_started = True
                    silence_run = 0
                else:
                    if speech_started:
                        silence_run += 1
                        if silence_run >= silence_needed:
                            break
                    elif i >= no_speech_giveup:
                        # Nothing said in the first few seconds — stop waiting.
                        break

        if not collected:
            return np.zeros(0, dtype="float32")
        return np.concatenate(collected)

    def transcribe(self, audio: np.ndarray) -> str:
        if self._model is None:
            raise RuntimeError("VoiceLayer.load() not called")
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            tmp = f.name
        try:
            sf.write(tmp, audio, SAMPLE_RATE)
            segments, _ = self._model.transcribe(
                tmp,
                language=self._cfg.stt.language,
                vad_filter=True,
                initial_prompt=(
                    "Hey Jarvis, open Discord, open YouTube, open YouTube Music, "
                    "pause, next track, previous track, volume up, volume down, mute, "
                    "open Spotify, open Steam, open Firefox, cancel, help."
                ),
            )
            return " ".join(s.text for s in segments).strip()
        finally:
            os.unlink(tmp)
