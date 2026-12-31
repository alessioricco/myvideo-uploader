"""Readable upload records and the `forget` command. YouTube is a fake client."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from test_upload_retry import FakeClient, items, run

from myvideo_uploader import cli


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


def records(config_file: Path) -> list[Path]:
    folder = config_file.parent / "state" / "uploads"
    return sorted(folder.glob("*.md")) if folder.is_dir() else []


def count(config_file: Path, table: str) -> int:
    connection = sqlite3.connect(config_file.parent / "state" / "state.sqlite3")
    return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_upload_writes_a_readable_record_outside_the_content_folder(
    content_folder, config_file, fake
):
    before = sorted(p.name for p in content_folder.iterdir())
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert "Upload records:" in result.output
    assert sorted(p.name for p in content_folder.iterdir()) == before  # folder untouched

    (record,) = records(config_file)
    assert record.name.endswith(".md") and "black-holes" in record.name
    text = record.read_text()
    assert "| Status | completed |" in text
    assert "| Video ID | VID1 |" in text
    assert "https://studio.youtube.com/video/VID1/edit" in text
    assert "| Upload time |" in text
    assert "| Video file size | 11 B |" in text
    assert "| Playlist | PLscience |" in text
    assert "| video_upload | success |" in text


def test_retry_rewrites_the_same_record(content_folder, config_file, fake):
    fake.fail_thumbnail = True
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    (record,) = records(config_file)
    assert "| Status | thumbnail_pending |" in record.read_text()
    fake.fail_thumbnail = False
    result = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert records(config_file) == [record]
    assert "| Status | completed |" in record.read_text()


def test_failed_upload_is_recorded_without_a_video(content_folder, config_file, fake):
    fake.fail_video = RuntimeError("quota exceeded")
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    text = records(config_file)[0].read_text()
    assert "| Status | failed |" in text
    assert "none (no video was confirmed on YouTube)" in text
    assert "quota exceeded" in text


def test_record_failure_never_fails_the_upload(content_folder, config_file, fake):
    (config_file.parent / "state").mkdir()
    (config_file.parent / "state" / "uploads").write_text("a file, not a folder")
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert items(config_file)[0]["status"] == "completed"


def test_uploads_dir_is_configurable(content_folder, tmp_path, fake):
    config_file = tmp_path / "custom.toml"
    config_file.write_text(
        '[state]\ndatabase_path = "state/state.sqlite3"\nuploads_dir = "receipts"\n'
    )
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert len(list((tmp_path / "receipts").glob("*.md"))) == 1


def test_forget_without_yes_only_shows(content_folder, config_file, fake):
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    result = run("forget", "--folder", str(content_folder), "--config", str(config_file))
    assert result.exit_code == 0
    assert "Would remove 1 record(s)" in result.output
    assert "VID1" in result.output
    assert count(config_file, "content_items") == 1


def test_forget_allows_uploading_again(content_folder, config_file, fake):
    run("upload", str(content_folder), "--config", str(config_file), "--yes")
    result = run("forget", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert "stay on YouTube: VID1" in result.output
    assert count(config_file, "content_items") == 0
    assert count(config_file, "events") == 0
    assert count(config_file, "runs") == 0
    (record,) = records(config_file)
    assert "Forgotten" in record.read_text()  # kept: it holds the old video ID
    assert content_folder.is_dir() and any(content_folder.iterdir())

    again = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert again.exit_code == 0, again.output
    assert "skipped (duplicate)" not in again.output
    assert fake.kinds().count("video") == 2
    assert fake.calls.count(("auth",)) == 2  # forget itself never logged in


def test_forget_keeps_other_folders_and_their_run(tmp_path, config_file, fake):
    root = tmp_path / "content" / "science"
    for name in ("a", "b"):
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "v.mp4").write_bytes(name.encode())
        (folder / "d.txt").write_text(name)
        (folder / "t.jpg").write_bytes(b"x")
    run("upload", str(root), "--config", str(config_file), "--yes")
    run("forget", "--folder", str(root / "a"), "--config", str(config_file), "--yes")
    assert [Path(row["folder_path"]).name for row in items(config_file)] == ["b"]
    assert count(config_file, "runs") == 1


def test_forget_with_channel_only_touches_that_channel(content_folder, tmp_path, fake):
    config_file = tmp_path / "channels.toml"
    config_file.write_text(
        '[state]\ndatabase_path = "state/state.sqlite3"\n'
        '[channels.one]\nhandle = "@serendipityhere"\n'
        '[channels.two]\nhandle = "@serendipityhere"\n'
    )
    for name in ("one", "two"):
        args = ("upload", str(content_folder), "--config", str(config_file), "--yes")
        assert run(*args, "--channel", name).exit_code == 0
    result = run(
        "forget",
        "--folder",
        str(content_folder),
        "--config",
        str(config_file),
        "--channel",
        "one",
        "--yes",
    )
    assert result.exit_code == 0, result.output
    assert count(config_file, "content_items") == 1


def test_forget_with_nothing_recorded(content_folder, config_file):
    result = run("forget", "--folder", str(content_folder), "--config", str(config_file))
    assert result.exit_code == 0
    assert "No records" in result.output
    assert not (config_file.parent / "state").exists()


@pytest.mark.parametrize(
    "command",
    ["discover", "validate", "plan", "upload", "status", "retry", "forget", "mark-uploaded"],
)
def test_every_command_has_short_help(command):
    result = run(command, "-h")
    assert result.exit_code == 0
    assert "Usage:" in result.output
    assert "--help" in result.output and "-h" in result.output


def test_top_level_short_help():
    result = run("-h")
    assert result.exit_code == 0
    assert "forget" in result.output


def test_mark_uploaded_makes_upload_skip_the_folder(content_folder, config_file, fake):
    result = run(
        "mark-uploaded",
        "--folder",
        str(content_folder),
        "--config",
        str(config_file),
        "--video-id",
        "https://youtu.be/abcDEF12345?si=x",
    )
    assert result.exit_code == 0, result.output
    assert "as video abcDEF12345" in result.output
    (row,) = items(config_file)
    assert row["status"] == "completed" and row["youtube_video_id"] == "abcDEF12345"
    text = records(config_file)[0].read_text()
    assert "by hand; recorded with mark-uploaded" in text

    upload = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert "skipped (duplicate)" in upload.output
    assert fake.kinds() == []
    status = run("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert "Nothing to retry" in status.output


def test_mark_uploaded_refuses_twice_and_forget_undoes_it(content_folder, config_file):
    args = ("mark-uploaded", "--folder", str(content_folder), "--config", str(config_file))
    assert run(*args, "--video-id", "abcDEF12345").exit_code == 0
    again = run(*args, "--video-id", "zzzDEF12345")
    assert again.exit_code == 2
    assert "already recorded as video abcDEF12345" in again.output
    run("forget", "--folder", str(content_folder), "--config", str(config_file), "--yes")
    assert run(*args, "--video-id", "zzzDEF12345").exit_code == 0


@pytest.mark.parametrize(
    "value",
    [
        "abcDEF12345",
        "https://www.youtube.com/watch?v=abcDEF12345&t=3",
        "https://youtube.com/shorts/abcDEF12345",
        "https://studio.youtube.com/video/abcDEF12345/edit",
    ],
)
def test_video_id_from_links(value):
    from myvideo_uploader.workflow import parse_video_id

    assert parse_video_id(value) == "abcDEF12345"


def test_mark_uploaded_rejects_a_bad_id(content_folder, config_file):
    result = run(
        "mark-uploaded",
        "--folder",
        str(content_folder),
        "--config",
        str(config_file),
        "--video-id",
        "not-an-id",
    )
    assert result.exit_code == 2
    assert "Not a YouTube video ID" in result.output
    assert not (config_file.parent / "state").exists()


def test_mark_uploaded_needs_a_channel_when_channels_are_configured(content_folder, tmp_path):
    config_file = tmp_path / "channels.toml"
    config_file.write_text(
        '[state]\ndatabase_path = "state/state.sqlite3"\n[channels.one]\nhandle = "@x"\n'
    )
    args = ("mark-uploaded", "--folder", str(content_folder), "--config", str(config_file))
    assert run(*args, "--video-id", "abcDEF12345").exit_code == 3
    assert run(*args, "--video-id", "abcDEF12345", "--channel", "one").exit_code == 0
