from __future__ import annotations

import time
from pathlib import Path
from typing import Protocol


class UncertainUploadError(RuntimeError):
    """The video upload did not confirm success, but YouTube may still have created the video.
    Retrying blindly could create a duplicate."""


class YouTubeClient(Protocol):
    def authenticate(self) -> None: ...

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
    ) -> str: ...

    def upload_thumbnail(self, video_id: str, thumbnail: Path) -> None: ...

    def insert_playlist(self, video_id: str, playlist_id: str) -> None: ...


class YouTubeAdapter:
    def __init__(self, client_secrets_file: Path, token_file: Path):
        self.client_secrets_file = client_secrets_file
        self.token_file = token_file
        self._youtube = None

    def authenticate(self) -> None:
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError("YouTube OAuth dependencies are not installed") from exc

        scopes = [
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube",
        ]
        credentials = None
        if self.token_file.is_file():
            credentials = Credentials.from_authorized_user_file(str(self.token_file), scopes)
        if not credentials or not credentials.valid:
            if credentials and credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
            else:
                if not self.client_secrets_file.is_file():
                    raise RuntimeError(
                        f"YouTube client secrets file not found: {self.client_secrets_file}"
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
    ) -> str:
        try:
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise RuntimeError("YouTube API dependencies are not installed") from exc

        snippet = {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": "22",
            "defaultLanguage": language,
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
                media_body=MediaFileUpload(str(mp4), mimetype="video/mp4", resumable=True),
            )
        )
        try:
            response = _execute_with_backoff(request)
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
        _execute_with_backoff(request)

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
        _execute_with_backoff(request)


def _execute_with_backoff(request, attempts: int = 5):
    delay = 1
    last_error = None
    for _ in range(attempts):
        try:
            return request.execute()
        except Exception as exc:
            last_error = exc
            code = getattr(exc, "status_code", None)
            retryable = code in {429, 500, 502, 503, 504}
            if hasattr(exc, "resp") and getattr(exc.resp, "status", None) in {
                429,
                500,
                502,
                503,
                504,
            }:
                retryable = True
            if not retryable:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 16)
    raise RuntimeError(f"YouTube API retry limit exceeded: {last_error}")
