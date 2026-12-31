"""channel.md (serendipity-format SPEC 7): each folder tree's channel and playlist, read from
the configured content root down. The YouTube client is a fake; no network."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from test_serendipity_format import make_v1, run

from myvideo_uploader import cli
from myvideo_uploader.youtube_client import ChannelInfo

CHANNELS = {
    "@SerendipityHere": ChannelInfo("UCserendipity", "Serendipity Here", "@serendipityhere"),
    "@OtherChannel": ChannelInfo("UCother", "Other Channel", "@otherchannel"),
}


class FakeClient:
    """Signs in to whatever channel the profile expects, unless `wrong_login` is set."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.wrong_login = False
        self.expected: str | None = None

    def authenticate(self) -> None:
        self.calls.append(("auth", self.expected))

    def channel(self) -> ChannelInfo:
        if self.wrong_login:
            return ChannelInfo("UCwrong", "Wrong", "@wrong")
        return CHANNELS[self.expected]

    def upload_video(self, mp4, *args):
        self.calls.append(("video", mp4.parent.name))
        return f"VID{len([c for c in self.calls if c[0] == 'video'])}"

    def upload_thumbnail(self, video_id, thumbnail):
        self.calls.append(("thumbnail", video_id))

    def insert_playlist(self, video_id, playlist_id):
        self.calls.append(("playlist", video_id, playlist_id))

    def upload_caption(self, video_id, language, caption_file):
        return "CAP"

    def uploads(self) -> list[tuple]:
        """(channel signed in, folder) for each video, in order."""
        result, channel = [], None
        for call in self.calls:
            if call[0] == "auth":
                channel = call[1]
            elif call[0] == "video":
                result.append((channel, call[1]))
        return result

    def playlists(self) -> dict[str, str]:
        return {call[1]: call[2] for call in self.calls if call[0] == "playlist"}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeClient:
    client = FakeClient()

    def make(config, captions=False):
        client.expected = config.youtube.expected_channel
        return client

    monkeypatch.setattr(cli, "_make_client", make)
    return client


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "content"
    path.mkdir()
    return path


@pytest.fixture
def config_file(tmp_path: Path, root: Path) -> Path:
    path = tmp_path / "myvideo-uploader.toml"
    path.write_text(
        f"""
[state]
database_path = "state/state.sqlite3"

[content]
root = "{root.name}"

[channels.serendipity]
handle = "@SerendipityHere"
[channels.serendipity.playlists]
ambient = "PLserendipityAmbient"

[channels.other]
handle = "@OtherChannel"
[channels.other.playlists]
ambient = "PLotherAmbient"
""",
        encoding="utf-8",
    )
    return path


def runs(config_file: Path) -> list[sqlite3.Row]:
    connection = sqlite3.connect(config_file.parent / "state" / "state.sqlite3")
    connection.row_factory = sqlite3.Row
    return connection.execute("SELECT * FROM runs ORDER BY created_at, rowid").fetchall()


@pytest.fixture
def tree(root: Path) -> Path:
    """content/channel.md -> Serendipity; content/alien/channel.md -> the other channel."""
    (root / "channel.md").write_text("channel: @SerendipityHere\n", encoding="utf-8")
    make_v1(root / "ambient" / "rain-01")
    (root / "alien").mkdir()
    (root / "alien" / "channel.md").write_text(
        "channel: @otherchannel\nplaylist: https://www.youtube.com/playlist?list=PLalienFromFile\n",
        encoding="utf-8",
    )
    make_v1(root / "alien" / "probe-01", category="alien")
    return root


