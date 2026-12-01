from __future__ import annotations

import json
from pathlib import Path

from .models import ContentFolder, OverrideMetadata

SUPPORTED_THUMBNAILS = {".jpg", ".jpeg", ".png"}


def discover(path: str | Path, category: str | None = None) -> list[ContentFolder]:
    selected = Path(path).expanduser().resolve()
    if not selected.exists():
        raise ValueError(f"Discovery path does not exist: {selected}")

    candidate_dirs: set[Path]
    if selected.is_file():
        raise ValueError(f"Discovery path must be a directory: {selected}")
    elif selected.is_dir():
        if _looks_like_content_folder(selected):
            candidate_dirs = {selected}
        else:
            candidate_dirs = {
                directory
                for directory in selected.rglob("*")
                if directory.is_dir() and _looks_like_content_folder(directory)
            }

    folders: list[ContentFolder] = []
    for folder in sorted(candidate_dirs):
        mp4 = sorted(folder.glob("*.mp4")) + sorted(folder.glob("*.MP4"))
        txt = sorted(folder.glob("*.txt")) + sorted(folder.glob("*.TXT"))
        thumbnails = sorted(
            item
            for item in folder.iterdir()
            if item.is_file() and item.suffix.lower() in SUPPORTED_THUMBNAILS
        )
        json_files = sorted(folder.glob("*.json")) + sorted(folder.glob("*.JSON"))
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


def _looks_like_content_folder(directory: Path) -> bool:
    if not directory.is_dir():
        return False
    for item in directory.iterdir():
        if item.is_file() and (
            item.suffix.lower() in {".mp4", ".txt", ".json"}
            or item.suffix.lower() in SUPPORTED_THUMBNAILS
        ):
            return True
    return False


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
        direct_subdirs = [item for item in selected_root.iterdir() if item.is_dir()]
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
