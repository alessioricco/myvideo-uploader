"""Upload progress display and its feed from the resumable upload loop."""

from __future__ import annotations

import io

from myvideo_uploader.progress import UploadProgress
from myvideo_uploader.youtube_client import resumable_upload

GB = 1024**3


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_log_output_writes_a_line_every_ten_percent():
    out, clock = io.StringIO(), Clock()
    progress = UploadProgress(out, clock, interactive=False)
    for step in range(101):
        clock.now = step * 6.0
        progress(int(26 * GB * step / 100), 26 * GB)
    lines = out.getvalue().splitlines()
    assert len(lines) == 11
    assert lines[0].startswith("uploading: 0 B of 26.0 GB (0%)")
    assert "13.0 GB of 26.0 GB (50%)" in lines[5]
    assert "Mbit/s" in lines[5] and "about 5 min 00 s left" in lines[5]
    assert lines[-1].endswith("done in 10 min 00 s")


def test_terminal_output_rewrites_one_line_at_most_once_a_second():
    out, clock = io.StringIO(), Clock()
    progress = UploadProgress(out, clock, interactive=True)
    for step in range(11):
        clock.now = step * 0.25
        progress(step * 100, 1000)
    text = out.getvalue()
    assert text.count("\r") == 4  # at 0 s, 1 s, 2 s, and the final line
    assert text.endswith("\n")
    assert "(100%)" in text


def test_resumed_upload_measures_speed_from_where_it_resumed():
    out, clock = io.StringIO(), Clock()
    progress = UploadProgress(out, clock, interactive=False)
    progress(500, 1000)
    clock.now = 10
    progress(600, 1000)
    assert "about 40 s left" in out.getvalue()


class Status:
    def __init__(self, sent: int) -> None:
        self.resumable_progress = sent


class Upload:
    def __init__(self, *script) -> None:
        self.script = list(script)

    def next_chunk(self):
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def test_resumable_upload_reports_each_chunk():
    seen: list[int] = []
    request = Upload(
        (Status(100), None), ConnectionError("drop"), (Status(200), None), (None, {"id": "V"})
    )
    result = resumable_upload(request, sleep=lambda _: None, on_progress=seen.append)
    assert result == {"id": "V"}
    assert seen == [100, 200]
