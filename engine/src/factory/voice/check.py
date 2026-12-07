"""Was the whole line spoken? A verdict per line from the recogniser's words, so a clipped or skipped take is redone.

Words are compared after dropping case, punctuation and [bracketed directions], with numbers as words on both sides.
A near-miss (similarity >= NEAR) counts as heard: recognisers misspell, and that is not what a listener hears as
missing. A script word split in two by the recogniser, or two script words heard as one, count only when nearly exact.
"""

from __future__ import annotations

import difflib
import re

from factory.voice import text

NEAR = 0.6
JOINED = 0.9  # a split or merged word must be this close, or any two short words would pair up
MIN_HEARD = 0.85
MAX_MISSING_RUN = 3
CONTENT = 3  # letters: shorter words are particles the ending rule skips

_DIRECTION = re.compile(r"\[[^\]]*\]")


def words(line: str, language: str) -> list[str]:
    """Normalised words of a line or a transcript."""
    line = text.numbers_to_words(_DIRECTION.sub(" ", line), language)
    out = (re.sub(r"[^\w]", "", w.lower().replace("ё", "е")) for w in line.replace("+", "").split())
    return [w for w in out if w]


def _sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(a=a, b=b, autojunk=False).ratio()


def _moves(script: list[str], heard: list[str], i: int, j: int) -> list[tuple[int, int, int, float]]:
    """(script words used, heard words used, script words matched, score) for each step from script[i], heard[j]."""
    out = []
    if i < len(script):
        out.append((1, 0, 0, 0.0))  # script word not heard
    if j < len(heard):
        out.append((0, 1, 0, 0.0))  # extra heard word
    if i < len(script) and j < len(heard):
        s = _sim(script[i], heard[j])
        if s >= NEAR:
            out.append((1, 1, 1, 1 + s / 10))  # closer pairs win ties
        if i + 1 < len(script) and _sim(script[i] + script[i + 1], heard[j]) >= JOINED:
            out.append((2, 1, 2, 2.0))
        if j + 1 < len(heard) and _sim(script[i], heard[j] + heard[j + 1]) >= JOINED:
            out.append((1, 2, 1, 1.0))
    return out


def heard_words(script: list[str], heard: list[str]) -> list[bool]:
    """For each script word, whether the recogniser heard it: an alignment that maximises the script words matched."""
    n, m = len(script), len(heard)
    best = [[0.0] * (m + 1) for _ in range(n + 1)]  # best[i][j]: score of script[i:] against heard[j:]
    step: list[list[tuple]] = [[(0, 0, 0, 0.0)] * (m + 1) for _ in range(n + 1)]
    for i in range(n, -1, -1):
        for j in range(m, -1, -1):
            moves = _moves(script, heard, i, j)
            if moves:
                step[i][j] = max(moves, key=lambda mv: best[i + mv[0]][j + mv[1]] + mv[3])
                di, dj, _, score = step[i][j]
                best[i][j] = best[i + di][j + dj] + score
    out, i, j = [], 0, 0
    while i < n:
        di, dj, matched, _ = step[i][j]
        out += [matched > 0] * di
        i, j = i + di, j + dj
    return out


def verdict(line: str, heard: list[str], language: str) -> dict:
    """`{"ok", "heard", "reasons"}`: redo when too little was heard, a run of words is missing, or the ending is."""
    script = words(line, language)
    if not script:
        return {"ok": True, "heard": 1.0, "reasons": []}
    got = heard_words(script, words(" ".join(heard), language))
    share = round(sum(got) / len(script), 3)
    reasons = []
    if share < MIN_HEARD:
        reasons.append(f"heard {share:.0%} of the words")
    run = longest = 0
    for g in got:
        run = 0 if g else run + 1
        longest = max(longest, run)
    if longest >= MAX_MISSING_RUN:
        reasons.append(f"{longest} words in a row missing")
    last = max((k for k, w in enumerate(script) if len(w) >= CONTENT), default=len(script) - 1)
    if not got[last] or (len(got) >= 2 and not any(got[-2:])):
        reasons.append("the ending is missing")
    return {"ok": not reasons, "heard": share, "reasons": reasons}
