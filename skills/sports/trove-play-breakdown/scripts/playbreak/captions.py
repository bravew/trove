"""Phrase captions and SRT cut from the authored script, timed by the retained takes.

Cue text is always a slice of the script, so captions cannot add, drop or repeat words.
Cue frames are absolute output frames with an exclusive end.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, replace
from fractions import Fraction

from .timeline import norm_word

# Scripts written without spaces between words (Thai, kana, CJK ideographs, Hangul particles).
UNSPACED = re.compile(r"[฀-໿ᄀ-ᇿ぀-ヿ㄰-㆏㐀-鿿가-힯豈-﫿]")
_STOP = re.compile(r"[.!?。！？][\"'”’)」』]*$")
_PAUSE = re.compile(r"[,;:、，；：—]$")
HOLD_SECONDS = 0.4


@dataclass(frozen=True)
class Cue:
    start: int
    end: int
    text: str
    words: tuple[tuple[int, int, str], ...] = ()  # Empty when word timing is uncertain.

    def active(self, frame: int) -> str:
        """The word being spoken at `frame`, or '' between words and for phrase-only cues."""
        return next((word for start, end, word in self.words if start <= frame < end), "")


@dataclass(frozen=True)
class Token:
    """One timed word: its slice of the script and its absolute 48 kHz sample range."""
    begin: int
    end: int
    first: int
    last: int


def align(text: str, words: list[dict]) -> list[tuple[int, float, float]] | None:
    """(script offset, t, d) per timed word, or None unless the words spell exactly the script."""
    letters = [(char, i) for i, source in enumerate(text) for char in norm_word(source)]
    said = "".join(char for char, _ in letters)
    out, at = [], 0
    for word in words:
        key = norm_word(word["w"])
        if not key:
            continue
        if not said.startswith(key, at):
            return None
        out.append((letters[at][1], float(word["t"]), float(word["d"])))
        at += len(key)
    return out if out and at == len(said) else None


def tokens(text: str, aligned: list[tuple[int, float, float]], offset: int) -> list[Token]:
    """Attach punctuation to its word and move word times to absolute samples from `offset`."""
    starts = []
    for i, (position, _, _) in enumerate(aligned):
        if i:
            # Opening punctuation belongs to the word it introduces.
            while position > starts[-1] + 1 and unicodedata.category(text[position - 1]) in ("Ps", "Pi"):
                position -= 1
        starts.append(position if i else 0)
    return [Token(begin, end, offset + round(t * 48000), offset + round((t + d) * 48000))
            for begin, end, (_, t, d) in zip(starts, [*starts[1:], len(text)], aligned)]


def _width(text: str, phrase: list[Token]) -> int:
    return len(text[phrase[0].begin:phrase[-1].end].strip())


def _balance(text: str, clause: list[Token], limit: int) -> list[list[Token]]:
    """Halve a long clause at the most even word boundary, so no word is left alone on a cue."""
    cuts = [i for i in range(1, len(clause)) if clause[i].begin != clause[i - 1].begin]
    if _width(text, clause) <= limit or not cuts:
        return [clause]
    at = min(cuts, key=lambda i: max(_width(text, clause[:i]), _width(text, clause[i:])))
    return _balance(text, clause[:at], limit) + _balance(text, clause[at:], limit)


def _phrases(text: str, items: list[Token]) -> list[list[Token]]:
    limit = 16 if UNSPACED.search(text) else 38
    clauses: list[list[Token]] = [[]]
    for token in items:
        clause = clauses[-1]
        if clause:
            written = text[clause[0].begin:clause[-1].end].rstrip()
            if (_STOP.search(written) or (_PAUSE.search(written) and len(written) >= limit // 2)
                    or token.first - clause[-1].last > 28800):
                clauses.append([])
        clauses[-1].append(token)
    return [phrase for clause in clauses for phrase in _balance(text, clause, limit)]


def cues(text: str, items: list[Token], fps: Fraction, segment_end: int, *, highlight: bool) -> list[Cue]:
    """Caption one take. `highlight` is off for estimated timings, leaving phrase captions."""
    rate = Fraction(48000) / fps
    words = []
    for token in items:
        start = min(math.floor(token.first / rate), segment_end - 1)
        words.append((start, max(start, min(math.ceil(token.last / rate), segment_end))))
    words = [(start, min(end, words[i + 1][0]) if i + 1 < len(words) else end)
             for i, (start, end) in enumerate(words)]
    out, at = [], 0
    for phrase in _phrases(text, items):
        frames = words[at:at + len(phrase)]
        at += len(phrase)
        lit = tuple((start, end, text[t.begin:t.end].strip()) for (start, end), t in zip(frames, phrase)
                    if end > start) if highlight else ()
        out.append(Cue(frames[0][0], max(frames[-1][1], frames[0][0] + 1),
                       text[phrase[0].begin:phrase[-1].end].strip(), lit))
    hold = round(HOLD_SECONDS * fps)
    return [replace(cue, end=max(cue.end, min(cue.end + hold, segment_end,
                                             out[i + 1].start if i + 1 < len(out) else segment_end)))
            for i, cue in enumerate(out)]


def arrange(items: list[Cue]) -> list[Cue]:
    """Order cues and keep them from sharing a frame."""
    out: list[Cue] = []
    for cue in sorted(items, key=lambda c: c.start):
        if out and cue.start < out[-1].end:
            previous = out[-1]
            boundary = max(cue.start, previous.start + 1)
            out[-1] = replace(previous, end=boundary,
                              words=tuple((a, min(b, boundary), w) for a, b, w in previous.words if a < boundary))
            cue = replace(cue, start=boundary, end=max(cue.end, boundary + 1),
                          words=tuple((max(a, boundary), b, w) for a, b, w in cue.words if b > boundary))
        out.append(cue)
    return out


def _stamp(frame: int, fps: Fraction) -> str:
    millis = round(Fraction(frame * 1000) / fps)
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    seconds, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def srt(items: list[Cue], fps: Fraction) -> str:
    return "".join(f"{i}\n{_stamp(c.start, fps)} --> {_stamp(c.end, fps)}\n{' '.join(c.text.split())}\n\n"
                   for i, c in enumerate(items, 1))
