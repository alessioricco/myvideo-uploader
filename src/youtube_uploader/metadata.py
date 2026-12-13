from __future__ import annotations

from .config import AppConfig
from .models import ContentFolder, GeneratedMetadata, OverrideMetadata

TAG_MAX_LENGTH = 500
TAGS_TOTAL_MAX = 500
# YouTube rejects titles and descriptions containing angle brackets.
FORBIDDEN_CHARACTERS = ("<", ">")


def deterministic_metadata(
    folder: ContentFolder, config: AppConfig, apply_overrides: bool = True
) -> GeneratedMetadata:
    name = folder.folder.name.replace("-", " ").replace("_", " ").strip()
    title = " ".join(word.capitalize() for word in name.split()) or folder.folder.name

    description = ""
    if folder.txt:
        try:
            description = folder.txt[0].read_text(encoding="utf-8").strip()
        except OSError:
            description = ""

    metadata = GeneratedMetadata(
        title=title,
        description=description,
        tags=[folder.category] if folder.category else [],
        language=config.youtube.default_language,
        made_for_kids=config.youtube.default_made_for_kids,
        contains_synthetic_media=config.youtube.contains_synthetic_media,
    )
    metadata = fit_generated_to_limits(metadata, config)
    if apply_overrides:
        metadata = apply_override(metadata, folder.override)
    return validate_metadata(metadata, config)


def apply_override(
    metadata: GeneratedMetadata, override: OverrideMetadata | None
) -> GeneratedMetadata:
    """Explicit JSON values win over generated ones, field by field."""
    if override is None:
        return metadata
    merged = metadata.model_copy()
    for field in (
        "title",
        "description",
        "tags",
        "language",
        "made_for_kids",
        "contains_synthetic_media",
    ):
        value = getattr(override, field)
        if value is not None:
            setattr(merged, field, list(value) if field == "tags" else value)
    return merged


def fit_generated_to_limits(metadata: GeneratedMetadata, config: AppConfig) -> GeneratedMetadata:
    """Bring generated (never operator-supplied) metadata within limits: strip forbidden
    characters, shorten text at a word boundary, and drop tags that do not fit."""
    limits = config.metadata
    fitted = metadata.model_copy()
    fitted.title = _shorten(_strip_forbidden(fitted.title).strip(), limits.title_max_length)
    fitted.description = _shorten(
        _strip_forbidden(fitted.description).strip(), limits.description_max_length
    )
    tags: list[str] = []
    total = 0
    for tag in fitted.tags:
        tag = _strip_forbidden(tag).strip()
        if not tag or len(tag) > TAG_MAX_LENGTH or tag in tags:
            continue
        if len(tags) >= limits.max_tags or total + len(tag) > TAGS_TOTAL_MAX:
            break
        tags.append(tag)
        total += len(tag)
    fitted.tags = tags
    return fitted


def validate_metadata(metadata: GeneratedMetadata, config: AppConfig) -> GeneratedMetadata:
    if not metadata.title.strip():
        raise ValueError("Metadata title cannot be empty")
    if len(metadata.title) > config.metadata.title_max_length:
        raise ValueError("Metadata title exceeds configured length")
    if len(metadata.description) > config.metadata.description_max_length:
        raise ValueError("Metadata description exceeds configured length")
    for label, text in (("title", metadata.title), ("description", metadata.description)):
        if any(char in text for char in FORBIDDEN_CHARACTERS):
            raise ValueError(f"Metadata {label} cannot contain '<' or '>'")
    if len(metadata.tags) > config.metadata.max_tags:
        raise ValueError("Metadata tag count exceeds configured limit")
    if any(not tag or len(tag) > TAG_MAX_LENGTH for tag in metadata.tags):
        raise ValueError(
            f"Each metadata tag must be non-empty and no longer than {TAG_MAX_LENGTH} characters"
        )
    if sum(len(tag) for tag in metadata.tags) > TAGS_TOTAL_MAX:
        raise ValueError("Metadata tags exceed YouTube's combined tag limit")
    return metadata


def _strip_forbidden(text: str) -> str:
    for char in FORBIDDEN_CHARACTERS:
        text = text.replace(char, "")
    return text


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space]
    return cut.rstrip()
