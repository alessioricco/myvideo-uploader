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


class _Credentials:
    """Stands in for google.oauth2.credentials.Credentials."""

    def __init__(
        self,
        label: str,
        valid: bool = False,
        refresh_error: bool = False,
        scopes: tuple[str, ...] = (),
    ):
        from myvideo_uploader.youtube_client import UPLOAD_SCOPES

        self.label = label
        self.scopes = set(scopes or UPLOAD_SCOPES)
        self.valid = valid
        self.expired = not valid
        self.refresh_token = "refresh"
        self.refresh_error = refresh_error

    def has_scopes(self, scopes) -> bool:
        return set(scopes) <= self.scopes

    def refresh(self, request) -> None:
        if self.refresh_error:
            from google.auth.exceptions import RefreshError

            raise RefreshError("invalid_grant: Token has been expired or revoked.")
        self.valid, self.expired = True, False

    def to_json(self) -> str:
        return f'{{"label": "{self.label}"}}'


@pytest.fixture
def oauth(tmp_path, monkeypatch):
    """A fake Google OAuth stack: a saved token, a browser sign-in, and the API client."""
    pytest.importorskip("google_auth_oauthlib")
    import google.oauth2.credentials as creds_module
    import google_auth_oauthlib.flow as flow_module
    import googleapiclient.discovery as discovery

    state = {"saved": None, "browser": 0}
    token = tmp_path / "tokens" / "channel.json"
    token.parent.mkdir()
    token.write_text('{"label": "old"}')
    secrets = tmp_path / "client_secret.json"
    secrets.write_text("{}")

    monkeypatch.setattr(
        creds_module.Credentials,
        "from_authorized_user_file",
        classmethod(lambda cls, path, scopes=None: state["saved"]),
    )

    class Flow:
        def __init__(self, scopes):
            state["requested"] = list(scopes)

        def run_local_server(self, port):
            state["browser"] += 1
            return _Credentials("new", valid=True)

    monkeypatch.setattr(
        flow_module.InstalledAppFlow,
        "from_client_secrets_file",
        classmethod(lambda cls, path, scopes: Flow(scopes)),
    )
    monkeypatch.setattr(discovery, "build", lambda *args, **kwargs: object())
    return state, token, secrets


def test_expired_sign_in_opens_the_browser_and_replaces_the_token(oauth):
    from myvideo_uploader.youtube_client import RELOGIN_MESSAGE, YouTubeAdapter

    state, token, secrets = oauth
    state["saved"] = _Credentials("old", refresh_error=True)
    messages: list[str] = []
    YouTubeAdapter(secrets, token, notify=messages.append).authenticate()
    assert state["browser"] == 1
    assert messages == [RELOGIN_MESSAGE]
    assert '"new"' in token.read_text()
    assert token.stat().st_mode & 0o777 == 0o600


def test_renewable_sign_in_does_not_open_the_browser(oauth):
    from myvideo_uploader.youtube_client import YouTubeAdapter

    state, token, secrets = oauth
    state["saved"] = _Credentials("old")
    messages: list[str] = []
    YouTubeAdapter(secrets, token, notify=messages.append).authenticate()
    assert state["browser"] == 0
    assert messages == []


def test_failed_browser_sign_in_keeps_the_old_token(oauth, monkeypatch):
    import google_auth_oauthlib.flow as flow_module

    from myvideo_uploader.youtube_client import YouTubeAdapter

    state, token, secrets = oauth
    state["saved"] = _Credentials("old", refresh_error=True)

    class Abort:
        def run_local_server(self, port):
            raise KeyboardInterrupt

    monkeypatch.setattr(
        flow_module.InstalledAppFlow,
        "from_client_secrets_file",
        classmethod(lambda cls, path, scopes: Abort()),
    )
    with pytest.raises(KeyboardInterrupt):
        YouTubeAdapter(secrets, token, notify=lambda m: None).authenticate()
    assert token.read_text() == '{"label": "old"}'


def test_turning_on_captions_asks_for_the_extra_permission_once(oauth):
    from myvideo_uploader.youtube_client import CAPTIONS_SCOPE, NEW_SCOPE_MESSAGE, YouTubeAdapter

    state, token, secrets = oauth
    state["saved"] = _Credentials("old", valid=True)  # granted before captions existed
    messages: list[str] = []
    YouTubeAdapter(secrets, token, notify=messages.append, captions=True).authenticate()
    assert state["browser"] == 1
    assert messages == [NEW_SCOPE_MESSAGE]
    assert CAPTIONS_SCOPE in state["requested"]
    assert '"new"' in token.read_text()


def test_a_token_with_the_captions_permission_is_kept(oauth):
    from myvideo_uploader.youtube_client import CAPTIONS_SCOPE, UPLOAD_SCOPES, YouTubeAdapter

    state, token, secrets = oauth
    state["saved"] = _Credentials("old", valid=True, scopes=(*UPLOAD_SCOPES, CAPTIONS_SCOPE))
    messages: list[str] = []
    YouTubeAdapter(secrets, token, notify=messages.append, captions=True).authenticate()
    assert state["browser"] == 0
    assert messages == []


def test_captions_off_does_not_ask_for_the_extra_permission(oauth):
    from myvideo_uploader.youtube_client import YouTubeAdapter

    state, token, secrets = oauth
    state["saved"] = _Credentials("old", valid=True)
    YouTubeAdapter(secrets, token, notify=lambda m: None).authenticate()
    assert state["browser"] == 0


def test_browser_sign_in_names_the_channel_to_pick(oauth):
    from myvideo_uploader.youtube_client import YouTubeAdapter

    state, token, secrets = oauth
    token.unlink()
    messages: list[str] = []
    YouTubeAdapter(secrets, token, notify=messages.append, channel_hint="@Brand").authenticate()
    assert state["browser"] == 1
    assert any("pick @Brand" in message for message in messages)
