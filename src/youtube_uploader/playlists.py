from __future__ import annotations

from .config import AppConfig
from .models import ContentFolder


def resolve_playlist(folder: ContentFolder, config: AppConfig) -> str | None:
    if folder.override and folder.override.playlist_id:
        return folder.override.playlist_id
    if folder.category:
        return config.playlists.get(folder.category)
    return None
