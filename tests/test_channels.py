"""Channel profiles: --channel selection, per-channel tokens, playlists, dedup and retry."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from myvideo_uploader import cli
from myvideo_uploader.cli import app
from myvideo_uploader.youtube_client import ChannelInfo

SERENDIPITY = ChannelInfo("UCserendipity", "Serendipity Here", "@serendipityhere")
OTHER = ChannelInfo("UCother", "Other Channel", "@otherchannel")


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.logged_in = SERENDIPITY
        self.fail_thumbnail = False

    def authenticate(self) -> None:
        pass

    def channel(self) -> ChannelInfo:
        return self.logged_in

    def upload_video(self, mp4, *args):
        self.calls.append(("video", mp4.parent.name))
        return f"VID{len(self.calls)}"

    def upload_thumbnail(self, video_id, thumbnail):
        self.calls.append(("thumbnail", video_id))
        if self.fail_thumbnail:
            raise RuntimeError("thumbnail rejected")

    def insert_playlist(self, video_id, playlist_id):
        self.calls.append(("playlist", video_id, playlist_id))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeClient:
    client = FakeClient()
    client.configs = []

    def make(config, captions=False):
        client.configs.append(config)
        return client

    monkeypatch.setattr(cli, "_make_client", make)
    return client


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "myvideo-uploader.toml"
    path.write_text(
        """
[state]
database_path = "state/state.sqlite3"

[playlists]
science = "PLglobal"

[channels.serendipity]
handle = "@SerendipityHere"
category_id = "10"
[channels.serendipity.playlists]
science = "PLserendipity"

[channels.other]
handle = "@OtherChannel"
""",
        encoding="utf-8",
    )
    return path


def run(*args: str):
    return CliRunner().invoke(app, list(args))


def runs(config_file: Path) -> list[sqlite3.Row]:
    connection = sqlite3.connect(config_file.parent / "state" / "state.sqlite3")
    connection.row_factory = sqlite3.Row
    return connection.execute("SELECT * FROM runs ORDER BY created_at, rowid").fetchall()


def test_channel_is_required_when_profiles_exist(content_folder, config_file, fake):
    # Without channel.md files choosing one, every folder needs --channel.
    result = run("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 2
    assert "no channel: pass --channel" in result.output
    assert fake.calls == []


def test_unknown_channel_is_a_config_error(content_folder, config_file, fake):
    args = ("upload", str(content_folder), "--config", str(config_file), "--yes")
    result = run(*args, "--channel", "nope")
    assert result.exit_code == 3
    assert "serendipity" in result.output
    assert fake.calls == []


def test_upload_uses_the_profile(content_folder, config_file, fake):
    args = ("upload", str(content_folder), "--config", str(config_file), "--yes")
    result = run(*args, "--channel", "serendipity")
    assert result.exit_code == 0, result.output
    # Own playlist, never the global one; own token file; recorded on the run.
    assert ("playlist", "VID1", "PLserendipity") in fake.calls
    assert fake.configs[0].youtube.token_file == (
        config_file.parent / "state" / "tokens" / "serendipity.json"
    )
    run_row = runs(config_file)[0]
    assert (run_row["channel_name"], run_row["channel_id"]) == ("serendipity", "UCserendipity")


def test_profile_without_playlists_inserts_none(content_folder, config_file, fake):
    fake.logged_in = OTHER
    args = ("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert run(*args, "--channel", "other").exit_code == 0
    assert [call[0] for call in fake.calls] == ["video", "thumbnail"]


def test_wrong_login_for_profile_is_refused(content_folder, config_file, fake):
    token = config_file.parent / "state" / "tokens" / "serendipity.json"
    token.parent.mkdir(parents=True)
    token.write_text("{}")
    fake.logged_in = OTHER
    args = ("upload", str(content_folder), "--config", str(config_file), "--yes")
    result = run(*args, "--channel", "serendipity")
    assert result.exit_code == 3
    assert fake.calls == []
    assert not token.exists()  # the wrong sign-in is thrown away
    assert "pick @SerendipityHere" in result.output


def test_duplicates_are_per_channel(content_folder, config_file, fake):
    args = ("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert run(*args, "--channel", "serendipity").exit_code == 0
    again = run(*args, "--channel", "serendipity")
    assert "skipped (duplicate)" in again.output
    fake.logged_in = OTHER
    assert run(*args, "--channel", "other").exit_code == 0
    assert [call for call in fake.calls if call[0] == "video"] == [
        ("video", "black-holes"),
        ("video", "black-holes"),
    ]


def test_plan_shows_profile_playlist_and_category(content_folder, config_file, fake):
    result = run(
        "plan", str(content_folder), "--config", str(config_file), "--channel", "serendipity"
    )
    assert result.exit_code == 0, result.output
    assert "channel: serendipity" in result.output
    assert "playlist: PLserendipity" in result.output
    assert "youtube category: 10" in result.output
    assert fake.configs == []


def test_retry_goes_back_to_the_original_channel(content_folder, config_file, fake):
    fake.fail_thumbnail = True
    args = ("upload", str(content_folder), "--config", str(config_file), "--yes")
    assert run(*args, "--channel", "serendipity").exit_code == 1
    fake.fail_thumbnail = False
    retry = ("retry", "--folder", str(content_folder), "--config", str(config_file), "--yes")

    refused = run(*retry, "--channel", "other")
    assert refused.exit_code == 2
    assert "serendipity" in refused.output

    fake.logged_in = ChannelInfo("UCimpostor", "Impostor", "@serendipityhere")
    assert run(*retry).exit_code == 3  # same handle, different channel ID

    fake.logged_in = SERENDIPITY
    result = run(*retry)
    assert result.exit_code == 0, result.output
    assert fake.configs[-1].active_channel == "serendipity"
    assert fake.calls[-1] == ("thumbnail", "VID1")
