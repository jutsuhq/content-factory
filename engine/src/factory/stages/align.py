"""align: word timings for subtitles. The words come from the script, only the timings from Whisper.

Whisper mishears and invents tails ("Продолжение следует..."), so script words are matched to recognised
words, and a script word with no match takes its time from its neighbours.

What Whisper heard also judges the take (voice.check): a clipped or skipped line is spoken again at a slightly
different pace, up to two more takes, and the best take becomes the beat's voice. NN.match.json keeps the verdict
and the takes for qa.
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

from factory.core import Episode, digest, fresh, mark, voice_for
from factory.providers import stt
from factory.stages import tts
from factory.voice import check, text

TAKE_SPEEDS = (0.94, 1.06)  # the pace of each extra take against the voice's own; a slower one first, it clips less


def _norm(word: str) -> str:
    return re.sub(r"[^\w]", "", word.lower().replace("ё", "е"))


def match(script: list[str], heard: list[dict]) -> list[dict]:
    """Give each script word a start and end from the recognised words."""
    sm = difflib.SequenceMatcher(a=[_norm(w) for w in script], b=[_norm(h["word"]) for h in heard], autojunk=False)
    times: list[tuple[float, float] | None] = [None] * len(script)
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            for k in range(a1 - a0):
                times[a0 + k] = (heard[b0 + k]["start"], heard[b0 + k]["end"])
        elif tag == "replace" and b1 > b0:
            # spread the misheard stretch evenly over the script words it stands for
            start, end = heard[b0]["start"], heard[b1 - 1]["end"]
            step = (end - start) / (a1 - a0)
            for k in range(a1 - a0):
                times[a0 + k] = (start + k * step, start + (k + 1) * step)
    filled: list[tuple[float, float]] = []
    for i, t in enumerate(times):
        if t is None:
            prev = filled[-1][1] if filled else 0.0
            nxt = next((u[0] for u in times[i + 1 :] if u), prev + 0.3)
            filled.append((prev, max(prev, nxt)))
        else:
            filled.append(t)
    return [{"word": w, "start": round(s, 3), "end": round(e, 3)} for w, (s, e) in zip(script, filled, strict=True)]


def best(takes: list[dict]) -> int:
    """Index of the take to keep: a passing one first, then the one with more words heard, then the earliest."""
    return max(range(len(takes)), key=lambda k: (takes[k]["ok"], takes[k]["heard"], -k))


def run(ep: Episode, profile: dict) -> None:
    d = ep.work("voice")
    voice = voice_for(profile, ep.language)
    made = 0

    def listen(wav: Path) -> list[dict]:
        return stt.words(profile["providers"]["stt"], wav, ep.language, profile["stt_model"])

    for i, beat in enumerate(ep.beats["beats"], 1):
        n = f"{i:02d}"
        wav, out, verdict_file = d / f"{n}.wav", d / f"{n}.words.json", d / f"{n}.match.json"
        if not wav.exists():
            continue
        line = text.prepare(beat.get("vo", ""), ep.language)
        script = text.display(line).split()
        if fresh(out, digest(wav, script)) and verdict_file.exists():
            continue
        heard = listen(wav)
        takes = [check.verdict(text.display(line), [h["word"] for h in heard], ep.language)]
        tries = [(d / f"{n}.raw.wav", heard)]
        for k, speed in enumerate(TAKE_SPEEDS, 2):
            if takes[-1]["ok"]:
                break
            print(f"align: {n} redo ({'; '.join(takes[-1]['reasons'])}), take {k}", flush=True)
            raw, fitted = d / f"{n}.take{k}.raw.wav", d / f"{n}.take{k}.wav"
            tts.take(line, voice, beat["seconds"], raw, fitted, speed)
            heard = listen(fitted)
            takes.append(check.verdict(text.display(line), [h["word"] for h in heard], ep.language))
            tries.append((raw, heard))
        kept = best(takes)
        if kept:
            tts.keep(tries[kept][0], d / f"{n}.raw.wav", wav, line, voice, beat["seconds"])
        for extra in d.glob(f"{n}.take*"):
            extra.unlink()
        out.write_text(json.dumps(match(script, tries[kept][1]), ensure_ascii=False, indent=1), encoding="utf-8")
        verdict_file.write_text(json.dumps({**takes[kept], "takes": len(takes), "kept": kept + 1}), encoding="utf-8")
        mark(out, digest(wav, script))
        made += 1
    print(f"align: {made} made")
