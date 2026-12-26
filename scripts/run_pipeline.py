#!/usr/bin/env python3
"""Run one pipeline cycle; a failing stage only stops the stages that need it.

Every write stage works from a fresh, complete inventory, so a failed inventory
ends the cycle. A failed download or reconcile does not: the scan that follows
shows the real state, and Jellyfin still gets everything that is already there.
"""
from __future__ import annotations

import subprocess
import sys
from typing import Callable, Optional, Sequence


# (stage, stop the cycle on failure, stage skipped when this one fails)
STAGES = (
    ("inventory", True, None),
    ("download", False, None),
    ("inventory", True, None),
    # Wrappers rewrite paths inside the snapshot; reconcile must not trust a
    # half-updated one.
    ("wrappers", False, "reconcile"),
    ("reconcile", False, None),
    ("inventory", True, None),
    ("strm-sync", False, None),
)


def start_unit(unit: str) -> int:
    return subprocess.run(["systemctl", "start", "--wait", unit], check=False).returncode


def run(start: Callable[[str], int] = start_unit, *,
        stages: Optional[Sequence[tuple]] = None) -> int:
    failed = []
    skipped = set()
    for stage, required, dependent in (stages or STAGES):
        if stage in skipped:
            print(f"pipeline: {stage} skipped", flush=True)
            continue
        code = start(f"bmguangya-{stage}.service")
        print(f"pipeline: {stage} exit={code}", flush=True)
        if code:
            failed.append(stage)
            if required:
                break
            if dependent:
                skipped.add(dependent)
    if failed:
        print("pipeline: failed stages: " + ", ".join(failed), file=sys.stderr, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(run())
