from __future__ import annotations

from pathlib import Path
import av
import numpy as np


def _decode_full_44k_mono(audio_path: str | Path) -> np.ndarray:
    """Decode full audio sequentially (no MP3 seek!) to float32 mono @ 44100 Hz for sample-accurate slicing."""
    in_container = av.open(str(audio_path))
    resampler = av.AudioResampler(format="flt", layout="mono", rate=44100)
    chunks: list[np.ndarray] = []
    for frame in in_container.decode(audio=0):
        for rf in resampler.resample(frame):
            chunks.append(rf.to_ndarray().reshape(-1))
    for rf in resampler.resample(None):
        chunks.append(rf.to_ndarray().reshape(-1))
    in_container.close()
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32, copy=False)


def _encode_slice_m4a(samples_44k: np.ndarray, out_m4a_path: Path) -> Path:
    out_m4a_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_m4a_path.with_suffix(".m4a.tmp")
    out_container = av.open(str(tmp_path), mode="w", format="ipod")
    out_stream = out_container.add_stream("aac", rate=44100, layout="mono")
    out_stream.bit_rate = 96000

    # Feed in 1024-sample AAC frames
    frame_len = 1024
    total = len(samples_44k)
    pts = 0
    for start in range(0, total, frame_len):
        chunk = samples_44k[start : start + frame_len]
        if len(chunk) == 0:
            continue
        frame = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="flt", layout="mono")
        frame.sample_rate = 44100
        frame.pts = pts
        pts += len(chunk)
        for packet in out_stream.encode(frame):
            out_container.mux(packet)

    for packet in out_stream.encode(None):
        out_container.mux(packet)

    out_container.close()
    tmp_path.replace(out_m4a_path)
    return out_m4a_path


def export_page_clip_aac(
    full_audio_path: str | Path,
    out_m4a_path: str | Path,
    start_sec: float,
    end_sec: float,
    pad_sec: float = 0.08,
) -> Path:
    pcm = _decode_full_44k_mono(full_audio_path)
    s_idx = max(0, int((start_sec - pad_sec) * 44100))
    e_idx = min(len(pcm), int((end_sec + pad_sec) * 44100))
    if e_idx <= s_idx:
        e_idx = min(len(pcm), s_idx + 8820)
    return _encode_slice_m4a(pcm[s_idx:e_idx], Path(out_m4a_path))


def export_all_page_clips_aac(
    full_audio_path: str | Path,
    specs: list[tuple[Path, float, float]],
    pad_sec: float = 0.08,
) -> None:
    """Decode full audio once sequentially and export all page AAC clips with 100% sample accuracy."""
    pcm = _decode_full_44k_mono(full_audio_path)
    for out_path, start_sec, end_sec in specs:
        s_idx = max(0, int((start_sec - pad_sec) * 44100))
        e_idx = min(len(pcm), int((end_sec + pad_sec) * 44100))
        if e_idx <= s_idx:
            e_idx = min(len(pcm), s_idx + 8820)
        _encode_slice_m4a(pcm[s_idx:e_idx], out_path)
