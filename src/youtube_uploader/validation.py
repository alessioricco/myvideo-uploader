from __future__ import annotations

import json

from .config import AppConfig
from .models import ContentFolder, ValidationIssue, ValidationResult
from .scheduling import parse_iso_timestamp


def validate_folder(
    folder: ContentFolder, config: AppConfig | None = None
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    location = str(folder.folder)

    def add(level: str, code: str, message: str) -> None:
        issues.append(ValidationIssue(folder=location, level=level, code=code, message=message))

    if len(folder.mp4) == 0:
        add("error", "missing_mp4", "No MP4 file found.")
    elif len(folder.mp4) > 1:
        add("error", "multiple_mp4", f"Expected one MP4 file, found {len(folder.mp4)}.")

    if len(folder.txt) == 0:
        add("error", "missing_txt", "No TXT description file found.")
    elif len(folder.txt) > 1:
        add("error", "multiple_txt", f"Expected one TXT file, found {len(folder.txt)}.")

    if len(folder.thumbnails) == 0:
        add("error", "missing_thumbnail", "No supported JPG or PNG thumbnail found.")
    elif len(folder.thumbnails) > 1:
        add(
            "error",
            "multiple_thumbnails",
            f"Expected one thumbnail, found {len(folder.thumbnails)}.",
        )

    if len(folder.json) > 1:
        add("error", "multiple_json", f"Expected zero or one JSON file, found {len(folder.json)}.")
    elif len(folder.json) == 1:
        path = folder.json[0]
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                add("error", "invalid_json", "JSON override must be an object.")
            else:
                known = {
                    "title",
                    "description",
                    "tags",
                    "category",
                    "playlist_id",
                    "playlist_name",
                    "language",
                    "made_for_kids",
                    "contains_synthetic_media",
                    "publish_at",
                }
                unknown = set(raw) - known
                if unknown:
                    add(
                        "warning",
                        "unknown_json_keys",
                        "Unknown JSON keys: " + ", ".join(sorted(unknown)),
                    )
                for key in (
                    "title",
                    "description",
                    "playlist_id",
                    "playlist_name",
                    "language",
                    "category",
                ):
                    if key in raw and not isinstance(raw[key], str):
                        add("error", "invalid_json_type", f"{key} must be a string.")
                if "tags" in raw and (
                    not isinstance(raw["tags"], list)
                    or not all(isinstance(item, str) for item in raw["tags"])
                ):
                    add("error", "invalid_json_type", "tags must be an array of strings.")
                for key in ("made_for_kids", "contains_synthetic_media"):
                    if key in raw and not isinstance(raw[key], bool):
                        add("error", "invalid_json_type", f"{key} must be a boolean.")
                if "publish_at" in raw:
                    try:
                        parse_iso_timestamp(raw["publish_at"])
                    except (TypeError, ValueError) as exc:
                        add("error", "invalid_publish_at", str(exc))
        except json.JSONDecodeError as exc:
            add(
                "error",
                "invalid_json",
                f"Invalid JSON: {exc.msg} at line {exc.lineno}, column {exc.colno}.",
            )
        except OSError as exc:
            add("error", "unreadable_json", f"Cannot read JSON file: {exc}")

    for path in [*folder.mp4, *folder.txt, *folder.thumbnails]:
        if not path.is_file():
            add("error", "missing_file", f"Required file does not exist: {path}")

    if folder.category is None:
        add(
            "error",
            "ambiguous_category",
            "Category could not be resolved; pass --category explicitly.",
        )

    if config is not None and folder.category:
        playlist_id = folder.override.playlist_id if folder.override else None
        if not playlist_id:
            playlist_id = config.playlists.get(folder.category)
        if config.require_playlist_mapping and not playlist_id:
            add(
                "error",
                "missing_playlist_mapping",
                f"No playlist mapping for category '{folder.category}'.",
            )

    return issues


def validate_folders(
    folders: list[ContentFolder], config: AppConfig | None = None
) -> ValidationResult:
    all_issues: list[ValidationIssue] = []
    for folder in folders:
        all_issues.extend(validate_folder(folder, config))
    has_error = any(issue.level == "error" for issue in all_issues)
    return ValidationResult(valid=not has_error, issues=all_issues, folders=folders)
