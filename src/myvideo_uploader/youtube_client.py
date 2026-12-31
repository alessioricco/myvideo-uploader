from __future__ import annotations

import http.client
import socket
import ssl
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
UPLOAD_CHUNK_SIZE = 16 * 1024 * 1024
MAX_RETRIES = 6
MAX_DELAY = 32


def _transport_errors() -> tuple[type[BaseException], ...]:
    """Network failures where the request may simply be re-sent."""
    errors: list[type[BaseException]] = [
        ConnectionError,
        TimeoutError,
        socket.gaierror,
        ssl.SSLError,
        http.client.HTTPException,
    ]
    try:
        import httplib2

        errors.append(httplib2.HttpLib2Error)
    except ImportError:
        pass
    return tuple(errors)


@dataclass(frozen=True)
class ChannelInfo:
    id: str
    title: str
    handle: str | None = None

    def describe(self) -> str:
        return f"{self.title} ({self.handle + ', ' if self.handle else ''}{self.id})"

    def matches(self, expected: str) -> bool:
        """Match a channel ID exactly, or a handle case-insensitively with or without '@'."""
        wanted = expected.strip()
        if wanted == self.id:
            return True
        if not self.handle:
            return False
        return wanted.lstrip("@").lower() == self.handle.lstrip("@").lower()


class UncertainUploadError(RuntimeError):
    """The video upload did not confirm success, but YouTube may still have created the video.
    Retrying blindly could create a duplicate."""


class YouTubeClient(Protocol):
    def authenticate(self) -> None: ...

    def channel(self) -> ChannelInfo: ...

    def upload_video(
        self,
        mp4: Path,
        title: str,
        description: str,
        tags: list[str],
        language: str,
        made_for_kids: bool,
        contains_synthetic_media: bool,
        publish_at: str | None = None,
        category_id: str = "22",
    ) -> str: ...

    def upload_thumbnail(self, video_id: str, thumbnail: Path) -> None: ...

    def insert_playlist(self, video_id: str, playlist_id: str) -> None: ...

    def upload_caption(self, video_id: str, language: str, caption_file: Path) -> str: ...


UPLOAD_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]
# captions.insert accepts only this scope (or youtubepartner), not the two above.
CAPTIONS_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"

NEW_SCOPE_MESSAGE = (
    "Uploading captions needs one more YouTube permission. Opening the browser to sign in "
    "again: choose the same account and channel, and allow the new permission."
)

RELOGIN_MESSAGE = (
    "The saved Google sign-in has expired or was revoked (while the OAuth app is in Testing, "
    "Google ends it every 7 days). Opening the browser to sign in again: choose the same "
    "account and channel."
)


