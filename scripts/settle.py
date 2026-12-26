"""Look again after a cloud write until its result can be seen.

GuangYa answers a move at once and carries it out a little later. A single
look right after it finds the old state and would take the move for failed.
Only the look is repeated, never the write.
"""
from __future__ import annotations

import time
from typing import Callable, TypeVar

T = TypeVar("T")
WAITS = (1, 2, 4, 8)


def until_settled(look: Callable[[], T], settled: Callable[[T], bool]) -> T:
    """The first result that is settled, or the last one when time runs out."""
    result = look()
    for delay in WAITS:
        if settled(result):
            break
        time.sleep(delay)
        result = look()
    return result
