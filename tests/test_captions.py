"""Caption tracks from a v1 folder's captions/: plan, upload, retry. The YouTube client is a
fake; nothing here touches the network."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import serendipity_format as sf
from test_serendipity_format import FakeClient, items, make_v1, run

from myvideo_uploader import cli

VTT = "WEBVTT\n\n00:00.000 --> 00:02.000\nRain begins.\n"
SRT = "1\n00:00:00,000 --> 00:00:02,000\nComeça a chover.\n"


class HttpRefusal(Exception):
    """Looks like googleapiclient's HttpError: YouTube answered, so no track was added."""

    def __init__(self, status: int = 400):
        super().__init__(f"HTTP {status}")
        self.resp = SimpleNamespace(status=status)


class CaptionClient(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.caption_failures: dict[str, list[Exception]] = {}
        self.permission_asked: list[bool] = []  # per run: was the captions permission asked

    def upload_caption(self, video_id, language, caption_file):
        self.calls.append(("caption", video_id, language, caption_file.name))
        failures = self.caption_failures.get(language)
        if failures:
            raise failures.pop(0)
        return f"CAP-{language}"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "serendipity.here"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> CaptionClient:
    client = CaptionClient()

    def make(config, captions=False):
        client.permission_asked.append(captions)
        return client

    monkeypatch.setattr(cli, "_make_client", make)
    return client


def make_config(tmp_path: Path, captions: bool) -> Path:
    path = tmp_path / "myvideo-uploader.toml"
    path.write_text(
        '[state]\ndatabase_path = "state/state.sqlite3"\n'
        f"[youtube]\nupload_captions = {'true' if captions else 'false'}\n"
        '[playlists]\nambient = "PLambient"\n',
        encoding="utf-8",
    )
    return path


@pytest.fixture
def config_on(tmp_path: Path) -> Path:
    return make_config(tmp_path, captions=True)


def make_captioned(folder: Path) -> Path:
    make_v1(folder, seal=False)
    (folder / "captions").mkdir()
    (folder / "captions" / "en.vtt").write_text(VTT, encoding="utf-8")
    (folder / "captions" / "pt-BR.srt").write_text(SRT, encoding="utf-8")
    sf.seal(folder)
    return folder


def tracks(config_file: Path) -> dict:
    return json.loads(items(config_file)[0]["captions_json"])


def test_plan_lists_captions_but_leaves_them_out_while_off(root, tmp_path):
    make_captioned(root / "ambient" / "rain-01")
    config_off = make_config(tmp_path, captions=False)
    shown = run("plan", str(root), "--config", str(config_off))
    assert shown.exit_code == 0, shown.output
    assert "en.vtt, pt-BR.srt (not uploaded: [youtube] upload_captions is off)" in shown.output
    planned = run("plan", str(root), "--config", str(config_off), "--json")
    assert json.loads(planned.output)["plans"][0]["captions"] == {}


def test_captions_are_on_by_default(root, tmp_path, fake):
    make_captioned(root / "ambient" / "rain-01")
    path = tmp_path / "default.toml"
    path.write_text('[state]\ndatabase_path = "state/state.sqlite3"\n', encoding="utf-8")
    result = run("upload", str(root), "--config", str(path), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds().count("caption") == 2
    assert fake.permission_asked == [True]


def test_upload_sends_each_caption_after_the_thumbnail(root, config_on, fake):
    make_captioned(root / "ambient" / "rain-01")
    shown = run("plan", str(root), "--config", str(config_on))
    assert "captions: en, pt-BR" in shown.output
    result = run("upload", str(root), "--config", str(config_on), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["video", "thumbnail", "caption", "caption", "playlist"]
    languages = [(call[2], call[3]) for call in fake.calls if call[0] == "caption"]
    assert languages == [("en", "en.vtt"), ("pt-BR", "pt-BR.srt")]
    assert items(config_on)[0]["status"] == "completed"
    assert tracks(config_on) == {
        "en": {"caption_id": "CAP-en", "file": "en.vtt", "state": "uploaded"},
        "pt-BR": {"caption_id": "CAP-pt-BR", "file": "pt-BR.srt", "state": "uploaded"},
    }
    status = run("status", "--config", str(config_on))
    assert "captions=en:uploaded,pt-BR:uploaded" in status.output
    record = next((config_on.parent / "state" / "uploads").glob("*.md")).read_text()
    assert "| Captions | en (uploaded), pt-BR (uploaded) |" in record


def test_upload_without_captions_folder_has_no_caption_stage(root, config_on, fake):
    make_v1(root / "ambient" / "rain-01")
    result = run("upload", str(root), "--config", str(config_on), "--yes")
    assert result.exit_code == 0, result.output
    assert "caption" not in fake.kinds()
    assert items(config_on)[0]["captions_json"] is None
    assert fake.permission_asked == [False]  # no new sign-in for a run without captions


def test_refused_caption_is_retried_alone(root, config_on, fake):
    folder = make_captioned(root / "ambient" / "rain-01")
    fake.caption_failures["pt-BR"] = [HttpRefusal(400)]
    first = run("upload", str(root), "--config", str(config_on), "--yes")
    assert first.exit_code == 1, first.output
    assert items(config_on)[0]["status"] == "captions_pending"
    assert tracks(config_on)["pt-BR"]["state"] == "failed"
    assert fake.kinds()[-1] == "playlist"  # the playlist does not wait for captions

    preview = run("retry", "--folder", str(folder), "--config", str(config_on), "--dry-run")
    assert "would retry captions pt-BR" in preview.output
    fake.calls.clear()
    result = run("retry", "--folder", str(folder), "--config", str(config_on), "--yes")
    assert result.exit_code == 0, result.output
    assert [c for c in fake.calls if c[0] != "auth"] == [("caption", "VID1", "pt-BR", "pt-BR.srt")]
    assert items(config_on)[0]["status"] == "completed"


def test_unconfirmed_caption_needs_the_operator_before_a_retry(root, config_on, fake):
    folder = make_captioned(root / "ambient" / "rain-01")
    fake.caption_failures["en"] = [ConnectionError("connection reset")]
    first = run("upload", str(root), "--config", str(config_on), "--yes")
    assert first.exit_code == 1, first.output
    assert tracks(config_on)["en"]["state"] == "uncertain"

    fake.calls.clear()
    held = run("retry", "--folder", str(folder), "--config", str(config_on), "--yes")
    assert held.exit_code != 0
    assert "--allow-uncertain-retry" in held.output
    assert fake.kinds() == []
    assert items(config_on)[0]["status"] == "captions_pending"

    allowed = run(
        "retry",
        "--folder",
        str(folder),
        "--config",
        str(config_on),
        "--yes",
        "--allow-uncertain-retry",
    )
    assert allowed.exit_code == 0, allowed.output
    assert [c for c in fake.calls if c[0] != "auth"] == [("caption", "VID1", "en", "en.vtt")]
    assert items(config_on)[0]["status"] == "completed"


def test_retry_does_not_send_captions_once_turned_off(root, config_on, fake, tmp_path):
    folder = make_captioned(root / "ambient" / "rain-01")
    fake.caption_failures["en"] = [HttpRefusal(500)]
    run("upload", str(root), "--config", str(config_on), "--yes")
    config_off = make_config(tmp_path, captions=False)
    fake.calls.clear()
    result = run("retry", "--folder", str(folder), "--config", str(config_off), "--yes")
    assert result.exit_code != 0
    assert "upload_captions is off" in result.output
    assert fake.kinds() == []


def test_reupload_after_a_failed_video_sends_every_caption(root, config_on, fake):
    folder = make_captioned(root / "ambient" / "rain-01")
    fake.fail_video = True
    run("upload", str(root), "--config", str(config_on), "--yes")
    result = run("retry", "--folder", str(folder), "--config", str(config_on), "--yes")
    assert result.exit_code == 0, result.output
    assert fake.kinds() == ["video", "video", "thumbnail", "caption", "caption", "playlist"]
    assert {t["state"] for t in tracks(config_on).values()} == {"uploaded"}
