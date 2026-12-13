from pathlib import Path

from youtube_uploader.config import AppConfig
from youtube_uploader.discovery import discover
from youtube_uploader.metadata import deterministic_metadata, validate_metadata
from youtube_uploader.models import GeneratedMetadata


def test_deterministic_metadata(content_folder: Path) -> None:
    folder = discover(content_folder)[0]
    metadata = deterministic_metadata(folder, AppConfig())
    assert metadata.title == "Black Holes"
    assert metadata.description == "A detailed description."


def test_json_overrides_have_precedence(content_folder: Path) -> None:
    (content_folder / "override.json").write_text(
        '{"title":"Override","description":"Custom text","tags":["x"],'
        '"language":"it","made_for_kids":true}',
        encoding="utf-8",
    )
    folder = discover(content_folder)[0]
    metadata = deterministic_metadata(folder, AppConfig())
    assert metadata.title == "Override"
    assert metadata.description == "Custom text"
    assert metadata.tags == ["x"]
    assert metadata.language == "it"
    assert metadata.made_for_kids is True


def test_malformed_metadata_is_rejected() -> None:
    config = AppConfig()
    try:
        validate_metadata(
            GeneratedMetadata(title="", description="x", tags=[]),
            config,
        )
    except ValueError:
        return
    raise AssertionError("Empty title should fail")


def test_angle_brackets_are_rejected() -> None:
    import pytest

    with pytest.raises(ValueError, match="'<' or '>'"):
        validate_metadata(GeneratedMetadata(title="ok", description="a <b> c"), AppConfig())


def test_offline_fallback_strips_angle_brackets_from_txt(content_folder: Path) -> None:
    (content_folder / "description.txt").write_text("Use x > y wisely", encoding="utf-8")
    metadata = deterministic_metadata(discover(content_folder)[0], AppConfig())
    assert metadata.description == "Use x  y wisely"


SECTIONED = """TITLE
Corundel: A Pulsar Over Red Sun Oases

DESCRIPTION
First paragraph.

#Ambient #Sleep

TAGS
Corundel, pulsar, giant planet,
sleep music
"""


def test_sectioned_txt_supplies_title_description_and_tags(content_folder: Path) -> None:
    (content_folder / "description.txt").write_text(SECTIONED, encoding="utf-8")
    metadata = deterministic_metadata(discover(content_folder)[0], AppConfig())
    assert metadata.title == "Corundel: A Pulsar Over Red Sun Oases"
    assert metadata.description == "First paragraph.\n\n#Ambient #Sleep"
    assert metadata.tags == ["Corundel", "pulsar", "giant planet", "sleep music"]


def test_plain_txt_is_unchanged_behaviour(content_folder: Path) -> None:
    (content_folder / "description.txt").write_text("Title-less text\nTAGS\nx", encoding="utf-8")
    metadata = deterministic_metadata(discover(content_folder)[0], AppConfig())
    assert metadata.title == "Black Holes"
    assert metadata.description == "Title-less text\nTAGS\nx"


def test_json_override_beats_sectioned_txt(content_folder: Path) -> None:
    (content_folder / "description.txt").write_text(SECTIONED, encoding="utf-8")
    (content_folder / "o.json").write_text('{"tags": ["only"]}', encoding="utf-8")
    metadata = deterministic_metadata(discover(content_folder)[0], AppConfig())
    assert metadata.tags == ["only"]
    assert metadata.title.startswith("Corundel")


def test_sectioned_tags_are_never_silently_dropped(content_folder: Path) -> None:
    import pytest

    tags = ", ".join(f"tag{i}" for i in range(25))
    (content_folder / "description.txt").write_text(
        f"TITLE\nT\n\nDESCRIPTION\nD\n\nTAGS\n{tags}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="25 tags exceed max_tags = 20"):
        deterministic_metadata(discover(content_folder)[0], AppConfig())


def test_tags_length_counts_like_youtube() -> None:
    from youtube_uploader.metadata import tags_length

    assert tags_length([]) == 0
    assert tags_length(["a"]) == 1
    assert tags_length(["a", "b c"]) == 1 + 1 + 5  # a , "b c"
