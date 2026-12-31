"""Live upload and retry paths, exercised through the CLI with a fake YouTube client."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from myvideo_uploader import cli
from myvideo_uploader.cli import app
from myvideo_uploader.workflow import retry_blocker
from myvideo_uploader.youtube_client import ChannelInfo, UncertainUploadError

FUTURE = "2099-01-01T10:00:00Z"


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail_video: BaseException | None = None
        self.fail_thumbnail = False
        self.fail_playlist = False
        self.category_ids: list[str] = []

    def authenticate(self) -> None:
        self.calls.append(("auth",))

    def channel(self) -> ChannelInfo:
        return self.logged_in

    logged_in = ChannelInfo("UCfake", "Serendipity Here", "@serendipityhere")

    def upload_video(
        self, mp4, title, description, tags, language, kids, synthetic, publish_at, category_id
    ):
        self.calls.append(("video", mp4.parent.name, title, publish_at))
        self.category_ids.append(category_id)
        if self.fail_video is not None:
            error, self.fail_video = self.fail_video, None
            raise error
        return f"VID{sum(call[0] == 'video' for call in self.calls)}"

    def upload_thumbnail(self, video_id, thumbnail):
        self.calls.append(("thumbnail", video_id))
        if self.fail_thumbnail:
            raise RuntimeError("thumbnail rejected")

    def insert_playlist(self, video_id, playlist_id):
        self.calls.append(("playlist", video_id, playlist_id))
        if self.fail_playlist:
            raise RuntimeError("playlist not found")

    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls if call[0] != "auth"]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeClient:
    client = FakeClient()
    monkeypatch.setattr(cli, "_make_client", lambda config, captions=False: client)
    return client


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "myvideo-uploader.toml"
    path.write_text(
        '[state]\ndatabase_path = "state/state.sqlite3"\n[playlists]\nscience = "PLscience"\n',
        encoding="utf-8",
    )
    return path


def run(*args: str):
    return CliRunner().invoke(app, list(args))


def items(config_file: Path) -> list[sqlite3.Row]:
    connection = sqlite3.connect(config_file.parent / "state" / "state.sqlite3")
    connection.row_factory = sqlite3.Row
    return connection.execute("SELECT * FROM content_items ORDER BY created_at, rowid").fetchall()


def test_live_upload_requires_yes_and_makes_no_calls(content_folder, config_file, fake):
    result = run("upload", str(content_folder), "--config", str(config_file))
    assert result.exit_code == 2
    assert fake.calls == []
    assert not (config_file.parent / "state").exists()


def test_upload_completes_all_stages(content_folder, config_file, fake):
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["video", "thumbnail", "playlist"]
    row = items(config_file)[0]
    assert row["status"] == "completed"
    assert row["youtube_video_id"] == "VID1"
    assert row["playlist_state"] == "inserted"


def test_second_upload_of_same_folder_is_skipped(content_folder, config_file, fake):
    assert run("upload", str(content_folder), "--config", str(config_file), "--yes").exit_code == 0
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0
    assert "skipped (duplicate)" in result.output
    assert fake.kinds().count("video") == 1


def test_moved_identical_content_is_skipped(content_folder, config_file, fake):
    assert run("upload", str(content_folder), "--config", str(config_file), "--yes").exit_code == 0
    moved = content_folder.parent / "renamed-copy"
    moved.mkdir()
    for item in content_folder.iterdir():
        (moved / item.name).write_bytes(item.read_bytes())
    result = run("upload", str(moved), "--config", str(config_file), "--yes", "--category", "x")
    assert "skipped (duplicate)" in result.output
    assert fake.kinds().count("video") == 1


def test_dry_run_reports_duplicates_without_calls(content_folder, config_file, fake):
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    fake.calls.clear()
    result = run("upload", str(content_folder), "--config", str(config_file), "--dry-run")
    assert result.exit_code == 0
    assert "skipped (duplicate)" in result.output
    assert fake.calls == []


def test_schedule_skips_already_uploaded_folders(tmp_path, config_file, fake):
    root = tmp_path / "content"
    for name in ("a", "b"):
        folder = root / "science" / name
        folder.mkdir(parents=True)
        (folder / "v.mp4").write_bytes(name.encode())
        (folder / "d.txt").write_text(name)
        (folder / "t.jpg").write_bytes(b"x")
    run("upload", str(root / "science" / "a"), "--config", str(config_file), "--yes")
    result = run("plan", str(root), "--config", str(config_file), "--publish-at", FUTURE, "--json")
    assert result.exit_code == 0, result.output
    assert '"publish_at": "2099-01-01T10:00:00Z"' in result.output
    assert "/a" in result.output.split('"skipped_duplicates"')[1]


def test_thumbnail_failure_still_inserts_playlist_then_retry_only_thumbnail(
    content_folder, config_file, fake
):
    fake.fail_thumbnail = True
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 1
    assert fake.kinds() == ["video", "thumbnail", "playlist"]
    row = items(config_file)[0]
    assert row["status"] == "thumbnail_pending"
    assert datetime.fromisoformat(row["failed_at"])  # a real timestamp, not SQL text

    fake.fail_thumbnail = False
    fake.calls.clear()
    result = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["thumbnail"]
    assert items(config_file)[0]["status"] == "completed"


def test_playlist_failure_retries_only_playlist(content_folder, config_file, fake):
    fake.fail_playlist = True
    assert run("upload", str(content_folder), "--config", str(config_file), "--yes").exit_code == 1
    assert items(config_file)[0]["status"] == "playlist_pending"

    fake.fail_playlist = False
    fake.calls.clear()
    result = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["playlist"]


def test_uncertain_upload_blocks_retry_and_upload_until_override(content_folder, config_file, fake):
    fake.fail_video = UncertainUploadError("connection reset")
    result = run(
        "upload", str(content_folder), "--config", str(config_file), "--yes",
        "--publish-at", FUTURE,
    )  # fmt: skip
    assert result.exit_code == 4
    assert items(config_file)[0]["status"] == "uncertain"

    fake.calls.clear()
    again = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert "skipped (duplicate)" in again.output
    blocked = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert blocked.exit_code == 4
    assert fake.kinds() == []

    allowed = run(
        "retry", "--folder", str(content_folder), "--config", str(config_file), "--yes",
        "--allow-uncertain-retry",
    )  # fmt: skip
    assert allowed.exit_code == 0, allowed.output
    video_call = next(call for call in fake.calls if call[0] == "video")
    assert video_call[2] == "Black Holes"  # stored metadata reused
    assert video_call[3] == "2099-01-01T10:00:00+00:00"  # stored schedule reused


def test_ctrl_c_during_upload_marks_uncertain(content_folder, config_file, fake):
    fake.fail_video = KeyboardInterrupt()
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 4
    assert items(config_file)[0]["status"] == "uncertain"
    connection = sqlite3.connect(config_file.parent / "state" / "state.sqlite3")
    assert connection.execute("SELECT status FROM runs").fetchone()[0] == "interrupted"


def test_rejected_upload_retries_without_override(content_folder, config_file, fake):
    fake.fail_video = RuntimeError("400 invalid title")
    assert run("upload", str(content_folder), "--config", str(config_file), "--yes").exit_code == 1
    assert items(config_file)[0]["status"] == "failed"
    fake.calls.clear()
    result = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["video", "thumbnail", "playlist"]


def test_changed_content_blocks_retry(content_folder, config_file, fake):
    fake.fail_thumbnail = True
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    fake.fail_thumbnail = False
    (content_folder / "cover.jpg").write_bytes(b"different image")
    fake.calls.clear()
    blocked = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert blocked.exit_code == 4
    assert fake.kinds() == []
    allowed = run(
        "retry", "--folder", str(content_folder), "--config", str(config_file), "--yes",
        "--allow-changed-content",
    )  # fmt: skip
    assert allowed.exit_code == 0
    assert fake.kinds() == ["thumbnail"]


def test_retry_of_completed_run_does_nothing(content_folder, config_file, fake):
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    fake.calls.clear()
    result = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0
    assert "Nothing to retry" in result.output
    assert fake.calls == []


def test_retry_blocks_when_stored_schedule_has_passed():
    item = {"youtube_video_id": None, "status": "failed", "publish_at": "2026-01-01T00:00:00+00:00"}
    now = datetime(2026, 6, 1, tzinfo=UTC)
    assert "has passed" in (retry_blocker(item, allow_uncertain=False, now=now) or "")


def test_invalid_folder_blocks_batch_unless_skip_invalid(tmp_path, config_file, fake):
    root = tmp_path / "content"
    good = root / "science" / "good"
    bad = root / "science" / "bad"
    for folder in (good, bad):
        folder.mkdir(parents=True)
        (folder / "v.mp4").write_bytes(folder.name.encode())
        (folder / "t.jpg").write_bytes(b"x")
    (good / "d.txt").write_text("good")

    blocked = run("upload", str(root), "--config", str(config_file), "--yes")
    assert blocked.exit_code == 2
    assert fake.calls == []

    result = run("upload", str(root), "--config", str(config_file), "--yes", "--skip-invalid")
    assert result.exit_code == 2  # valid folder uploaded, invalid one still reported
    assert [call[1] for call in fake.calls if call[0] == "video"] == ["good"]
    assert "skipped (invalid)" in result.output


def test_auth_failure_exits_3_before_state(content_folder, config_file, fake):
    def broken() -> None:
        raise RuntimeError("client secrets missing")

    fake.authenticate = broken  # type: ignore[method-assign]
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 3
    assert not (config_file.parent / "state").exists()


def test_upload_records_metadata_provenance(content_folder, config_file, fake):
    import json

    assert run("upload", str(content_folder), "--config", str(config_file), "--yes").exit_code == 0
    provenance = json.loads(items(config_file)[0]["provenance_json"])
    assert provenance["provider"] == "offline"
    assert provenance["generated_at"]


def test_youtube_category_id_is_configurable_per_category(content_folder, config_file, fake):
    config_file.write_text(
        config_file.read_text(encoding="utf-8")
        + '[youtube]\ncategory_id = "27"\n[youtube.category_ids]\nscience = "28"\n',
        encoding="utf-8",
    )
    assert run("upload", str(content_folder), "--config", str(config_file), "--yes").exit_code == 0
    assert fake.category_ids == ["28"]


def test_non_numeric_category_id_is_a_config_error(content_folder, config_file, fake):
    config_file.write_text(
        config_file.read_text(encoding="utf-8") + '[youtube]\ncategory_id = "Science"\n',
        encoding="utf-8",
    )
    result = run("validate", str(content_folder), "--config", str(config_file))
    assert result.exit_code == 3
    assert fake.calls == []


def test_retry_reuses_stored_category_id(content_folder, config_file, fake):
    fake.fail_video = RuntimeError("rejected")
    config_file.write_text(
        config_file.read_text(encoding="utf-8") + '[youtube]\ncategory_id = "27"\n',
        encoding="utf-8",
    )
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    config_file.write_text(
        config_file.read_text(encoding="utf-8").replace('"27"', '"10"'), encoding="utf-8"
    )
    result = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.category_ids == ["27", "27"]


def test_upload_shows_the_logged_in_channel(content_folder, config_file, fake):
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0
    assert "YouTube channel: Serendipity Here (@serendipityhere, UCfake)" in result.output


@pytest.mark.parametrize("expected", ["@SerendipityHere", "serendipityhere", "UCfake"])
def test_expected_channel_match_allows_upload(content_folder, config_file, fake, expected):
    config_file.write_text(
        config_file.read_text(encoding="utf-8") + f'[youtube]\nexpected_channel = "{expected}"\n',
        encoding="utf-8",
    )
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds()[0] == "video"


def test_wrong_channel_refuses_before_any_upload(content_folder, config_file, fake):
    config_file.write_text(
        config_file.read_text(encoding="utf-8") + '[youtube]\nexpected_channel = "@Other"\n',
        encoding="utf-8",
    )
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 3
    assert "Refusing" in result.output
    assert fake.kinds() == []
    assert not (config_file.parent / "state").exists()
