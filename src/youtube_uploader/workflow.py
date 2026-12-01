from __future__ import annotations

from datetime import datetime

from .config import AppConfig
from .llm import MetadataRequest, create_provider
from .metadata import validate_metadata
from .models import ContentFolder, UploadPlan
from .playlists import resolve_playlist
from .scheduling import calculate_schedule
from .validation import validate_folders


def build_plans(
    folders: list[ContentFolder],
    config: AppConfig,
    publish_at: str | None = None,
    interval_hours: float | None = None,
    generate_llm: bool = False,
    now: datetime | None = None,
) -> list[UploadPlan]:
    validation = validate_folders(folders, config)
    if not validation.valid:
        raise ValueError(
            "; ".join(
                f"{issue.folder}: {issue.message}"
                for issue in validation.issues
                if issue.level == "error"
            )
        )

    timestamps = calculate_schedule(publish_at, interval_hours, len(folders), now=now)
    provider = create_provider(config) if generate_llm and config.llm.enabled else None
    if provider is None:
        from .llm import OfflineProvider

        provider = OfflineProvider()

    plans: list[UploadPlan] = []
    for index, folder in enumerate(folders):
        description = folder.txt[0].read_text(encoding="utf-8") if folder.txt else ""
        request = MetadataRequest(folder, description, folder.category, config)
        metadata = provider.generate(request)
        metadata = validate_metadata(metadata, config)

        if folder.override:
            override = folder.override
            if override.title is not None:
                metadata.title = override.title
            if override.description is not None:
                metadata.description = override.description
            if override.tags is not None:
                metadata.tags = override.tags
            if override.language is not None:
                metadata.language = override.language
            if override.made_for_kids is not None:
                metadata.made_for_kids = override.made_for_kids
            if override.contains_synthetic_media is not None:
                metadata.contains_synthetic_media = override.contains_synthetic_media
        metadata = validate_metadata(metadata, config)

        publish = timestamps[index]
        if folder.override and folder.override.publish_at:
            publish = folder.override.publish_at

        plans.append(
            UploadPlan(
                folder=str(folder.folder),
                category=folder.category,
                playlist_id=resolve_playlist(folder, config),
                mp4=str(folder.mp4[0]),
                txt=str(folder.txt[0]),
                thumbnail=str(folder.thumbnails[0]),
                metadata=metadata,
                publish_at=publish,
                privacy_status="private",
            )
        )
    return plans
