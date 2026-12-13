from __future__ import annotations

import re
from datetime import UTC, datetime

import serendipity_format as sf

from .config import AppConfig
from .models import ContentFolder, GeneratedMetadata, MetadataProvenance, OverrideMetadata

V1_PROVIDER = "serendipity-format"

TAG_MAX_LENGTH = 500
TAGS_TOTAL_MAX = 500
# YouTube rejects titles and descriptions containing angle brackets.
FORBIDDEN_CHARACTERS = ("<", ">")


SECTION_HEADERS = ("TITLE", "DESCRIPTION", "TAGS")


def parse_sectioned_text(text: str) -> dict[str, object] | None:
    """Read a TXT file written as TITLE / DESCRIPTION / TAGS sections, each header alone on
    its line. Returns None for plain text (no TITLE header on the first non-empty line)."""
    lines = text.strip().splitlines()
    if not lines or lines[0].strip() != "TITLE":
        return None
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        if line.strip() in SECTION_HEADERS:
            current = line.strip()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line)
    result: dict[str, object] = {}
    title = " ".join(part.strip() for part in sections.get("TITLE", []) if part.strip())
    if title:
        result["title"] = title
    if "DESCRIPTION" in sections:
        result["description"] = "\n".join(sections["DESCRIPTION"]).strip()
    if "TAGS" in sections:
        raw = "\n".join(sections["TAGS"])
        result["tags"] = [tag.strip() for tag in re.split(r"[,\n]", raw) if tag.strip()]
    return result


def deterministic_metadata(
    folder: ContentFolder, config: AppConfig, apply_overrides: bool = True
) -> GeneratedMetadata:
    """Offline metadata. A plain TXT becomes the description and the title comes from the
    folder name; both are fitted to limits. A sectioned TXT (TITLE / DESCRIPTION / TAGS) is
    written by the operator, so like JSON overrides its values are used exactly and
    validated, never shortened."""
    name = folder.folder.name.replace("-", " ").replace("_", " ").strip()
    title = " ".join(word.capitalize() for word in name.split()) or folder.folder.name

    text = ""
    if folder.txt:
        try:
            text = folder.txt[0].read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
    sections = parse_sectioned_text(text)

    metadata = GeneratedMetadata(
        title=title,
        description="" if sections is not None else text,
        tags=[folder.category] if folder.category else [],
        language=config.youtube.default_language,
        made_for_kids=config.youtube.default_made_for_kids,
        contains_synthetic_media=config.youtube.contains_synthetic_media,
    )
    metadata = fit_generated_to_limits(metadata, config)
    if sections:
        metadata = metadata.model_copy(update=sections)
    if apply_overrides:
        metadata = apply_override(metadata, folder.override)
    return validate_metadata(metadata, config)


def v1_metadata(folder: ContentFolder, config: AppConfig) -> GeneratedMetadata:
    """Metadata of a v1 folder, taken from metadata.json only and never rewritten.

    The description is the format's final description (description plus chapter lines).
    made_for_kids and contains_synthetic_media are the producer's settings: configuration
    defaults never replace them. Raises ValueError if the uploader's own limits reject it."""
    meta = folder.v1_metadata
    if meta is None:
        raise ValueError(f"{folder.folder}: metadata.json is missing or invalid")
    metadata = GeneratedMetadata(
        title=meta.title,
        description=sf.final_description(meta),
        tags=list(meta.tags),
        language=meta.language,
        made_for_kids=meta.made_for_kids,
        contains_synthetic_media=meta.contains_synthetic_media,
    )
    return validate_metadata(metadata, config)


def v1_provenance(folder: ContentFolder) -> MetadataProvenance:
    producer = folder.v1_metadata.producer
    return MetadataProvenance(
        provider=V1_PROVIDER,
        producer=f"{producer.name} {producer.version}" if producer.version else producer.name,
        generated_at=datetime.now(UTC).isoformat(),
    )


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
    for tag in fitted.tags:
        tag = _strip_forbidden(tag).strip()
        if not tag or len(tag) > TAG_MAX_LENGTH or tag in tags:
            continue
        if len(tags) >= limits.max_tags or tags_length([*tags, tag]) > TAGS_TOTAL_MAX:
            break
        tags.append(tag)
    fitted.tags = tags
    return fitted


def validate_metadata(metadata: GeneratedMetadata, config: AppConfig) -> GeneratedMetadata:
    if not metadata.title.strip():
        raise ValueError("Metadata title cannot be empty")
    if len(metadata.title) > config.metadata.title_max_length:
        raise ValueError(
            f"Title is {len(metadata.title)} characters; the limit is "
            f"{config.metadata.title_max_length}"
        )
    if len(metadata.description) > config.metadata.description_max_length:
        raise ValueError(
            f"Description is {len(metadata.description)} characters; the limit is "
            f"{config.metadata.description_max_length}"
        )
    for label, text in (("title", metadata.title), ("description", metadata.description)):
        if any(char in text for char in FORBIDDEN_CHARACTERS):
            raise ValueError(f"Metadata {label} cannot contain '<' or '>'")
    if len(metadata.tags) > config.metadata.max_tags:
        raise ValueError(
            f"{len(metadata.tags)} tags exceed max_tags = {config.metadata.max_tags}; "
            "remove some or raise [metadata] max_tags"
        )
    if any(not tag or len(tag) > TAG_MAX_LENGTH for tag in metadata.tags):
        raise ValueError(
            f"Each metadata tag must be non-empty and no longer than {TAG_MAX_LENGTH} characters"
        )
    if tags_length(metadata.tags) > TAGS_TOTAL_MAX:
        raise ValueError(
            f"Tags total {tags_length(metadata.tags)} characters as YouTube counts them "
            f"(quotes around multi-word tags, commas between); the limit is {TAGS_TOTAL_MAX}"
        )
    return metadata


def tags_length(tags: list[str]) -> int:
    """Length as YouTube counts it: tags containing spaces are quoted, and joined by commas."""
    if not tags:
        return 0
    return sum(len(tag) + (2 if " " in tag else 0) for tag in tags) + len(tags) - 1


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
