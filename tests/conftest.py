from pathlib import Path

import pytest


@pytest.fixture
def content_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "science" / "black-holes"
    folder.mkdir(parents=True)
    (folder / "video.mp4").write_bytes(b"placeholder")
    (folder / "description.txt").write_text("A detailed description.", encoding="utf-8")
    (folder / "cover.jpg").write_bytes(b"placeholder")
    return folder
