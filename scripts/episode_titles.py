"""Shared clean-up of release titles before any episode number is parsed."""
from __future__ import annotations

import re


# "Title 2 - 05": a spaced dash. Unspaced "01-12" is always a real range.
_SPACED_PAIR = re.compile(r"(?<![\w.\[【(（])(\d{1,3})(?=\s+[-–—]\s+(\d{1,3})(?:v\d+)?(?![\w.]*\d))")
_BATCH_WORDS = re.compile(r"合集|全集|全\d+[话話集]|\b(?:batch|complete|fin|end)\b", re.I)
_COUR_STARTS = {1, 13, 14, 25, 26, 27}
_AUDIO_CHANNELS = re.compile(
    r"\b(?:AAC|FLAC|OPUS|E?AC-?3|DDP?|DTS(?:-HD)?|TrueHD|LPCM)[\s_.-]*\d(?:\.\d)?(?!\d)", re.I)


def mask_title_number(title: str) -> str:
    """Hide a number that belongs to the show name in ``Mob Psycho 100 - 05``.

    Without this, ``100 - 05`` and ``Show 2 - 05`` look like episode ranges.
    A pair stays a range when it is written like one: zero-padded start, a batch
    keyword, or a whole cour such as ``13 - 24``.
    """
    text = str(title or "")
    match = _SPACED_PAIR.search(text)
    if not match or _BATCH_WORDS.search(text):
        return text
    left, right = match.group(1), int(match.group(2))
    start = int(left)
    if start < right and (left.startswith("0") or start == 1
                          or (start in _COUR_STARTS and right - start >= 9)):
        return text
    return text[:match.start(1)] + "#" + text[match.end(1):]


def strip_audio_channels(text: str) -> str:
    """Remove ``AAC 2.0``-style tokens, which otherwise read as episode 2."""
    return _AUDIO_CHANNELS.sub(" ", text)
