from pathlib import Path

from youtube_uploader.config import AppConfig
from youtube_uploader.discovery import discover
from youtube_uploader.playlists import resolve_playlist


def test_playlist_mapping(content_folder: Path) -> None:
    config = AppConfig.model_validate({"playlists": {"science": "PLscience"}})
    folder = discover(content_folder, "science")[0]
    assert resolve_playlist(folder, config) == "PLscience"


def test_json_playlist_overrides_mapping(content_folder: Path) -> None:
    (content_folder / "override.json").write_text(
        '{"category":"science","playlist_id":"PLcustom"}',
        encoding="utf-8",
    )
    config = AppConfig.model_validate({"playlists": {"science": "PLscience"}})
    folder = discover(content_folder)[0]
    assert resolve_playlist(folder, config) == "PLcustom"
