from __future__ import annotations

from .config import AppConfig
from .models import ContentFolder, GeneratedMetadata


def deterministic_metadata(folder: ContentFolder, config: AppConfig) -> GeneratedMetadata:
    name = folder.folder.name.replace("-", " ").replace("_", " ").strip()
    title = " ".join(word.capitalize() for word in name.split()) or folder.folder.name

    description = ""
    if folder.txt:
        try:
            description = folder.txt[0].read_text(encoding="utf-8").strip()
        except OSError:
            description = ""

    title_limit = config.metadata.title_max_length
    description_limit = config.metadata.description_max_length
    tags: list[str] = []
    if folder.category:
        tags = [folder.category][:1]

    metadata = GeneratedMetadata(
        title=title[:title_limit],
        description=description[:description_limit],
        tags=tags[: config.metadata.max_tags],
        language=config.youtube.default_language,
        made_for_kids=config.youtube.default_made_for_kids,
        contains_synthetic_media=config.youtube.contains_synthetic_media,
    )
    if folder.override:
        override = folder.override
        metadata.title = override.title or metadata.title
        metadata.description = override.description or metadata.description
        metadata.tags = override.tags if override.tags is not None else metadata.tags
        metadata.language = override.language or metadata.language
        metadata.made_for_kids = (
            override.made_for_kids if override.made_for_kids is not None else metadata.made_for_kids
        )
        metadata.contains_synthetic_media = (
            override.contains_synthetic_media
            if override.contains_synthetic_media is not None
            else metadata.contains_synthetic_media
        )
    return validate_metadata(metadata, config)


def validate_metadata(metadata: GeneratedMetadata, config: AppConfig) -> GeneratedMetadata:
    if not metadata.title:
        raise ValueError("Metadata title cannot be empty")
    if len(metadata.title) > config.metadata.title_max_length:
        raise ValueError("Metadata title exceeds configured length")
    if len(metadata.description) > config.metadata.description_max_length:
        raise ValueError("Metadata description exceeds configured length")
    if len(metadata.tags) > config.metadata.max_tags:
        raise ValueError("Metadata tag count exceeds configured limit")
    if any(not tag or len(tag) > 500 for tag in metadata.tags):
        raise ValueError("Each metadata tag must be non-empty and no longer than 500 characters")
    if sum(len(tag) for tag in metadata.tags) > 500:
        raise ValueError("Metadata tags exceed YouTube's combined tag limit")
    return metadata
