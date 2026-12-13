from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_cwd(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run every test from an empty directory, so a developer's own youtube-uploader.toml,
    state database or OAuth token in the project folder is never read."""
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))


@pytest.fixture
def content_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "science" / "black-holes"
    folder.mkdir(parents=True)
    (folder / "video.mp4").write_bytes(b"placeholder")
    (folder / "description.txt").write_text("A detailed description.", encoding="utf-8")
    (folder / "cover.jpg").write_bytes(b"placeholder")
    return folder
