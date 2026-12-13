from __future__ import annotations

import json
import os
from pathlib import Path

from .models import ContentFolder, OverrideMetadata

SUPPORTED_THUMBNAILS = {".jpg", ".jpeg", ".png"}
CONTENT_SUFFIXES = {".mp4", ".txt", ".json", *SUPPORTED_THUMBNAILS}


def discover(path: str | Path, category: str | None = None) -> list[ContentFolder]:
    selected = Path(path).expanduser().resolve()
    if not selected.exists():
        raise ValueError(f"Discovery path does not exist: {selected}")
    if not selected.is_dir():
        raise ValueError(f"Discovery path must be a directory: {selected}")

    if _looks_like_content_folder(selected):
        candidate_dirs = [selected]
    else:
        candidate_dirs = [
            directory for directory in _walk_dirs(selected) if _looks_like_content_folder(directory)
        ]

    folders: list[ContentFolder] = []
    for folder in sorted(candidate_dirs):
        files = _content_files(folder)
        mp4 = [item for item in files if item.suffix.lower() == ".mp4"]
        txt = [item for item in files if item.suffix.lower() == ".txt"]
        thumbnails = [item for item in files if item.suffix.lower() in SUPPORTED_THUMBNAILS]
        json_files = [item for item in files if item.suffix.lower() == ".json"]
        override = _load_override(json_files[0]) if len(json_files) == 1 else None
        resolved_category = _resolve_category(selected, folder, category, override)
        folders.append(
            ContentFolder(
                folder=folder,
                mp4=mp4,
                txt=txt,
                thumbnails=thumbnails,
                json_files=json_files,
                category=resolved_category,
                playlist_id=override.playlist_id if override else None,
                override=override,
            )
        )
    return folders


def _is_hidden(path: Path) -> bool:
    """Dotfiles, including macOS AppleDouble `._*` and `.DS_Store`, are never content."""
    return path.name.startswith(".")


def _walk_dirs(root: Path) -> list[Path]:
    """All non-hidden directories below root, without descending into hidden ones."""
    found: list[Path] = []
    for current, dirnames, _ in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
        found.extend(Path(current) / name for name in dirnames)
    return found


def _subdirs(directory: Path) -> list[Path]:
    return [item for item in directory.iterdir() if item.is_dir() and not _is_hidden(item)]


def _content_files(directory: Path) -> list[Path]:
    return sorted(
        item
        for item in directory.iterdir()
        if item.is_file() and not _is_hidden(item) and item.suffix.lower() in CONTENT_SUFFIXES
    )


def _looks_like_content_folder(directory: Path) -> bool:
    """A folder with an MP4 is always a candidate. A folder with only TXT/JSON/image files is a
    candidate only when it is a leaf, so a stray `notes.txt` or `cover.jpg` in a root or category
    folder does not hide the content folders beneath it."""
    if not directory.is_dir():
        return False
    files = _content_files(directory)
    if any(item.suffix.lower() == ".mp4" for item in files):
        return True
    return bool(files) and not _subdirs(directory)


def _resolve_category(
    selected_root: Path,
    folder: Path,
    explicit_category: str | None,
    override: OverrideMetadata | None,
) -> str | None:
    if override and override.category:
        return override.category
    if explicit_category:
        return explicit_category
    if selected_root.is_dir() and not _looks_like_content_folder(selected_root):
        direct_subdirs = _subdirs(selected_root)
        if direct_subdirs and all(_looks_like_content_folder(item) for item in direct_subdirs):
            return selected_root.name
    if folder == selected_root:
        try:
            relative = folder.relative_to(selected_root)
        except ValueError:
            return None
        if relative.parts:
            return relative.parts[0]
        if folder.parent != folder:
            return folder.parent.name
        return None

    try:
        relative = folder.relative_to(selected_root)
    except ValueError:
        relative = Path(folder.name)

    if relative.parts:
        return relative.parts[0]

    if folder.parent != folder:
        return folder.parent.name
    return None


def load_override(path: Path) -> OverrideMetadata:
    return _load_override(path)


def _load_override(path: Path) -> OverrideMetadata:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return OverrideMetadata.model_construct(
            unknown_keys={"__invalid_json__": f"{exc.msg} at line {exc.lineno}, column {exc.colno}"}
        )
    if not isinstance(raw, dict):
        raise ValueError("Override JSON must contain an object")

    known = set(OverrideMetadata.model_fields) - {"unknown_keys"}
    unknown = {key: value for key, value in raw.items() if key not in known}
    try:
        override = OverrideMetadata.model_validate(raw)
    except Exception as exc:
        return OverrideMetadata.model_construct(
            unknown_keys={"__invalid_override__": str(exc)},
        )
    override.unknown_keys = unknown
    return override
