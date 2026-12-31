from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class StateConfig(BaseModel):
    database_path: Path = Path(".myvideo-uploader/state.sqlite3")
    # Readable Markdown upload records; default: an "uploads" folder next to the database.
    uploads_dir: Path | None = None

    @property
    def records_dir(self) -> Path:
        return self.uploads_dir or self.database_path.parent / "uploads"


class ContentConfig(BaseModel):
    # The fixed top folder of the content. channel.md files are read from here down to each
    # folder; it must not change between runs, or uploading one folder would miss the files
    # above it. Unset: channel.md files are not read.
    root: Path | None = None


class YouTubeConfig(BaseModel):
    client_secrets_file: Path = Path("client_secret.json")
    token_file: Path = Path(".myvideo-uploader/token.json")
    privacy_status: Literal["private"] = "private"
    default_language: str = "en"
    default_made_for_kids: bool = False
    contains_synthetic_media: bool = False
    # Refuse live operations unless logged into this channel: "@handle" or a "UC..." channel ID.
    expected_channel: str | None = None
    # YouTube video category (22 = People & Blogs). See README for common IDs.
    category_id: str = "22"
    # Optional per-folder-category override, e.g. science = "28".
    category_ids: dict[str, str] = Field(default_factory=dict)
    # Upload a v1 folder's captions/ files as caption tracks. The first run that has captions
    # asks each channel to sign in again once, for one more YouTube permission.
    upload_captions: bool = True

    @field_validator("category_id")
    @classmethod
    def _numeric_category(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError("youtube.category_id must be a numeric YouTube category ID")
        return value

    @field_validator("category_ids")
    @classmethod
    def _numeric_categories(cls, value: dict[str, str]) -> dict[str, str]:
        bad = sorted(name for name, cid in value.items() if not cid.isdigit())
        if bad:
            raise ValueError("youtube.category_ids must be numeric; invalid: " + ", ".join(bad))
        return value

    def category_for(self, folder_category: str | None) -> str:
        if folder_category and folder_category in self.category_ids:
            return self.category_ids[folder_category]
        return self.category_id


class LLMOpenAIConfig(BaseModel):
    api_key_env: str = "OPENAI_API_KEY"


class LLMAnthropicConfig(BaseModel):
    api_key_env: str = "ANTHROPIC_API_KEY"


class LLMConfig(BaseModel):
    provider: Literal["offline", "openai", "anthropic"] = "offline"
    model: str | None = None
    enabled: bool = False
    openai: LLMOpenAIConfig = Field(default_factory=LLMOpenAIConfig)
    anthropic: LLMAnthropicConfig = Field(default_factory=LLMAnthropicConfig)


class MetadataConfig(BaseModel):
    title_max_length: int = 100
    description_max_length: int = 5000
    max_tags: int = 20


class ChannelProfile(BaseModel):
    """One YouTube channel reachable from the OAuth client, with its own login."""

    handle: str  # "@handle" or "UC..." channel ID; live runs refuse any other channel
    token_file: Path | None = None  # default: .myvideo-uploader/tokens/<name>.json
    # Playlist IDs belong to one channel, so a profile never falls back to global [playlists].
    playlists: dict[str, str] = Field(default_factory=dict)
    category_id: str | None = None
    category_ids: dict[str, str] | None = None


CHANNEL_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


class AppConfig(BaseModel):
    state: StateConfig = Field(default_factory=StateConfig)
    content: ContentConfig = Field(default_factory=ContentConfig)
    youtube: YouTubeConfig = Field(default_factory=YouTubeConfig)
    playlists: dict[str, str] = Field(default_factory=dict)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    require_playlist_mapping: bool = False
    channels: dict[str, ChannelProfile] = Field(default_factory=dict)
    # Set by for_channel(); None when running without a channel profile.
    active_channel: str | None = None

    @field_validator("channels")
    @classmethod
    def _channel_names(cls, value: dict[str, ChannelProfile]) -> dict[str, ChannelProfile]:
        bad = sorted(name for name in value if not CHANNEL_NAME.match(name))
        if bad:
            raise ValueError("channel names may use letters, digits, - and _: " + ", ".join(bad))
        return value

    def channel_for_handle(self, handle: str) -> str | None:
        """The profile whose handle is this one (case-insensitive, '@' optional), or None."""
        wanted = handle.strip().lstrip("@").lower()
        for name, profile in self.channels.items():
            if profile.handle.strip().lstrip("@").lower() == wanted:
                return name
        return None

    def for_channel(self, name: str | None) -> AppConfig:
        """The configuration as seen by one channel profile.

        Without profiles, name must be None. With profiles, a name is required, so a live run
        never guesses which channel to use."""
        if name is None:
            if self.channels:
                raise ConfigError(
                    "Channels are configured, so choose one with --channel "
                    f"({', '.join(sorted(self.channels))})."
                )
            return self
        profile = self.channels.get(name)
        if profile is None:
            known = ", ".join(sorted(self.channels)) or "none configured"
            raise ConfigError(f"Unknown channel '{name}' (configured: {known}).")
        youtube = self.youtube.model_copy(
            update={
                "expected_channel": profile.handle,
                "token_file": profile.token_file
                or self.state.database_path.parent / "tokens" / f"{name}.json",
                "category_id": profile.category_id or self.youtube.category_id,
                "category_ids": profile.category_ids
                if profile.category_ids is not None
                else self.youtube.category_ids,
            }
        )
        return self.model_copy(
            update={"youtube": youtube, "playlists": profile.playlists, "active_channel": name}
        )


class ConfigError(RuntimeError):
    pass


def load_config(explicit_path: str | Path | None = None) -> AppConfig:
    if explicit_path is not None:
        path = Path(explicit_path).expanduser().resolve()
        if not path.is_file():
            raise ConfigError(f"Configuration file not found: {path}")
    else:
        path = Path("myvideo-uploader.toml").resolve()
        if not path.is_file():
            return AppConfig()

    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
        config = AppConfig.model_validate(raw)
    except (tomllib.TOMLDecodeError, ValueError) as exc:
        raise ConfigError(f"Invalid configuration at {path}: {exc}") from exc

    base = path.parent
    config.state.database_path = _resolve(base, config.state.database_path)
    if config.state.uploads_dir is not None:
        config.state.uploads_dir = _resolve(base, config.state.uploads_dir)
    if config.content.root is not None:
        config.content.root = _resolve(base, config.content.root.expanduser())
    config.youtube.client_secrets_file = _resolve(base, config.youtube.client_secrets_file)
    config.youtube.token_file = _resolve(base, config.youtube.token_file)
    for profile in config.channels.values():
        if profile.token_file is not None:
            profile.token_file = _resolve(base, profile.token_file)
    return config


def _resolve(base: Path, value: Path) -> Path:
    return value.expanduser() if value.is_absolute() else (base / value).resolve()


def provider_api_key(config: AppConfig) -> str | None:
    if config.llm.provider == "openai":
        return os.getenv(config.llm.openai.api_key_env)
    if config.llm.provider == "anthropic":
        return os.getenv(config.llm.anthropic.api_key_env)
    return None
