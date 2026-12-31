"""Upload progress on the terminal: one line rewritten in place, or a line every 10%."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import TextIO


def human_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def human_time(seconds: float) -> str:
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {secs:02d} s"
    return f"{secs} s"


class UploadProgress:
    """Callable as `progress(sent_bytes, total_bytes)`.

    On a terminal the line is rewritten at most once a second; otherwise (a log file, a pipe)
    a new line is written at every 10%, so logs stay short."""

    def __init__(
        self,
        stream: TextIO | None = None,
        clock: Callable[[], float] = time.monotonic,
        interactive: bool | None = None,
    ):
        self.stream = stream or sys.stderr
        self.clock = clock
        self.interactive = self.stream.isatty() if interactive is None else interactive
        self.started: float | None = None
        self.first_sent = 0
        self.last_draw = -1.0
        self.last_step = -1

    def line(self, sent: int, total: int) -> str:
        percent = sent * 100 / total if total else 100.0
        text = f"uploading: {human_size(sent)} of {human_size(total)} ({percent:.0f}%)"
        now = self.clock()
        elapsed = now - (now if self.started is None else self.started)
        moved = sent - self.first_sent
        if elapsed >= 1 and moved > 0 and sent < total:
            rate = moved / elapsed
            left = human_time((total - sent) / rate)
            text += f" · {rate * 8 / 1_000_000:.0f} Mbit/s · about {left} left"
        elif sent >= total and elapsed >= 1:
            text += f" · done in {human_time(elapsed)}"
        return text

    def __call__(self, sent: int, total: int) -> None:
        now = self.clock()
        if self.started is None:
            # A resumed upload starts above zero: measure speed from here.
            self.started, self.first_sent = now, sent
        done = sent >= total
        if self.interactive:
            if done or now - self.last_draw >= 1:
                self.last_draw = now
                end = "\n" if done else ""
                self.stream.write("\r" + self.line(sent, total).ljust(90) + end)
                self.stream.flush()
            if done:
                self.started = None
            return
        step = 10 if done else int(sent * 10 / total) if total else 10
        if step > self.last_step:
            self.last_step = step
            self.stream.write(self.line(sent, total) + "\n")
            self.stream.flush()
        if done:
            self.started, self.last_step = None, -1
