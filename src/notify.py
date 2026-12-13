import os
import subprocess
import tempfile

import numpy as np
import soundfile as sf

SAMPLE_RATE = 44100

_ACK_LINES = [
    "Listening, Joseph.",
    "Go ahead, Joseph.",
    "Yes, Joseph.",
    "I'm listening.",
]
_ack_index = 0


def _beep(freq: int = 880, duration: float = 0.18, volume: float = 0.5) -> None:
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    wave = (np.sin(2 * np.pi * freq * t) * volume).astype(np.float32)
    fade = np.linspace(1.0, 0.0, int(SAMPLE_RATE * 0.04))
    wave[-len(fade):] *= fade
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        tmp = f.name
    try:
        sf.write(tmp, wave, SAMPLE_RATE)
        subprocess.run(["paplay", tmp], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        os.unlink(tmp)


def listening(source: str) -> None:
    global _ack_index

    line = _ACK_LINES[_ack_index % len(_ACK_LINES)]
    _ack_index += 1

    # beep + notification fire together
    _beep()
    subprocess.Popen(
        ["notify-send", "-t", "4000", "-i", "audio-input-microphone",
         "JARVIS", line],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def dismiss() -> None:
    subprocess.Popen(
        ["notify-send", "-t", "1", "JARVIS", ""],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
