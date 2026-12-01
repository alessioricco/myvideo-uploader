import json
from pathlib import Path

from youtube_uploader.discovery import discover
from youtube_uploader.validation import validate_folders


def test_invalid_json_is_rejected(content_folder: Path) -> None:
    (content_folder / "override.json").write_text("{bad", encoding="utf-8")
    result = validate_folders(discover(content_folder))
    assert not result.valid
    assert any(issue.code == "invalid_json" for issue in result.issues)


def test_unknown_json_keys_warn(content_folder: Path) -> None:
    (content_folder / "override.json").write_text(
        json.dumps({"future_field": "value"}),
        encoding="utf-8",
    )
    result = validate_folders(discover(content_folder))
    assert result.valid
    assert any(issue.code == "unknown_json_keys" for issue in result.issues)


def test_explicit_category_resolves(content_folder: Path) -> None:
    folders = discover(content_folder, "science")
    assert folders[0].category == "science"
