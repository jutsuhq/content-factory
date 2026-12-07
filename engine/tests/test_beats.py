import numpy as np

from factory.music.beats import SR, analyse_signal, looped, snap


def clicks(bpm: float, seconds: float, offset: float = 0.25) -> np.ndarray:
    """A click track: short high clicks on every beat, a low thump added on every fourth (the downbeat)."""
    y = np.zeros(int(seconds * SR), dtype=np.float32)
    n = int(0.03 * SR)
    t = np.arange(n) / SR
    tick = np.sin(2 * np.pi * 2000 * t) * np.exp(-t * 150)
    thump = np.sin(2 * np.pi * 60 * t) * np.exp(-t * 60)
    for k, start in enumerate(np.arange(offset, seconds - 0.05, 60 / bpm)):
        i = int(start * SR)
        y[i : i + n] += 0.3 * tick + (thump if k % 4 == 0 else 0)
    return y


def test_a_click_track_gives_its_tempo_beats_and_bars():
    grid = analyse_signal(clicks(100, 12))
    assert abs(grid["bpm"] - 100) < 1.5
    truth = np.arange(0.25, 11.95, 0.6)
    found = np.array(grid["beats"])
    assert len(found) >= len(truth) - 1
    assert max(np.min(np.abs(found - t)) for t in truth[1:]) < 1 / 30  # every beat within one video frame
    assert np.allclose(grid["downbeats"][:3], [0.25, 2.65, 5.05], atol=1 / 30)
    assert grid["confidence"] > 0.3


def test_a_cut_moves_to_the_nearest_beat_but_never_into_the_line():
    beats = [4.0, 4.5, 5.0, 5.5]
    assert snap(4.6, 3.0, beats) == 4.5
    assert snap(4.6, 4.52, beats) == 4.6  # 4.5 would cut the line, 5.0 is past the window
    assert snap(4.8, 4.52, beats) == 5.0
    assert snap(9.0, 3.0, beats) == 9.0  # no beat near


def test_bar_slots_cut_on_the_first_downbeat_after_the_line():
    assert snap(4.6, 4.52, [2.0, 4.0, 6.0], whole_bars=True) == 6.0


def test_the_grid_loops_with_the_bed():
    grid = {"bpm": 120, "beats": [0.0, 0.5, 1.0, 1.5], "downbeats": [0.0], "seconds": 2.0}
    assert looped(grid, 5.0)["downbeats"] == [0.0, 2.0, 4.0]
    assert looped(grid, 5.0)["beats"][-2:] == [4.5, 5.0]


def test_scene_changes_land_on_the_music(tmp_path, monkeypatch):
    import wave

    from factory.core import ROOT, Episode
    from factory.stages import render

    ep = Episode(
        "ep",
        tmp_path,
        {"format": "what-if", "voice": True, "beats": [{"seconds": 3, "vo": "a"}, {"seconds": 3, "vo": "b"}]},
        ROOT / "formats" / "what-if",
    )
    for n, seconds in (("01", 2.0), ("02", 2.0)):
        with wave.open(str(ep.work("voice") / f"{n}.wav"), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
            w.writeframes(b"\0\0" * int(16000 * seconds))
    grid = {"bpm": 120, "beats": [k / 2 for k in range(9)], "downbeats": [0.0, 2.0, 4.0], "seconds": 4.0}

    tl = render.timeline(ep, grid)
    assert tl["beats"][1]["start"] == 2.5  # the line ends at 2.0, the voice's own cut 2.45 moves onto the beat at 2.5
    assert tl["rhythm"]["downbeats"][:2] == [0.0, 2.0]
    bar = {**ep.format, "cuts": "bar"}
    monkeypatch.setattr(Episode, "format", property(lambda self: bar))
    assert render.timeline(ep, grid)["beats"][1]["start"] == 4.0  # whole bars: the first downbeat after the line
