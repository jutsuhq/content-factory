"""The beat grid of a music track, so scene changes land on the beat.

Plain numpy on audio ffmpeg decodes: spectral-flux onsets, the tempo from their autocorrelation (60-200 BPM, a bar of
four preferred), beats by dynamic programming (Ellis 2007: each beat on a strong onset, beats about one period
apart), and the downbeat as the phase of four whose beats carry the most low end. Cached next to the track as
`<track>.beats.json`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np

from factory.core import digest, fresh, mark

SR = 22050
N_FFT = 1024
HOP = 256
FPS = SR / HOP  # onset frames per second
MIN_BPM, MAX_BPM = 60.0, 200.0
# Tempo octaves are ambiguous (93 or 186 BPM?): the one nearer PRIOR_BPM wins unless the other is clearly stronger.
# A narrower prior than one octave: on TikTok sounds a whole octave let doubled tempos through.
PRIOR_BPM = 120.0
PRIOR_OCTAVES = 0.5
TIGHTNESS = 100.0  # how hard the beat tracker holds the period against onsets that pull it off
LOW_HZ = 200.0  # kick and bass: where a downbeat is heard
WINDOW = 0.3  # seconds a scene change may move to land on a beat
BREATH = 0.15  # seconds kept between the end of a line and a cut


def decode(path: Path) -> np.ndarray:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise SystemExit("ffmpeg not found: run `factory doctor`")
    raw = subprocess.run(
        [exe, "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32)


def onsets(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Spectral flux per frame over all bands and over the low band, frame k centred at k * HOP."""
    y = np.pad(y.astype(np.float32), (N_FFT // 2, N_FFT // 2))
    frames = np.lib.stride_tricks.sliding_window_view(y, N_FFT)[::HOP]
    window = np.hanning(N_FFT).astype(np.float32)
    low_bins = int(LOW_HZ * N_FFT / SR) + 1
    flux, low, prev = [], [], None
    for start in range(0, len(frames), 2048):  # chunks keep a long track's spectrogram out of memory
        spec = np.log1p(100 * np.abs(np.fft.rfft(frames[start : start + 2048] * window, axis=1)))
        if prev is None:
            prev = spec[:1]
        rise = np.maximum(0, np.diff(np.vstack([prev, spec]), axis=0))
        flux.append(rise.sum(axis=1))
        low.append(rise[:, :low_bins].sum(axis=1))
        prev = spec[-1:]
    return np.concatenate(flux), np.concatenate(low)


def tempo(env: np.ndarray) -> tuple[float, float]:
    """(period in frames, confidence 0-1) from the onset autocorrelation."""
    x = env - env.mean()
    ac = np.fft.irfft(np.abs(np.fft.rfft(x, 2 * len(x))) ** 2)[: len(x)]
    if ac[0] <= 0:
        return FPS * 60 / PRIOR_BPM, 0.0
    ac = ac / ac[0]
    lags = np.arange(int(FPS * 60 / MAX_BPM), int(FPS * 60 / MIN_BPM) + 1)
    lags = lags[4 * lags < len(ac)]

    def at(lag: np.ndarray) -> np.ndarray:
        return np.interp(lag, np.arange(len(ac)), ac)

    bar = at(lags) + 0.5 * at(2 * lags) + 0.25 * at(4 * lags)  # a period whose bar of four repeats too
    prior = np.exp(-0.5 * (np.log2(FPS * 60 / lags / PRIOR_BPM) / PRIOR_OCTAVES) ** 2)
    k = int(np.argmax(bar * prior))
    period = float(lags[k])
    if 0 < k < len(lags) - 1:  # parabolic peak between whole frames
        a, b, c = ac[lags[k - 1]], ac[lags[k]], ac[lags[k + 1]]
        if a - 2 * b + c < 0:
            period += float(0.5 * (a - c) / (a - 2 * b + c))
    return period, float(np.clip(ac[lags[k]], 0, 1))


def track(env: np.ndarray, period: float) -> np.ndarray:
    """Beat frames: the path through the onsets that best keeps one period between beats."""
    env = env / (env.std() or 1)
    score = env.copy()
    back = np.full(len(env), -1)
    lo, hi = round(period / 2), round(2 * period)
    for t in range(lo, len(env)):
        prev = np.arange(max(0, t - hi), t - lo + 1)
        cost = score[prev] - TIGHTNESS * np.log((t - prev) / period) ** 2
        k = int(np.argmax(cost))
        if cost[k] > 0:
            score[t] += cost[k]
            back[t] = prev[k]
    tail = len(env) - round(period)
    t = max(0, tail) + int(np.argmax(score[max(0, tail) :]))
    path = []
    while t >= 0:
        path.append(t)
        t = back[t]
    return np.array(path[::-1])


def analyse_signal(y: np.ndarray) -> dict:
    flux, low = onsets(y)
    period, confidence = tempo(flux)
    frames = track(flux, period)
    phase = int(np.argmax([low[frames[k::4]].mean() if len(frames[k::4]) else 0 for k in range(4)]))
    beats = [round(float(f) / FPS, 3) for f in frames]
    return {
        "bpm": round(60 * FPS / period, 1),
        "beats": beats,
        "downbeats": beats[phase::4],
        "confidence": round(confidence, 2),
        "seconds": round(len(y) / SR, 3),
    }


def analyse(path: Path) -> dict:
    """The grid of a track file, from `<track>.beats.json` when it was made from this very file."""
    out = path.with_suffix(".beats.json")
    key = digest(path)
    if fresh(out, key):
        return json.loads(out.read_text(encoding="utf-8"))
    grid = analyse_signal(decode(path))
    out.write_text(json.dumps(grid), encoding="utf-8")
    mark(out, key)
    return grid


def looped(grid: dict, seconds: float) -> dict:
    """The grid over `seconds` of a bed that loops the track from its start, as render.mix_music lays it."""
    span = grid["seconds"] or seconds
    loops = range(int(seconds // span) + 1)
    return {
        **grid,
        **{
            key: [round(t + k * span, 3) for k in loops for t in grid[key] if t + k * span <= seconds]
            for key in ("beats", "downbeats")
        },
    }


def snap(end: float, floor: float, times: list[float], whole_bars: bool = False) -> float:
    """Where a scene ending at `end` should cut: on the nearest beat within WINDOW, or with `whole_bars` on the first
    downbeat after `floor`, but never before `floor` (the end of the line). `end` itself when no beat fits."""
    if whole_bars:
        return next((t for t in times if t >= floor), end)
    near = [t for t in times if abs(t - end) <= WINDOW and t >= floor]
    return min(near, key=lambda t: abs(t - end)) if near else end
