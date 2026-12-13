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


def test_angle_brackets_in_override_are_rejected(content_folder: Path) -> None:
    (content_folder / "override.json").write_text(
        json.dumps({"title": "Big <news>"}), encoding="utf-8"
    )
    result = validate_folders(discover(content_folder, "science"))
    assert not result.valid
    assert any(issue.code == "forbidden_characters" for issue in result.issues)


def test_past_json_publish_at_warns_in_validation(content_folder: Path) -> None:
    (content_folder / "override.json").write_text(
        json.dumps({"publish_at": "2020-01-01T00:00:00Z"}), encoding="utf-8"
    )
    result = validate_folders(discover(content_folder, "science"))
    assert result.valid
    assert any(issue.code == "publish_at_in_past" for issue in result.issues)


def test_past_json_publish_at_blocks_planning(content_folder: Path) -> None:
    import pytest

    from youtube_uploader.config import AppConfig
    from youtube_uploader.workflow import build_plans

    (content_folder / "override.json").write_text(
        json.dumps({"publish_at": "2020-01-01T00:00:00Z"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="not in the future"):
        build_plans(discover(content_folder, "science"), AppConfig())


def test_validate_reports_metadata_problems_offline(content_folder: Path) -> None:
    from youtube_uploader.config import AppConfig

    tags = ", ".join(f"tag{i}" for i in range(25))
    (content_folder / "description.txt").write_text(
        f"TITLE\nT\n\nDESCRIPTION\nD\n\nTAGS\n{tags}\n", encoding="utf-8"
    )
    result = validate_folders(discover(content_folder, "science"), AppConfig())
    assert not result.valid
    assert any(issue.code == "invalid_metadata" for issue in result.issues)
