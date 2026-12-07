"""render: write timeline.json from the beats and stage outputs, render it with the format's Remotion composition
(format.yaml `template`), lay the episode's music under it (music.library picks the track, ducked under the voice),
then bring the audio to the loudness short-video apps play at."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from factory import stages
from factory.core import DATA, ROOT, Episode, formats
from factory.music import beats, library
from factory.stages.transitions import FRAMES_PER_PAIR
from factory.voice import audio, fit

FPS = 30
MORPH_SECONDS = 1.5
MAX_GRID_SECONDS = 600.0  # longer than any short video: the looped beat grid is cut to the video afterwards

# The Remotion project. In a checkout it is render/ itself; the app's resources are read-only, so it copies render/ to
# DATA, where npm can install into it. Either way the template comes from the episode's format (gather_template).
RENDER = ROOT / "render" if DATA == ROOT / "data" else DATA / "render"
TEMPLATES = DATA / "render-formats"  # the template an episode renders with, gathered for its bundle


def gather_template(ep: Episode) -> Path:
    """Copy the episode's format's template/ into TEMPLATES/<slug>/<id>/template/, the one folder the renderer
    bundles (CF_FORMATS). Only this format's: shipped and own formats live in two places, and a copy of a format may
    keep its composition id, which must be unique in a bundle."""
    out = TEMPLATES / ep.slug
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(ep.format_dir / "template", out / ep.format_dir.name / "template")
    return out


def timeline(ep: Episode, grid: dict | None = None) -> dict:
    """The template's props: the style preset's `props`, the script's own fields (top level and per beat, the spoken
    line aside), timing from the voice, and the files of whichever picture stages the render mode runs.

    With the music's beat grid, each scene change moves onto a beat (music.beats.snap), or onto the next downbeat
    when the format's `cuts` is `bar`, never into the line still being spoken. `cuts: free` leaves the voice's timing.
    The grid itself goes to the template as `rhythm`."""
    pub = ep.work()
    cuts = ep.format.get("cuts", "beat")
    grid = beats.looped(grid, MAX_GRID_SECONDS) if grid and cuts != "free" else None
    items, t = [], 0.0
    src = ep.beats["beats"]
    runs = set(stages.plan(ep))
    for i, beat in enumerate(src, 1):
        n = f"{i:02d}"
        voice = pub / "voice" / f"{n}.wav"
        words = pub / "voice" / f"{n}.words.json"
        has_voice = ep.beats.get("voice") and voice.exists()
        spoken = audio.duration(voice) if has_voice else None
        length = fit.beat_length(beat["seconds"], spoken)
        if grid and i < len(src):
            floor = t + max(fit.MIN_BEAT, (spoken or 0) + beats.BREATH)
            end = beats.snap(t + length, floor, grid["downbeats" if cuts == "bar" else "beats"], cuts == "bar")
            length = round((end - t) * FPS) / FPS
        item = {
            **{k: v for k, v in beat.items() if k not in ("vo", "seconds")},
            "start": round(t, 3),
            "duration": round(length, 3),
            **({"image": f"frames/{n}-916.png"} if "frames" in runs else {}),
            **({"depth": f"frames/{n}-916-depth.png"} if "depth" in runs else {}),
            "voice": f"voice/{n}.wav" if has_voice else None,
            "words": json.loads(words.read_text(encoding="utf-8")) if has_voice and words.exists() else [],
        }
        if i < len(src) and "transitions" in runs:
            item["morph"] = {"dir": f"rife/{n}-{i + 1:02d}", "count": FRAMES_PER_PAIR, "seconds": MORPH_SECONDS}
        items.append(item)
        t += length
    top = {k: v for k, v in ep.beats.items() if k != "beats"}
    props = formats.styles(ep.format["id"]).get(ep.beats.get("style"), {}).get("props", {})  # the preset's, if any
    return {
        **props,
        **top,
        "mode": formats.mode(ep.format, ep.beats),
        "fps": FPS,
        "duration": round(t, 3),
        "beats": items,
        **({"rhythm": _rhythm(grid, t)} if grid else {}),
    }


def _rhythm(grid: dict, seconds: float) -> dict:
    return {
        "bpm": grid["bpm"],
        "beats": [b for b in grid["beats"] if b <= seconds],
        "downbeats": [b for b in grid["downbeats"] if b <= seconds],
    }


def run(ep: Episode, profile: dict) -> None:
    mood = " ".join(
        str(ep.beats.get(k, ""))
        for k in ("title", *formats.keys(ep.format, formats.mode(ep.format, ep.beats), "script", "translate"), "style")
    )
    track = library.pick(ep.beats.get("music"), mood)
    tl = timeline(ep, beats.analyse(library.DIR / track["file"]) if track else None)
    props = ep.work() / "timeline.json"
    props.write_text(json.dumps({"timeline": tl}, ensure_ascii=False, indent=1), encoding="utf-8")
    out = ep.dir / "out" / f"{ep.slug}.mp4"
    out.parent.mkdir(exist_ok=True)
    raw = out.with_name(f"{ep.slug}.raw.mp4")
    npx = shutil.which("npx") or "npx"  # npx.cmd on Windows
    templates = gather_template(ep)
    subprocess.run(
        [
            npx,
            "remotion",
            "render",
            "src/index.ts",
            ep.format["template"],
            str(raw),
            f"--props={props}",
            f"--public-dir={ep.work()}",
            "--gl=angle",
            "--timeout=120000",
            "--log=error",
        ],
        cwd=RENDER,
        env={**os.environ, "CF_FORMATS": str(templates)},
        check=True,
    )
    shutil.rmtree(templates, ignore_errors=True)
    mixed = raw
    if track:
        mixed = out.with_name(f"{ep.slug}.mix.mp4")
        audio.mix_music(raw, library.DIR / track["file"], mixed, tl["duration"])
    level = audio.loudness(mixed, out)
    for tmp in {raw, mixed}:
        tmp.unlink()
    (ep.dir / "out" / "music.json").write_text(json.dumps(track, ensure_ascii=False), encoding="utf-8")
    print(
        f"render: {out} ({tl['duration']:.1f}s, music {track['id'] if track else 'none'}, "
        f"{level['before']:.1f} -> {level['after']:.0f} LUFS)"
    )
