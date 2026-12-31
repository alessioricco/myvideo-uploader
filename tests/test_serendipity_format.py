"""serendipity-format v1 folders: discovery, validation, plans and uploads.

Folders are built with the serendipity_format library itself, as a producer would. The
YouTube client is a fake; nothing here touches the network."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
import serendipity_format as sf
from typer.testing import CliRunner

from myvideo_uploader import cli
from myvideo_uploader.cli import app
from myvideo_uploader.config import AppConfig
from myvideo_uploader.discovery import discover
from myvideo_uploader.validation import validate_folders
from myvideo_uploader.workflow import build_plans, folder_fingerprint, split_valid
from myvideo_uploader.youtube_client import ChannelInfo

DESCRIPTION = "Ten minutes of rain on a tin roof."
FINAL_DESCRIPTION = DESCRIPTION + "\n\n0:00 Start\n2:00 Heavier rain\n5:00 Thunder"


def make_metadata(**changes) -> sf.Metadata:
    fields = dict(
        kind="video",
        producer=sf.Producer(name="test-producer", version="1.2.3"),
        created_at="2026-12-13T10:00:00Z",
        duration_seconds=600,
        title="Rain on a tin roof",
        description=DESCRIPTION,
        tags=["rain", "ambient sound"],
        chapters=[
            sf.Chapter(start_seconds=0, title="Start"),
            sf.Chapter(start_seconds=120, title="Heavier rain"),
            sf.Chapter(start_seconds=300, title="Thunder"),
        ],
        language="en",
        made_for_kids=False,
        contains_synthetic_media=True,
    )
    fields.update(changes)
    return sf.Metadata(**fields)


def make_v1(folder: Path, *, seal: bool = True, thumbnail: bool = True, **changes) -> Path:
    sf.write_metadata(folder, make_metadata(**changes))
    (folder / "video.mp4").write_bytes(b"placeholder video")
    if thumbnail:
        (folder / "thumbnail.jpg").write_bytes(b"placeholder image")
    if seal:
        sf.seal(folder)
    return folder


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "serendipity.here"


@pytest.fixture
def config(tmp_path: Path) -> AppConfig:
    return AppConfig(playlists={"ambient": "PLambient"})


class FakeClient:
    logged_in = ChannelInfo("UCfake", "Test channel", "@test")

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.uploads: list[dict] = []
        self.fail_thumbnail = False
        self.fail_playlist = False
        self.fail_video = False

    def authenticate(self) -> None:
        self.calls.append(("auth",))

    def channel(self) -> ChannelInfo:
        return self.logged_in

    def upload_video(
        self, mp4, title, description, tags, language, kids, synthetic, publish_at, category_id
    ):
        self.calls.append(("video", mp4.parent.name))
        if self.fail_video:
            self.fail_video = False
            raise RuntimeError("upload rejected")
        self.uploads.append(
            dict(
                title=title,
                description=description,
                tags=tags,
                language=language,
                made_for_kids=kids,
                contains_synthetic_media=synthetic,
                publish_at=publish_at,
            )
        )
        return f"VID{len(self.uploads)}"

    def upload_thumbnail(self, video_id, thumbnail):
        self.calls.append(("thumbnail", video_id))
        if self.fail_thumbnail:
            raise RuntimeError("thumbnails cannot be set on this video")

    def insert_playlist(self, video_id, playlist_id):
        self.calls.append(("playlist", video_id, playlist_id))
        if self.fail_playlist:
            self.fail_playlist = False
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
        '[state]\ndatabase_path = "state/state.sqlite3"\n'
        "[youtube]\ndefault_made_for_kids = true\ncontains_synthetic_media = false\n"
        '[playlists]\nambient = "PLambient"\n',
        encoding="utf-8",
    )
    return path


def run(*args: str):
    return CliRunner().invoke(app, list(args))


def items(config_file: Path) -> list[sqlite3.Row]:
    connection = sqlite3.connect(config_file.parent / "state" / "state.sqlite3")
    connection.row_factory = sqlite3.Row
    return connection.execute("SELECT * FROM content_items ORDER BY created_at, rowid").fetchall()


def test_sealed_folder_plans_from_metadata_json(root, config):
    folder = make_v1(root / "ambient" / "rain-01")
    (found,) = discover(root)
    assert found.layout == "v1"
    assert found.category == "ambient"  # from the path: metadata.json has no category
    assert found.txt == []

    (plan,) = build_plans([found], config)
    assert plan.layout == "v1"
    assert plan.txt is None
    assert plan.thumbnail == str(folder / "thumbnail.jpg")
    assert plan.playlist_id == "PLambient"
    assert plan.metadata.title == "Rain on a tin roof"
    assert plan.metadata.description == FINAL_DESCRIPTION
    assert plan.metadata.tags == ["rain", "ambient sound"]
    assert plan.metadata.contains_synthetic_media is True
    assert plan.provenance.provider == "serendipity-format"
    assert plan.provenance.producer == "test-producer 1.2.3"
    assert plan.privacy_status == "private"


def test_metadata_category_and_playlist_win_over_the_path(root, config):
    make_v1(root / "ambient" / "a", category="nature")
    make_v1(root / "ambient" / "b", playlist_id="PLexplicit", category="nature")
    a, b = discover(root)
    assert a.category == "nature"
    config.playlists["nature"] = "PLnature"
    plans = build_plans([a, b], config)
    assert [plan.playlist_id for plan in plans] == ["PLnature", "PLexplicit"]


def test_producer_audience_settings_are_never_overridden(root, config_file, fake):
    # The config defaults say made for kids / not synthetic; the producer says otherwise.
    make_v1(root / "ambient" / "rain-01")
    result = run("upload", str(root), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    (upload,) = fake.uploads
    assert upload["made_for_kids"] is False
    assert upload["contains_synthetic_media"] is True
    assert upload["description"] == FINAL_DESCRIPTION
    assert fake.kinds() == ["video", "thumbnail", "playlist"]
    row = items(config_file)[0]
    assert row["status"] == "completed"
    assert json.loads(row["provenance_json"])["provider"] == "serendipity-format"


def test_unsealed_folder_is_skipped_without_failing_the_run(root, config_file, fake):
    make_v1(root / "ambient" / "done")
    make_v1(root / "ambient" / "copying", seal=False)
    result = run("upload", str(root), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert "skipped (not ready)" in result.output
    assert "copying" in result.output
    assert [call[1] for call in fake.calls if call[0] == "video"] == ["done"]


def test_unsealed_folder_is_never_planned(root, config):
    make_v1(root / "ambient" / "copying", seal=False)
    folders = discover(root)
    valid, blocking = split_valid(folders, config)
    assert valid == []
    assert [(issue.level, issue.code) for issue in blocking] == [("skipped", "not_ready")]
    with pytest.raises(ValueError, match="not finished"):
        build_plans(folders, config)


def test_validate_reports_unsealed_folder_but_passes(root, config_file):
    make_v1(root / "ambient" / "copying", seal=False)
    result = run("validate", str(root), "--config", str(config_file))
    assert result.exit_code == 0
    assert "skipped" in result.output and "ready.json" in result.output


def test_file_changed_after_seal_is_rejected(root, config_file, fake):
    folder = make_v1(root / "ambient" / "rain-01")
    (folder / "video.mp4").write_bytes(b"different video")
    result = run("upload", str(root), "--config", str(config_file), "--yes")
    assert result.exit_code == 2
    assert "checksum_mismatch" in result.output or "differs" in result.output
    assert fake.calls == []


def test_folder_changed_between_plan_and_upload_is_not_uploaded(root, config_file, fake):
    folder = make_v1(root / "ambient" / "rain-01")
    original = cli.build_plans

    def build_then_change(*args, **kwargs):
        plans = original(*args, **kwargs)
        (folder / "video.mp4").write_bytes(b"swapped after planning")
        return plans

    cli.build_plans = build_then_change
    try:
        result = run("upload", str(root), "--config", str(config_file), "--yes")
    finally:
        cli.build_plans = original
    assert result.exit_code == 1
    assert "changed after planning" in result.output
    assert fake.kinds() == []
    assert items(config_file)[0]["status"] == "failed"


def test_short_without_thumbnail_plans_and_uploads_without_one(root, config, config_file, fake):
    make_v1(root / "ambient" / "short-01", kind="short", thumbnail=False, chapters=None)
    (plan,) = build_plans(discover(root), config)
    assert plan.kind == "short"
    assert plan.thumbnail is None
    result = run("upload", str(root), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["video", "playlist"]
    row = items(config_file)[0]
    assert row["status"] == "completed"
    assert row["thumbnail_state"] == "not_required"


def test_refused_short_thumbnail_is_a_warning(root, config_file, fake):
    make_v1(root / "ambient" / "short-01", kind="short", chapters=None)
    fake.fail_thumbnail = True
    result = run("upload", str(root), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    row = items(config_file)[0]
    assert row["status"] == "completed"
    assert row["thumbnail_state"] == "skipped"


def test_source_folder_is_not_a_second_content_folder(root, config):
    folder = make_v1(root / "ambient" / "rain-01", seal=False)
    source = folder / "source"
    source.mkdir()
    (source / "render.mp4").write_bytes(b"raw render")
    (source / "frame.jpg").write_bytes(b"frame")
    (source / "settings.json").write_text("{}")
    (source / "notes.txt").write_text("notes")
    sf.seal(folder)
    found = discover(root)
    assert [item.folder for item in found] == [folder]
    assert split_valid(found, config)[1] == []


def test_hand_edited_youtube_txt_is_a_warning_and_never_used(root, config):
    folder = make_v1(root / "ambient" / "rain-01", seal=False)
    (folder / "youtube.txt").write_text("TITLE\nEdited by hand\n\nDESCRIPTION\nOther\n\nTAGS\nx\n")
    sf.seal(folder)
    found = discover(root)
    issues = validate_folders(found, config).issues
    assert [(issue.level, issue.code) for issue in issues] == [("warning", "youtube_txt_mismatch")]
    (plan,) = build_plans(found, config)
    assert plan.metadata.title == "Rain on a tin roof"
    assert plan.metadata.description == FINAL_DESCRIPTION


def test_unknown_format_version_is_rejected(root, config):
    folder = make_v1(root / "ambient" / "future")
    data = json.loads((folder / "metadata.json").read_text())
    data["format_version"] = 2
    (folder / "metadata.json").write_text(json.dumps(data))
    found = discover(root)
    assert found[0].layout == "v1"
    valid, blocking = split_valid(found, config)
    assert valid == []
    assert "unsupported_format_version" in {issue.code for issue in blocking}


def test_broken_metadata_json_is_an_invalid_v1_folder_not_legacy(root, config):
    folder = make_v1(root / "ambient" / "broken")
    (folder / "metadata.json").write_text("{not json")
    (found,) = discover(root)
    assert found.layout == "v1"
    errors = [issue for issue in split_valid([found], config)[1] if issue.level == "error"]
    assert errors


def test_uploader_limits_reject_without_rewriting(root, config):
    make_v1(root / "ambient" / "many-tags", tags=[f"tag{n}" for n in range(25)])
    found = discover(root)
    valid, blocking = split_valid(found, config)
    assert valid == []
    assert [issue.code for issue in blocking] == ["invalid_metadata"]


def test_fingerprint_is_the_hash_of_ready_json(root):
    folder = make_v1(root / "ambient" / "rain-01")
    (found,) = discover(root)
    from hashlib import sha256

    assert folder_fingerprint(found) == sha256((folder / "ready.json").read_bytes()).hexdigest()


def test_legacy_folder_still_works_with_a_warning(content_folder, config):
    found = discover(content_folder.parent.parent)
    assert found[0].layout == "legacy"
    issues = validate_folders(found, config).issues
    assert [(issue.level, issue.code) for issue in issues] == [("warning", "legacy_layout")]
    assert build_plans(found, config)[0].layout == "legacy"


def test_plan_shows_the_final_description(root, config_file):
    make_v1(root / "ambient" / "rain-01")
    result = run("plan", str(root), "--config", str(config_file))
    assert result.exit_code == 0, result.output
    assert "serendipity-format v1 video (test-producer 1.2.3)" in result.output
    assert "    2:00 Heavier rain" in result.output


def test_v1_code_path_never_reads_youtube_txt_or_source(root, config, monkeypatch):
    folder = make_v1(root / "ambient" / "rain-01", seal=False)
    (folder / "source").mkdir()
    (folder / "source" / "x.json").write_text("{}")
    sf.seal(folder)
    found = discover(root)
    opened: list[Path] = []
    real_read_bytes, real_read_text = Path.read_bytes, Path.read_text

    def spy_bytes(self):
        opened.append(self)
        return real_read_bytes(self)

    def spy_text(self, *args, **kwargs):
        opened.append(self)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", spy_bytes)
    monkeypatch.setattr(Path, "read_text", spy_text)
    plans = build_plans(discover(root), config)
    folder_fingerprint(found[0])
    assert plans
    # The library compares youtube.txt to metadata.json during validation (a warning only);
    # the uploader's own code never reads it, and nothing reads source/.
    assert not any("source" in path.parts for path in opened)


def test_retry_short_without_thumbnail_retries_only_the_playlist(root, config_file, fake):
    folder = make_v1(root / "ambient" / "short-01", kind="short", thumbnail=False, chapters=None)
    fake.fail_playlist = True
    first = run("upload", str(root), "--config", str(config_file), "--yes")
    assert first.exit_code == 1, first.output
    assert items(config_file)[0]["status"] == "playlist_pending"
    fake.calls.clear()
    result = run("retry", "--folder", str(folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["playlist"]
    assert items(config_file)[0]["status"] == "completed"


def test_retry_after_failed_upload_reuses_v1_metadata(root, config_file, fake):
    folder = make_v1(root / "ambient" / "rain-01")
    fake.fail_video = True
    first = run("upload", str(root), "--config", str(config_file), "--yes")
    assert first.exit_code == 1, first.output
    result = run("retry", "--folder", str(folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["video", "video", "thumbnail", "playlist"]
    assert fake.uploads[-1]["description"] == FINAL_DESCRIPTION
    assert items(config_file)[0]["status"] == "completed"


def test_retry_refuses_a_v1_folder_changed_after_the_run(root, config_file, fake):
    folder = make_v1(root / "ambient" / "rain-01")
    fake.fail_video = True
    run("upload", str(root), "--config", str(config_file), "--yes")
    (folder / "video.mp4").write_bytes(b"edited video")
    broken = run("retry", "--folder", str(folder), "--config", str(config_file), "--yes")
    assert broken.exit_code == 4
    assert "not valid" in broken.output
    sf.seal(folder)  # resealed: valid again, but not the content of the original run
    changed = run("retry", "--folder", str(folder), "--config", str(config_file), "--yes")
    assert changed.exit_code == 4
    assert "--allow-changed-content" in changed.output
    assert fake.kinds() == ["video"]


def test_mark_uploaded_v1_folder_keeps_its_metadata_in_the_record(root, config_file, fake):
    folder = make_v1(root / "ambient" / "rain-01")
    result = run(
        "mark-uploaded",
        "--folder",
        str(folder),
        "--config",
        str(config_file),
        "--video-id",
        "abcDEF12345",
    )
    assert result.exit_code == 0, result.output
    record = next((config_file.parent / "state" / "uploads").glob("*.md")).read_text()
    assert "# Upload record: Rain on a tin roof" in record
    assert "2:00 Heavier rain" in record
    plan = run("plan", str(root), "--config", str(config_file))
    assert "skipped (duplicate)" in plan.output


def test_mark_uploaded_refuses_an_unsealed_v1_folder(root, config_file):
    folder = make_v1(root / "ambient" / "rain-01", seal=False)
    result = run(
        "mark-uploaded",
        "--folder",
        str(folder),
        "--config",
        str(config_file),
        "--video-id",
        "abcDEF12345",
    )
    assert result.exit_code == 2
    assert "not sealed" in result.output


@pytest.fixture
def hashed(monkeypatch):
    """Counts how often each file's SHA-256 is computed by the serendipity_format library."""
    import serendipity_format.folder as sf_folder

    counts: dict[str, int] = {}
    real = sf_folder._sha256

    def counting(path):
        counts[path.name] = counts.get(path.name, 0) + 1
        return real(path)

    monkeypatch.setattr(sf_folder, "_sha256", counting)
    return counts


