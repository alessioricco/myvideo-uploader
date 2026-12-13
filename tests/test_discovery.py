from pathlib import Path

from myvideo_uploader.discovery import discover
from myvideo_uploader.validation import validate_folders


def test_discovers_nested_folder_with_arbitrary_names(content_folder: Path) -> None:
    folders = discover(content_folder.parents[1])
    assert len(folders) == 1
    assert folders[0].folder == content_folder


def test_rejects_missing_mp4(content_folder: Path) -> None:
    (content_folder / "video.mp4").unlink()
    result = validate_folders(discover(content_folder))
    assert not result.valid
    assert any(issue.code == "missing_mp4" for issue in result.issues)


def test_rejects_multiple_mp4(content_folder: Path) -> None:
    (content_folder / "other.mp4").write_bytes(b"x")
    result = validate_folders(discover(content_folder))
    assert not result.valid
    assert any(issue.code == "multiple_mp4" for issue in result.issues)


def test_rejects_missing_and_multiple_txt(content_folder: Path) -> None:
    (content_folder / "description.txt").unlink()
    missing = validate_folders(discover(content_folder))
    assert not missing.valid

    (content_folder / "a.txt").write_text("a")
    (content_folder / "b.txt").write_text("b")
    multiple = validate_folders(discover(content_folder))
    assert any(issue.code == "multiple_txt" for issue in multiple.issues)


def test_optional_json_is_loaded(content_folder: Path) -> None:
    (content_folder / "override.json").write_text(
        '{"title":"Custom","tags":["one"],"made_for_kids":false}',
        encoding="utf-8",
    )
    folders = discover(content_folder)
    assert folders[0].override is not None
    assert folders[0].override.title == "Custom"


def test_stray_file_in_root_does_not_hide_content(content_folder: Path) -> None:
    root = content_folder.parents[1]
    (root / "notes.txt").write_text("todo")
    (content_folder.parent / "cover.jpg").write_bytes(b"category art")
    folders = discover(root)
    assert [folder.folder for folder in folders] == [content_folder]
    assert folders[0].category == "science"


def test_hidden_files_and_dirs_are_ignored(content_folder: Path) -> None:
    (content_folder / "._video.mp4").write_bytes(b"appledouble")
    (content_folder / ".DS_Store").write_bytes(b"x")
    hidden = content_folder.parents[1] / ".Trashes" / "old"
    hidden.mkdir(parents=True)
    (hidden / "x.mp4").write_bytes(b"x")
    folders = discover(content_folder.parents[1])
    assert [folder.folder for folder in folders] == [content_folder]
    assert validate_folders(folders).valid


def test_uppercase_extensions_are_detected_once(content_folder: Path) -> None:
    (content_folder / "video.mp4").rename(content_folder / "VIDEO.MP4")
    folders = discover(content_folder)
    assert len(folders[0].mp4) == 1


def test_leaf_folder_missing_mp4_is_still_reported(content_folder: Path) -> None:
    (content_folder / "video.mp4").unlink()
    folders = discover(content_folder.parents[1])
    assert [folder.folder for folder in folders] == [content_folder]
    assert not validate_folders(folders).valid
