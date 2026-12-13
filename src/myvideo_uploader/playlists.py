from __future__ import annotations

from .config import AppConfig
from .models import ContentFolder


def resolve_playlist(folder: ContentFolder, config: AppConfig) -> str | None:
    """An explicit playlist ID (v1 metadata.json or legacy JSON override) wins; otherwise the
    category's mapping from configuration."""
    if folder.playlist_id:
        return folder.playlist_id
    if folder.override and folder.override.playlist_id:
        return folder.override.playlist_id
    if folder.category:
        return config.playlists.get(folder.category)
    return None
