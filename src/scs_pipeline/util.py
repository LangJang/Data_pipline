"""Small formatting helpers shared by the processors' console output."""

from __future__ import annotations

import time


def elapsed(t0: float) -> str:
    """Format the time elapsed since ``t0`` (a ``time.time()`` value)."""
    dt = time.time() - t0
    if dt < 60:
        return f"{dt:.1f}s"
    elif dt < 3600:
        return f"{dt / 60:.1f}min"
    else:
        return f"{dt / 3600:.1f}h"


def human_size(nbytes: float) -> str:
    """Format a byte count as B/KB/MB/GB/TB."""
    for unit in ("B", "KB", "MB", "GB"):
        if nbytes < 1024:
            return f"{nbytes:.1f} {unit}"
        nbytes /= 1024
    return f"{nbytes:.1f} TB"


def format_seconds(secs: float) -> str:
    """Format a duration in seconds as ``Hh MMmin`` / ``MMmin SSs`` / ``SSs``."""
    secs = max(0.0, float(secs))
    if secs >= 3600:
        return f"{int(secs // 3600)}h {int((secs % 3600) // 60):02d}min"
    if secs >= 60:
        return f"{int(secs // 60)}min {int(secs % 60):02d}s"
    return f"{secs:.0f}s"
