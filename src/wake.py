import os
import queue
import socket
import threading
import time
from collections import deque
from typing import Callable

import numpy as np
import sounddevice as sd

from .config import Config

SAMPLE_RATE = 16000
BLOCK_SIZE = int(SAMPLE_RATE * 0.05)   # 50ms blocks fed to callback
OWW_CHUNK = 1280                        # 80ms at 16kHz — OpenWakeWord frame size


class WakeLayer:
    def __init__(self, cfg: Config, on_wake: Callable[[str], None]):
        self._cfg = cfg
        self._on_wake = on_wake
        self._paused = False
        self._recording = False
        self._audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
        self._oww_buffer: deque[float] = deque()
        self._oww_model = None
        self._oww_key = ""
        self._stream: sd.InputStream | None = None
        self._last_wake = 0.0
        self._clap_times: list[float] = []

    # ------------------------------------------------------------------ public

    def start(self) -> None:
        self._load_oww()
        threading.Thread(target=self._audio_processor, daemon=True, name="jarvis-audio").start()
        threading.Thread(target=self._socket_listener, daemon=True, name="jarvis-socket").start()
        self._start_stream()

    def set_recording(self, val: bool) -> None:
        self._recording = val

    def suspend(self) -> None:
        if self._stream and self._stream.active:
            self._stream.stop()

    def unsuspend(self) -> None:
        if self._stream and not self._stream.active:
            try:
                self._stream.start()
            except Exception:
                self._start_stream()

    def pause(self, duration: float | None = None) -> None:
        self._paused = True
        if duration:
            threading.Timer(duration, self.resume).start()

    def resume(self) -> None:
        self._paused = False

    # ----------------------------------------------------------------- private

    def _load_oww(self) -> None:
        try:
            import warnings
            import openwakeword
            from openwakeword.model import Model

            oww_res = os.path.join(
                os.path.dirname(openwakeword.__file__), "resources", "models"
            )
            model_path = os.path.join(oww_res, "hey_jarvis_v0.1.onnx")
            if not os.path.exists(model_path):
                raise FileNotFoundError(f"model not found: {model_path}")

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                self._oww_model = Model(wakeword_model_paths=[model_path])

            self._oww_key = "hey_jarvis_v0.1"
            print("[wake] OpenWakeWord loaded — say 'Hey Jarvis'")
        except Exception as e:
            print(f"[wake] OpenWakeWord unavailable ({e}) — voice wake word disabled")
            self._oww_model = None
            self._oww_key = ""

    def _start_stream(self) -> None:
        device = self._cfg.audio.input_source or None
        try:
            self._stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=BLOCK_SIZE,
                callback=self._audio_callback,
                device=device,
            )
            self._stream.start()
        except Exception as e:
            print(f"[wake] mic stream failed: {e}")
            # retry after 5s in case mic reconnects
            threading.Timer(5.0, self._start_stream).start()

    def _audio_callback(
        self, indata: np.ndarray, frames: int, time_info, status
    ) -> None:
        if status:
            pass  # device glitches happen — don't crash
        if not self._paused and not self._recording:
            try:
                self._audio_q.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass  # can't keep up — drop oldest by draining one
                try:
                    self._audio_q.get_nowait()
                    self._audio_q.put_nowait(indata[:, 0].copy())
                except queue.Empty:
                    pass

    def _audio_processor(self) -> None:
        while True:
            try:
                chunk = self._audio_q.get(timeout=1.0)
            except queue.Empty:
                continue

            now = time.monotonic()

            # --- clap detection ---
            peak = float(np.abs(chunk).max())
            if self._check_clap(peak, now):
                threading.Thread(
                    target=self._fire, args=("clap",), daemon=True
                ).start()
                continue  # skip OWW on same chunk that fired clap

            # --- OpenWakeWord ---
            if self._oww_model is not None:
                self._oww_buffer.extend(chunk.tolist())
                while len(self._oww_buffer) >= OWW_CHUNK:
                    frame = np.array(
                        [self._oww_buffer.popleft() for _ in range(OWW_CHUNK)],
                        dtype=np.float32,
                    )
                    frame_i16 = np.clip(frame * 32767, -32768, 32767).astype(np.int16)
                    try:
                        preds = self._oww_model.predict(frame_i16)
                    except Exception:
                        continue
                    score = float(preds.get(self._oww_key, 0.0))
                    if (
                        score >= self._cfg.wake.oww_threshold
                        and (now - self._last_wake) > self._cfg.audio.clap_cooldown_s
                    ):
                        self._last_wake = now
                        threading.Thread(
                            target=self._fire, args=("word",), daemon=True
                        ).start()

    def _check_clap(self, peak: float, now: float) -> bool:
        if peak < self._cfg.audio.clap_threshold:
            return False
        # debounce: same clap spans multiple 50ms blocks
        if self._clap_times and (now - self._clap_times[-1]) < 0.1:
            return False
        # drop claps outside window
        cutoff = now - self._cfg.audio.clap_window_s
        self._clap_times = [t for t in self._clap_times if t > cutoff]

        if self._clap_times:
            if (now - self._last_wake) > self._cfg.audio.clap_cooldown_s:
                self._last_wake = now
                self._clap_times.clear()
                return True
        else:
            self._clap_times.append(now)

        return False

    def _fire(self, source: str) -> None:
        if self._paused or self._recording:
            return
        from . import state
        if state.is_speaking():
            return  # don't wake on JARVIS's own TTS output
        self._on_wake(source)

    def _socket_listener(self) -> None:
        sock_path = self._cfg.wake.hotkey_socket
        if os.path.exists(sock_path):
            os.remove(sock_path)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
            srv.bind(sock_path)
            srv.listen(1)
            while True:
                try:
                    conn, _ = srv.accept()
                    with conn:
                        data = conn.recv(16).strip()
                        if data == b"wake" and not self._paused:
                            threading.Thread(
                                target=self._fire, args=("hotkey",), daemon=True
                            ).start()
                except Exception:
                    pass
