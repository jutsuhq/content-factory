"""tts: one voice track per beat from its `vo` line.

Per beat: the line is cleaned and split at [pause] marks (voice.text); each piece is spoken by the episode
language's voice (providers.tts); the pieces are trimmed and joined with their silences into NN.raw.wav. Then NN.wav
is NN.raw.wav sped up just enough to fit the beat (voice.fit). The two files are cached apart, so changing a beat's
seconds does not re-synthesise it. align may replace both with a better take (`take`, `keep`).
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from factory.core import Episode, digest, fresh, mark, voice_for
from factory.providers import tts as engines
from factory.voice import audio, fit, text


def synthesize(line: str, voice: dict, out: Path) -> None:
    """Speak one prepared line, markup included, into a trimmed wav."""
    say = engines.speaker(voice)
    with tempfile.TemporaryDirectory() as tmp:
        parts = []
        for k, (piece, pause) in enumerate(text.chunks(line)):
            spoken, wav = Path(tmp) / f"{k:02d}.raw.wav", Path(tmp) / f"{k:02d}.wav"
            say(piece, spoken)
            audio.trim(spoken, wav)  # engines pad each piece with silence: cut it, or a pause comes out twice as long
            parts.append((wav, pause))
        audio.join(parts, out)


def fitted(raw: Path, out: Path, seconds: float) -> float | None:
    """NN.wav from NN.raw.wav, sped up to fit the beat. The factor when it was made, None when it was fresh."""
    factor = fit.tempo(audio.duration(raw), seconds)
    key = digest(raw, factor)
    if fresh(out, key):
        return None
    audio.speed(raw, out, factor)
    mark(out, key)
    return factor


def take(line: str, voice: dict, seconds: float, raw: Path, out: Path, speed: float) -> None:
    """Another take of a line, spoken at `speed` times the voice's own pace, into raw and fitted out."""
    synthesize(line, {**voice, "speed": float(voice.get("speed", 1.0)) * speed}, raw)
    fitted(raw, out, seconds)


def keep(src: Path, raw: Path, out: Path, line: str, voice: dict, seconds: float) -> None:
    """Make a take the beat's voice, cached as if tts had spoken it, so the next tts run leaves it."""
    shutil.copyfile(src, raw)
    mark(raw, digest(line, voice))
    fitted(raw, out, seconds)


def run(ep: Episode, profile: dict) -> None:
    voice = voice_for(profile, ep.language)
    if ep.language not in engines.engine(voice).LANGUAGES:
        raise SystemExit(f"tts engine {voice['engine']} does not speak {ep.language}")
    d = ep.work("voice")
    made = 0
    for i, beat in enumerate(ep.beats["beats"], 1):
        line = text.prepare(beat.get("vo", ""), ep.language)
        if not line:
            continue
        raw, out = d / f"{i:02d}.raw.wav", d / f"{i:02d}.wav"
        raw_key = digest(line, voice)
        if not fresh(raw, raw_key):
            synthesize(line, voice, raw)
            mark(raw, raw_key)
            made += 1
        factor = fitted(raw, out, beat["seconds"])
        if factor is not None:
            print(f"tts: {out.name} {audio.duration(out):.1f}s" + (f" (x{factor})" if factor > 1 else ""), flush=True)
    print(f"tts: {made} synthesised")
