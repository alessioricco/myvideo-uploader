from __future__ import annotations

import json
from datetime import UTC, datetime

import serendipity_format as sf

from .config import AppConfig
from .metadata import FORBIDDEN_CHARACTERS, deterministic_metadata, v1_metadata
from .models import ContentFolder, ValidationIssue, ValidationResult
from .playlists import resolve_playlist
from .scheduling import parse_iso_timestamp

LEGACY_WARNING = (
    "legacy folder layout; migrate the producer to serendipity-format v1 "
    "(https://github.com/alessioricco/serendipity-format)"
)


def validate_v1_folder(
    folder: ContentFolder, config: AppConfig | None = None, checksums: bool = False
) -> list[ValidationIssue]:
    """A serendipity-format v1 folder, checked by the library. `not_ready` (no ready.json
    yet: the producer is still writing or copying) is reported with level "skipped".

    With `checksums=False` the seal is checked by file sizes only: reading a 30 GB video
    takes minutes. Uploads verify the full SHA-256 once, right before each video is sent
    (`workflow.changed_since_planning`)."""
    location = str(folder.folder)
    issues: list[ValidationIssue] = []
    for issue in sf.validate(folder.folder, checksums=checksums):
        where = f"{issue.path}: " if issue.path else ""
        level = "skipped" if issue.code == "not_ready" else issue.severity
        message = (
            "not finished: no ready.json yet (the producer seals the folder last)"
            if issue.code == "not_ready"
            else where + issue.message
        )
        issues.append(
            ValidationIssue(folder=location, level=level, code=issue.code, message=message)
        )

    if config is not None and folder.v1_metadata is not None:
        if config.require_playlist_mapping and not resolve_playlist(folder, config):
            issues.append(
                ValidationIssue(
                    folder=location,
                    level="error",
                    code="missing_playlist_mapping",
                    message=f"No playlist_id in metadata.json and no playlist mapping for "
                    f"category '{folder.category}'.",
                )
            )
        try:
            v1_metadata(folder, config)
        except ValueError as exc:
            # The uploader's own limits (e.g. [metadata] max_tags) are stricter than the
            # format: report it; the producer's text is never changed.
            issues.append(
                ValidationIssue(
                    folder=location, level="error", code="invalid_metadata", message=str(exc)
                )
            )
    return issues


def validate_folder(
    folder: ContentFolder,
    config: AppConfig | None = None,
    now: datetime | None = None,
    checksums: bool = False,
) -> list[ValidationIssue]:
    if folder.layout == "v1":
        return validate_v1_folder(folder, config, checksums)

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
                for key in ("title", "description"):
                    value = raw.get(key)
                    if isinstance(value, str) and any(c in value for c in FORBIDDEN_CHARACTERS):
                        add(
                            "error",
                            "forbidden_characters",
                            f"{key} cannot contain '<' or '>' (YouTube rejects them).",
                        )
                if "publish_at" in raw:
                    try:
                        scheduled = parse_iso_timestamp(raw["publish_at"])
                    except (AttributeError, TypeError, ValueError) as exc:
                        add("error", "invalid_publish_at", str(exc))
                    else:
                        if scheduled <= (now or datetime.now(UTC)):
                            # A warning here: already-uploaded folders keep their old date.
                            # Planning rejects it for folders that are about to be uploaded.
                            add(
                                "warning",
                                "publish_at_in_past",
                                f"publish_at {scheduled.isoformat()} is not in the future; "
                                "this folder cannot be uploaded until it is changed.",
                            )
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
        playlist_id = resolve_playlist(folder, config)
        if config.require_playlist_mapping and not playlist_id:
            add(
                "error",
                "missing_playlist_mapping",
                f"No playlist mapping for category '{folder.category}'.",
            )

    contract_ok = not any(issue.level == "error" for issue in issues)
    if config is not None and contract_ok and not config.llm.enabled:
        # Offline metadata is fully determined by the folder: check it now, not at plan time.
        try:
            deterministic_metadata(folder, config)
        except ValueError as exc:
            add("error", "invalid_metadata", str(exc))

    add("warning", "legacy_layout", LEGACY_WARNING)
    return issues


def validate_folders(
    folders: list[ContentFolder],
    config: AppConfig | None = None,
    now: datetime | None = None,
    checksums: bool = False,
) -> ValidationResult:
    """Validate every folder. v1 seals are checked by size unless `checksums` is set."""
    all_issues: list[ValidationIssue] = []
    for folder in folders:
        all_issues.extend(validate_folder(folder, config, now, checksums))
    has_error = any(issue.level == "error" for issue in all_issues)
    return ValidationResult(valid=not has_error, issues=all_issues, folders=folders)