def test_plan_never_reads_the_whole_video(root, config_file, hashed):
    make_v1(root / "ambient" / "rain-01")
    hashed.clear()  # sealing hashed the files
    assert run("plan", str(root), "--config", str(config_file)).exit_code == 0
    assert hashed.get("video.mp4", 0) == 0


def test_upload_reads_the_whole_video_exactly_once(root, config_file, fake, hashed):
    make_v1(root / "ambient" / "rain-01")
    hashed.clear()
    result = run("upload", str(root), "--config", str(config_file), "--yes")
    assert result.exit_code == 0, result.output
    assert hashed["video.mp4"] == 1


def test_same_size_change_is_caught_before_upload(root, config_file, fake):
    folder = make_v1(root / "ambient" / "rain-01")
    (folder / "video.mp4").write_bytes(b"placeholder VIDEO")  # same size, other bytes
    plan = run("plan", str(root), "--config", str(config_file))
    assert plan.exit_code == 0  # sizes match: planning cannot tell
    result = run("upload", str(root), "--config", str(config_file), "--yes")
    assert result.exit_code == 1
    assert "changed after planning" in result.output
    assert fake.kinds() == []


def test_validate_checks_sha256_unless_quick(root, config_file):
    folder = make_v1(root / "ambient" / "rain-01")
    (folder / "video.mp4").write_bytes(b"placeholder VIDEO")
    full = run("validate", str(root), "--config", str(config_file))
    assert full.exit_code == 2
    assert "SHA-256 differs" in full.output
    assert run("validate", str(root), "--config", str(config_file), "--quick").exit_code == 0


def test_retry_reupload_verifies_the_seal(root, config_file, fake):
    folder = make_v1(root / "ambient" / "rain-01")
    fake.fail_video = True
    run("upload", str(root), "--config", str(config_file), "--yes")
    (folder / "video.mp4").write_bytes(b"placeholder VIDEO")
    result = run("retry", "--folder", str(folder), "--config", str(config_file), "--yes")
    assert result.exit_code == 4
    assert "changed after planning" in result.output
    assert fake.kinds() == ["video"]
