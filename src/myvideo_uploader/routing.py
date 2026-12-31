"""Which channel and playlist each folder goes to, from channel.md files (serendipity-format
SPEC 7), read from the fixed `[content] root` down to the folder."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import serendipity_format as sf

from .config import AppConfig
from .models import ContentFolder, ValidationIssue


@dataclass(frozen=True)
class Route:
    """Where a folder goes. `channel` is a profile name; None means no channel.md names one.
    `channel_file` / `playlist_file`: the channel.md that decided, relative to the root."""

    channel: str | None = None
    playlist_id: str | None = None
    channel_file: str | None = None
    playlist_file: str | None = None

    def describe(self) -> str | None:
        parts = []
        if self.channel_file:
            parts.append(f"channel from {self.channel_file}")
        if self.playlist_file:
            parts.append(f"playlist from {self.playlist_file}")
        return ", ".join(parts) or None


@dataclass
class Routing:
    groups: dict[str | None, list[ContentFolder]] = field(default_factory=dict)
    routes: dict[str, Route] = field(default_factory=dict)
    issues: list[ValidationIssue] = field(default_factory=list)


def route_of(folder: Path, config: AppConfig) -> Route:
    """The channel.md route of one folder. Raises ValueError when a file on the way is bad or
    names a channel that is not configured."""
    root = config.content.root
    if root is None:
        return Route()
    folder, root = folder.resolve(), root.resolve()
    if not folder.is_relative_to(root):
        return Route()
    try:
        target = sf.resolve_channel(folder, root)
    except sf.FormatError as exc:
        raise ValueError("; ".join(str(issue) for issue in exc.issues)) from exc
    name = None
    if target.channel is not None:
        name = config.channel_for_handle(target.channel)
        if name is None:
            raise ValueError(
                f"{target.channel_file} names channel {target.channel}, which no [channels] "
                "profile in the configuration has"
            )
    return Route(name, target.playlist_id, target.channel_file, target.playlist_file)


def route_folders(
    folders: list[ContentFolder],
    config: AppConfig,
    chosen: str | None = None,
    require_channel: bool = True,
) -> Routing:
    """Group folders by the channel profile they go to.

    The channel comes from channel.md, else from `chosen` (--channel). A folder that channel.md
    sends to another channel than `chosen` is left out ("skipped"), never uploaded there. With
    channel profiles configured, a folder with no channel at all is an error. A channel.md
    playlist fills in only where the folder itself names none (metadata.json wins)."""
    result = Routing()
    for folder in folders:
        key = str(folder.folder)
        try:
            route = route_of(folder.folder, config)
        except ValueError as exc:
            result.issues.append(
                ValidationIssue(
                    folder=key, level="error", code="invalid_channel_file", message=str(exc)
                )
            )
            continue
        result.routes[key] = route
        if chosen and route.channel and route.channel != chosen:
            result.issues.append(
                ValidationIssue(
                    folder=key,
                    level="skipped",
                    code="other_channel",
                    message=f"goes to channel {route.channel} ({route.channel_file}), not {chosen}",
                )
            )
            continue
        channel = route.channel or chosen
        if channel is None and config.channels and require_channel:
            result.issues.append(
                ValidationIssue(
                    folder=key,
                    level="error",
                    code="no_channel",
                    message="no channel: pass --channel, or put a channel.md with a channel "
                    "line in a folder above it",
                )
            )
            continue
        if route.playlist_id and not folder.playlist_id:
            folder.playlist_id = route.playlist_id
        result.groups.setdefault(channel, []).append(folder)
    return result
