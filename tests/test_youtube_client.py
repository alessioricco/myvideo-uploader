"""Retry logic of the YouTube adapter, driven by fake request objects. No network."""

from __future__ import annotations

import pytest

from myvideo_uploader.youtube_client import MAX_RETRIES, execute_with_backoff, resumable_upload


class HttpError(Exception):
    """Mimics googleapiclient.errors.HttpError's `resp.status`."""

    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.resp = type("Resp", (), {"status": status})()


class FakeUpload:
    """Each script entry is an exception to raise, None (chunk accepted), or a final response."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = 0

    def next_chunk(self):
        self.calls += 1
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return (None, step)

    def execute(self):
        _, response = self.next_chunk()
        return response


def no_sleep(_: float) -> None:
    pass


def test_upload_resumes_after_dropped_connections() -> None:
    request = FakeUpload(
        None, ConnectionResetError("reset"), TimeoutError(), None, HttpError(503), {"id": "V1"}
    )
    assert resumable_upload(request, sleep=no_sleep) == {"id": "V1"}
    assert request.calls == 6


def test_retry_budget_resets_after_progress() -> None:
    script = []
    for _ in range(3):
        script += [ConnectionResetError()] * MAX_RETRIES + [None]
    request = FakeUpload(*script, {"id": "V1"})
    assert resumable_upload(request, sleep=no_sleep) == {"id": "V1"}


def test_upload_gives_up_after_consecutive_failures() -> None:
    request = FakeUpload(*[ConnectionResetError()] * (MAX_RETRIES + 1))
    with pytest.raises(ConnectionResetError):
        resumable_upload(request, sleep=no_sleep)
    assert request.calls == MAX_RETRIES + 1


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_upload_does_not_retry_client_errors(status: int) -> None:
    request = FakeUpload(HttpError(status), {"id": "never"})
    with pytest.raises(HttpError):
        resumable_upload(request, sleep=no_sleep)
    assert request.calls == 1


def test_upload_does_not_retry_local_file_errors() -> None:
    request = FakeUpload(FileNotFoundError("video.mp4"), {"id": "never"})
    with pytest.raises(FileNotFoundError):
        resumable_upload(request, sleep=no_sleep)


def test_backoff_delays_grow_and_are_capped() -> None:
    delays: list[float] = []
    request = FakeUpload(*[HttpError(500)] * MAX_RETRIES, {"id": "V1"})
    resumable_upload(request, sleep=delays.append)
    assert delays == [1, 2, 4, 8, 16, 32]


def test_execute_retries_transport_only_when_idempotent() -> None:
    request = FakeUpload(ConnectionResetError(), {"ok": True})
    assert execute_with_backoff(request, retry_transport=True, sleep=no_sleep) == {"ok": True}

    request = FakeUpload(ConnectionResetError(), {"ok": True})
    with pytest.raises(ConnectionResetError):
        execute_with_backoff(request, sleep=no_sleep)


def test_execute_retries_server_errors_but_not_quota() -> None:
    request = FakeUpload(HttpError(503), HttpError(429), {"ok": True})
    assert execute_with_backoff(request, sleep=no_sleep) == {"ok": True}

    request = FakeUpload(HttpError(403), {"ok": True})
    with pytest.raises(HttpError):
        execute_with_backoff(request, sleep=no_sleep)
    assert request.calls == 1
