from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import numpy as np

from ..audio_io import resample_audio_file_to_16k_mono


@dataclass
class SilenceGap:
    start: float
    end: float
    mid: float
    duration: float


def detect_silences_and_speech_bounds(
    pcm16k: np.ndarray,
    frame_sec: float = 0.02,
    silence_db: float = -42.0,
    min_silence_sec: float = 0.50,
) -> tuple[float, float, list[SilenceGap]]:
    """Return (first_speech_sec, last_speech_sec, internal_silences)."""
    win = int(16000 * frame_sec)
    n_win = len(pcm16k) // win
    if n_win == 0:
        return 0.0, 0.0, []

    frames = pcm16k[: n_win * win].reshape(n_win, win).astype(np.float32)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    db = 20.0 * np.log10(np.maximum(rms, 1.0) / 32768.0)

    is_silent = db < silence_db
    speech_idxs = np.where(~is_silent)[0]
    if len(speech_idxs) == 0:
        return 0.0, len(pcm16k) / 16000.0, []

    first_speech = max(0.0, int(speech_idxs[0]) * frame_sec - 0.05)
    last_speech = min(len(pcm16k) / 16000.0, (int(speech_idxs[-1]) + 1) * frame_sec + 0.05)

    gaps: list[SilenceGap] = []
    in_sil = False
    start_idx = 0
    for idx, s in enumerate(is_silent):
        if s and not in_sil:
            in_sil = True
            start_idx = idx
        elif not s and in_sil:
            in_sil = False
            st = start_idx * frame_sec
            ed = idx * frame_sec
            dur = ed - st
            if dur >= min_silence_sec and st > first_speech + 0.5 and ed < last_speech - 0.5:
                gaps.append(SilenceGap(start=round(st, 3), end=round(ed, 3), mid=round((st + ed) / 2.0, 3), duration=round(dur, 3)))

    return round(first_speech, 3), round(last_speech, 3), gaps


def align_pages_silence_dp(
    audio_path: str | Path,
    page_word_counts: list[int],
    has_intro_before_content: bool = True,
) -> list[dict]:
    """L1 page-count-constrained silence DP aligner.
    Given N content pages (optionally preceded by a title/intro segment), chooses split points from
    detected silence gaps minimizing proportional duration deviation weighted by silence length.
    Returns list of dicts: {startSec, endSec, confidence, expectedSec, actualSec}.
    """
    pcm, total_dur = resample_audio_file_to_16k_mono(audio_path)
    first_speech, last_speech, gaps = detect_silences_and_speech_bounds(pcm)

    # Build segments to align: optional intro ("Title, Written by ...") + N content pages
    segments_wc: list[int] = []
    if has_intro_before_content:
        segments_wc.append(14)  # Cover title + "Written by ..." + intro pause
    segments_wc.extend(max(1, wc) for wc in page_word_counts)

    m = len(segments_wc)
    # Candidate boundaries: index 0 = first_speech, intermediate = gap.mid, last = last_speech
    # If not enough gaps, fall back to proportional split
    if len(gaps) < m - 1:
        total_wc = sum(segments_wc)
        cur = first_speech
        span = max(0.1, last_speech - first_speech)
        out = []
        for idx, wc in enumerate(segments_wc):
            dur = span * (wc / total_wc)
            nxt = last_speech if idx == m - 1 else cur + dur
            if not (has_intro_before_content and idx == 0):
                out.append({"startSec": round(cur, 2), "endSec": round(nxt, 2), "confidence": 0.45})
            cur = nxt
        return out

    # Candidate internal split points sorted by time
    # Points array: pts[0]=first_speech, pts[1..G]=gap.mid, pts[G+1]=last_speech
    pts = [first_speech] + [g.mid for g in gaps] + [last_speech]
    gap_bonus = [0.0] + [min(1.5, g.duration) for g in gaps] + [0.0]
    G = len(pts) - 1  # last index

    total_wc = sum(segments_wc)
    total_speech_span = max(1.0, last_speech - first_speech)
    expected_durs = [total_speech_span * (wc / total_wc) for wc in segments_wc]

    # DP: dp[k][j] = min cost to place k segments ending at pts[j]
    INF = 1e18
    dp = [[INF] * (G + 1) for _ in range(m + 1)]
    prev = [[-1] * (G + 1) for _ in range(m + 1)]
    dp[0][0] = 0.0

    for k in range(1, m + 1):
        exp = expected_durs[k - 1]
        # For the last segment, it must end at G
        j_range = [G] if k == m else range(k, G - (m - k) + 1)
        for j in j_range:
            for i in range(k - 1, j):
                if dp[k - 1][i] >= INF:
                    continue
                dur = pts[j] - pts[i]
                if dur < 0.8:
                    continue
                rel_err = ((dur - exp) / max(2.0, exp)) ** 2
                # Reward longer silence boundaries (page turns have longer silences than intra-page pauses)
                sil_reward = -1.2 * gap_bonus[j] if k < m else 0.0
                cost = dp[k - 1][i] + rel_err + sil_reward
                if cost < dp[k][j]:
                    dp[k][j] = cost
                    prev[k][j] = i

    # Backtrack from dp[m][G]
    if dp[m][G] >= INF:
        # Fallback proportional
        total_wc = sum(segments_wc)
        cur = first_speech
        out = []
        for idx, wc in enumerate(segments_wc):
            dur = total_speech_span * (wc / total_wc)
            nxt = last_speech if idx == m - 1 else cur + dur
            if not (has_intro_before_content and idx == 0):
                out.append({"startSec": round(cur, 2), "endSec": round(nxt, 2), "confidence": 0.4})
            cur = nxt
        return out

    bounds = [G]
    cur_j = G
    for k in range(m, 0, -1):
        cur_i = prev[k][cur_j]
        bounds.append(cur_i)
        cur_j = cur_i
    bounds.reverse()

    # Build result per segment using exact silence edge padding instead of midpoint where helpful
    results: list[dict] = []
    for k in range(m):
        i_idx = bounds[k]
        j_idx = bounds[k + 1]
        start_t = pts[i_idx] if i_idx == 0 else gaps[i_idx - 1].end - 0.05
        end_t = pts[j_idx] if j_idx == G else gaps[j_idx - 1].start + 0.05
        dur = end_t - start_t
        exp = expected_durs[k]
        ratio_diff = abs(dur - exp) / max(2.0, exp)
        conf = max(0.2, min(0.98, 1.0 - ratio_diff * 0.8))
        if not (has_intro_before_content and k == 0):
            results.append(
                {
                    "startSec": round(max(0.0, start_t), 2),
                    "endSec": round(max(start_t + 0.2, end_t), 2),
                    "confidence": round(conf, 2),
                }
            )
    return results