def test_one_run_uploads_each_folder_to_its_own_channel(tree, config_file, fake):
    result = run("upload", str(tree), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.uploads() == [("@OtherChannel", "probe-01"), ("@SerendipityHere", "rain-01")]
    assert fake.playlists() == {"VID1": "PLalienFromFile", "VID2": "PLserendipityAmbient"}
    assert [r["channel_name"] for r in runs(config_file)] == ["other", "serendipity"]
    assert "to channel(s) other, serendipity" in result.output


def test_plan_says_which_file_chose_the_channel(tree, config_file):
    result = run("plan", str(tree), "--config", str(config_file))
    assert result.exit_code == 0, result.output
    assert "channel: other" in result.output
    assert "chosen by: channel from alien/channel.md, playlist from alien/channel.md" in (
        result.output
    )
    assert "chosen by: channel from channel.md" in result.output


def test_files_above_a_single_folder_still_apply(tree, config_file, fake):
    folder = tree / "alien" / "probe-01"
    result = run("upload", str(folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.uploads() == [("@OtherChannel", "probe-01")]


def test_channel_option_leaves_out_folders_for_another_channel(tree, config_file, fake):
    args = ("upload", str(tree), "--config", str(config_file), "--yes")
    result = run(*args, "--channel", "serendipity")
    assert result.exit_code == 0, result.output
    assert fake.uploads() == [("@SerendipityHere", "rain-01")]
    assert "skipped (other channel)" in result.output
    assert "goes to channel other (alien/channel.md), not serendipity" in result.output


def test_channel_option_fills_in_where_no_file_names_one(root, config_file, fake):
    make_v1(root / "ambient" / "rain-01")
    result = run("upload", str(root), "--config", str(config_file), "--yes", "--channel", "other")
    assert result.exit_code == 0, result.output
    assert fake.uploads() == [("@OtherChannel", "rain-01")]
    assert fake.playlists() == {"VID1": "PLotherAmbient"}


def test_bad_line_blocks_the_folders_below_it(tree, config_file, fake):
    (tree / "alien" / "channel.md").write_text("chanel: @OtherChannel\n", encoding="utf-8")
    refused = run("upload", str(tree), "--config", str(config_file), "--yes")
    assert refused.exit_code == 2
    assert "invalid_channel_file" in refused.output
    assert fake.calls == []
    args = ("upload", str(tree), "--config", str(config_file), "--yes", "--skip-invalid")
    result = run(*args)
    assert result.exit_code == 2  # uploaded the rest, but reports the invalid folder
    assert fake.uploads() == [("@SerendipityHere", "rain-01")]
    validated = run("validate", str(tree), "--config", str(config_file), "--quick")
    assert validated.exit_code == 2
    assert "invalid_channel_file" in validated.output or "chanel" in validated.output


def test_unconfigured_handle_is_an_error(tree, config_file, fake):
    (tree / "alien" / "channel.md").write_text("channel: @Stranger\n", encoding="utf-8")
    result = run("upload", str(tree), "--config", str(config_file), "--yes")
    assert result.exit_code == 2
    assert "names channel @Stranger, which no [channels] profile" in result.output
    assert fake.calls == []


def test_metadata_playlist_wins_over_channel_md(tree, config_file, fake):
    folder = tree / "alien" / "probe-02"
    make_v1(folder, category="alien", playlist_id="PLfromMetadata1")
    run("upload", str(folder), "--config", str(config_file), "--yes")
    assert fake.playlists() == {"VID1": "PLfromMetadata1"}


def test_another_channel_does_not_inherit_the_playlist_above(root, config_file, fake):
    (root / "channel.md").write_text(
        "channel: @SerendipityHere\nplaylist: PLtopPlaylist01\n", encoding="utf-8"
    )
    (root / "alien").mkdir()
    (root / "alien" / "channel.md").write_text("channel: @OtherChannel\n", encoding="utf-8")
    make_v1(root / "alien" / "probe-01", category="alien")
    result = run("upload", str(root), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.playlists() == {}  # the other channel has no "alien" playlist either


def test_wrong_login_for_the_second_channel_stops_after_the_first(tree, config_file, fake):
    original = fake.channel

    def channel():
        if fake.expected == "@SerendipityHere":
            return ChannelInfo("UCwrong", "Wrong", "@wrong")
        return original()

    fake.channel = channel
    result = run("upload", str(tree), "--config", str(config_file), "--yes")
    assert result.exit_code == 3
    assert fake.uploads() == [("@OtherChannel", "probe-01")]
    assert "Summary: 1 completed" in result.output


def test_schedule_across_channels_is_refused(tree, config_file, fake):
    args = ("upload", str(tree), "--config", str(config_file), "--yes")
    result = run(*args, "--publish-at", "2099-01-01T10:00:00Z")
    assert result.exit_code == 2
    assert "schedule one channel at a time" in result.output
    assert fake.calls == []


def test_mark_uploaded_takes_the_channel_from_channel_md(tree, config_file):
    folder = tree / "alien" / "probe-01"
    args = ("mark-uploaded", "--folder", str(folder), "--video-id", "abcdefghijk")
    result = run(*args, "--config", str(config_file))
    assert result.exit_code == 0, result.output
    assert "on channel other" in result.output
    wrong = run(*args, "--config", str(config_file), "--channel", "serendipity")
    assert wrong.exit_code == 2
    assert "sends it to channel other" in wrong.output


def test_without_content_root_channel_md_is_not_read(tree, tmp_path, fake):
    path = tmp_path / "plain.toml"
    path.write_text(
        '[state]\ndatabase_path = "state/state.sqlite3"\n'
        '[channels.serendipity]\nhandle = "@SerendipityHere"\n',
        encoding="utf-8",
    )
    result = run("upload", str(tree), "--config", str(path), "--yes")
    assert result.exit_code == 2
    assert "no channel: pass --channel" in result.output
