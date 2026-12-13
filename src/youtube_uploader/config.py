from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class StateConfig(BaseModel):
    database_path: Path = Path(".youtube-uploader/state.sqlite3")


class YouTubeConfig(BaseModel):
    client_secrets_file: Path = Path("client_secret.json")
    token_file: Path = Path(".youtube-uploader/token.json")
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


class AppConfig(BaseModel):
    state: StateConfig = Field(default_factory=StateConfig)
    youtube: YouTubeConfig = Field(default_factory=YouTubeConfig)
    playlists: dict[str, str] = Field(default_factory=dict)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    require_playlist_mapping: bool = False


class ConfigError(RuntimeError):
    pass


def load_config(explicit_path: str | Path | None = None) -> AppConfig:
    if explicit_path is not None:
        path = Path(explicit_path).expanduser().resolve()
        if not path.is_file():
            raise ConfigError(f"Configuration file not found: {path}")
    else:
        path = Path("youtube-uploader.toml").resolve()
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
    config.youtube.client_secrets_file = _resolve(base, config.youtube.client_secrets_file)
    config.youtube.token_file = _resolve(base, config.youtube.token_file)
    return config


def _resolve(base: Path, value: Path) -> Path:
    return value.expanduser() if value.is_absolute() else (base / value).resolve()


def provider_api_key(config: AppConfig) -> str | None:
    if config.llm.provider == "openai":
        return os.getenv(config.llm.openai.api_key_env)
    if config.llm.provider == "anthropic":
        return os.getenv(config.llm.anthropic.api_key_env)
    return None
