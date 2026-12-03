from __future__ import annotations

import io
import wave
from pathlib import Path

import av
import numpy as np


def resample_audio_file_to_16k_mono(path: str | Path) -> tuple[np.ndarray, float]:
    """Decode any audio file using PyAV (libswresample) and return (int16 numpy array @ 16kHz mono, duration_sec)."""
    container = av.open(str(path))
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    chunks: list[np.ndarray] = []
    for frame in container.decode(audio=0):
        for resampled in resampler.resample(frame):
            chunks.append(resampled.to_ndarray().reshape(-1))
    # Flush resampler
    for resampled in resampler.resample(None):
        chunks.append(resampled.to_ndarray().reshape(-1))
    container.close()

    if not chunks:
        return np.zeros(0, dtype=np.int16), 0.0
    pcm = np.concatenate(chunks).astype(np.int16, copy=False)
    return pcm, len(pcm) / 16000.0


def resample_bytes_to_16k_pcm_and_wav(raw_bytes: bytes) -> tuple[bytes, bytes, float]:
    """Decode uploaded WAV/audio bytes at native sample rate and resample via PyAV libswresample (anti-aliased) to 16kHz 16-bit mono.
    Returns (pcm_bytes, wav_bytes, duration_sec).
    """
    bio = io.BytesIO(raw_bytes)
    container = av.open(bio)
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    chunks: list[np.ndarray] = []
    for frame in container.decode(audio=0):
        for resampled in resampler.resample(frame):
            chunks.append(resampled.to_ndarray().reshape(-1))
    for resampled in resampler.resample(None):
        chunks.append(resampled.to_ndarray().reshape(-1))
    container.close()

    pcm_arr = np.concatenate(chunks).astype(np.int16, copy=False) if chunks else np.zeros(0, dtype=np.int16)
    pcm_bytes = pcm_arr.tobytes()

    wav_out = io.BytesIO()
    with wave.open(wav_out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pcm_bytes)

    return pcm_bytes, wav_out.getvalue(), len(pcm_arr) / 16000.0