class YouTubeAdapter:
    def __init__(
        self,
        client_secrets_file: Path,
        token_file: Path,
        notify: Callable[[str], None] | None = None,
        progress: Callable[[int, int], None] | None = None,
        captions: bool = False,
        channel_hint: str | None = None,
    ):
        """`progress(sent_bytes, total_bytes)` is called as the video upload advances.
        `captions` asks for the extra permission that uploading caption tracks needs.
        `channel_hint` (a handle) is named in the browser sign-in message."""
        self.client_secrets_file = client_secrets_file
        self.token_file = token_file
        self.scopes = [*UPLOAD_SCOPES, *([CAPTIONS_SCOPE] if captions else [])]
        self.channel_hint = channel_hint
        self._youtube = None
        self._progress = progress
        self._notify = notify or (lambda message: print(message, file=sys.stderr))

    def authenticate(self) -> None:
        try:
            from google.auth.exceptions import RefreshError
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError("YouTube OAuth dependencies are not installed") from exc

        scopes = self.scopes
        credentials = None
        if self.token_file.is_file():
            try:
                # Read the scopes the token was granted with, so a missing one is noticed.
                credentials = Credentials.from_authorized_user_file(str(self.token_file))
            except ValueError:
                credentials = None  # unreadable token file: sign in again
            if credentials is not None and not credentials.has_scopes(scopes):
                self._notify(NEW_SCOPE_MESSAGE)
                credentials = None
        if not credentials or not credentials.valid:
            renewed = False
            if credentials and credentials.expired and credentials.refresh_token:
                try:
                    credentials.refresh(Request())
                    renewed = True
                except RefreshError:
                    # The refresh token itself was ended (7-day Testing limit, revoked access,
                    # changed password). The old token file is replaced only after the new
                    # sign-in succeeds; the channel check afterwards refuses a wrong channel.
                    self._notify(RELOGIN_MESSAGE)
            if not renewed:
                if not self.client_secrets_file.is_file():
                    raise RuntimeError(
                        f"YouTube client secrets file not found: {self.client_secrets_file}"
                    )
                if self.channel_hint:
                    self._notify(
                        "In the browser, after choosing the Google account, pick "
                        f"{self.channel_hint} on the 'Choose an account or brand account' screen."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(self.client_secrets_file), scopes
                )
                credentials = flow.run_local_server(port=0)
            self.token_file.parent.mkdir(parents=True, exist_ok=True)
            try:
                self.token_file.parent.chmod(0o700)
            except OSError:
                pass
            self.token_file.write_text(credentials.to_json(), encoding="utf-8")
            try:
                self.token_file.chmod(0o600)
            except OSError:
                pass
        self._youtube = build("youtube", "v3", credentials=credentials)

    def channel(self) -> ChannelInfo:
        """The channel the stored login acts for (1 quota unit)."""
        request = self._service().channels().list(part="snippet", mine=True)
        response = execute_with_backoff(request, retry_transport=True)
        items = response.get("items") if isinstance(response, dict) else None
        if not items:
            raise RuntimeError("This Google account has no YouTube channel")
        snippet = items[0].get("snippet", {})
        return ChannelInfo(
            id=items[0]["id"], title=snippet.get("title", ""), handle=snippet.get("customUrl")
        )

    def _service(self):
        if self._youtube is None:
            self.authenticate()
        return self._youtube

    def upload_video(
        self,
        mp4: Path,
        title: str,
        description: str,
        tags: list[str],
        language: str,
        made_for_kids: bool,
        contains_synthetic_media: bool,
        publish_at: str | None = None,
        category_id: str = "22",
    ) -> str:
        try:
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise RuntimeError("YouTube API dependencies are not installed") from exc

        snippet = {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": category_id,
            "defaultLanguage": language,
            "defaultAudioLanguage": language,
        }
        status = {"privacyStatus": "private", "madeForKids": made_for_kids}
        status["containsSyntheticMedia"] = contains_synthetic_media
        if publish_at:
            status["publishAt"] = publish_at

        request = (
            self._service()
            .videos()
            .insert(
                part="snippet,status",
                body={"snippet": snippet, "status": status},
                media_body=MediaFileUpload(
                    str(mp4), mimetype="video/mp4", resumable=True, chunksize=UPLOAD_CHUNK_SIZE
                ),
            )
        )
        try:
            total = mp4.stat().st_size
            report = None
            if self._progress is not None:
                progress = self._progress
                progress(0, total)

                def report(sent: int) -> None:
                    progress(sent, total)

            response = resumable_upload(request, on_progress=report)
            if self._progress is not None:
                self._progress(total, total)
        except Exception as exc:
            status_code = getattr(getattr(exc, "resp", None), "status", None)
            if isinstance(status_code, int) and 400 <= status_code < 500 and status_code != 429:
                raise  # YouTube rejected the request; no video was created.
            raise UncertainUploadError(
                f"Video upload did not confirm completion and may exist on YouTube: {exc}"
            ) from exc
        video_id = response.get("id") if isinstance(response, dict) else None
        if not video_id:
            raise UncertainUploadError("YouTube upload finished but returned no video ID")
        return video_id

    def upload_thumbnail(self, video_id: str, thumbnail: Path) -> None:
        try:
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise RuntimeError("YouTube API dependencies are not installed") from exc
        mimetype = "image/jpeg" if thumbnail.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
        request = (
            self._service()
            .thumbnails()
            .set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumbnail), mimetype=mimetype),
            )
        )
        # Setting a thumbnail is idempotent, so a dropped connection can be re-sent.
        execute_with_backoff(request, retry_transport=True)

    def insert_playlist(self, video_id: str, playlist_id: str) -> None:
        request = (
            self._service()
            .playlistItems()
            .insert(
                part="snippet",
                body={
                    "snippet": {
                        "playlistId": playlist_id,
                        "resourceId": {"kind": "youtube#video", "videoId": video_id},
                    }
                },
            )
        )
        execute_with_backoff(request)

    def upload_caption(self, video_id: str, language: str, caption_file: Path) -> str:
        """Add one caption track (not a draft) and return its ID. Re-sending after a dropped
        connection could add the track twice, so only HTTP 429/5xx replies are retried."""
        try:
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise RuntimeError("YouTube API dependencies are not installed") from exc
        request = (
            self._service()
            .captions()
            .insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "language": language,
                        "name": "",  # the player then shows just the language
                        "isDraft": False,
                    }
                },
                media_body=MediaFileUpload(str(caption_file), mimetype="application/octet-stream"),
            )
        )
        response = execute_with_backoff(request)
        caption_id = response.get("id") if isinstance(response, dict) else None
        return caption_id or ""


def _status_code(exc: BaseException) -> int | None:
    code = getattr(getattr(exc, "resp", None), "status", None)
    if code is None:
        code = getattr(exc, "status_code", None)
    try:
        return int(code) if code is not None else None
    except (TypeError, ValueError):
        return None


def resumable_upload(
    request: Any,
    max_retries: int = MAX_RETRIES,
    sleep: Callable[[float], None] = time.sleep,
    on_progress: Callable[[int], None] | None = None,
) -> Any:
    """Send a resumable upload chunk by chunk.

    After a dropped connection or a retryable HTTP status, calling `next_chunk` again resumes
    the same upload session: the client asks YouTube how many bytes it holds and continues from
    there. YouTube creates the video only when the final chunk completes, so these retries cannot
    produce a duplicate. The retry budget resets whenever a chunk succeeds."""
    transport = _transport_errors()
    failures = 0
    response = None
    while response is None:
        try:
            status, response = request.next_chunk()
        except Exception as exc:
            code = _status_code(exc)
            retryable = code in RETRYABLE_STATUS if code is not None else isinstance(exc, transport)
            if not retryable:
                raise
            failures += 1
            if failures > max_retries:
                raise
            sleep(min(2 ** (failures - 1), MAX_DELAY))
            continue
        failures = 0
        sent = getattr(status, "resumable_progress", None)
        if on_progress is not None and isinstance(sent, int):
            on_progress(sent)
    return response


def execute_with_backoff(
    request: Any,
    attempts: int = MAX_RETRIES,
    retry_transport: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """Execute a single request, retrying 429/5xx responses. Dropped connections are retried
    only when `retry_transport` is set, i.e. when re-sending cannot duplicate a change."""
    transport = _transport_errors()
    for attempt in range(1, attempts + 1):
        try:
            return request.execute()
        except Exception as exc:
            code = _status_code(exc)
            if code is not None:
                retryable = code in RETRYABLE_STATUS
            else:
                retryable = retry_transport and isinstance(exc, transport)
            if not retryable or attempt == attempts:
                raise
            sleep(min(2 ** (attempt - 1), MAX_DELAY))
    raise AssertionError("unreachable")
