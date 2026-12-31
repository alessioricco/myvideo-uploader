from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

# A folder in the serendipity-format v1 layout, or in the older loose layout.
Layout = Literal["legacy", "v1"]


class OverrideMetadata(BaseModel):
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    category: str | None = None
    playlist_id: str | None = None
    playlist_name: str | None = None
    language: str | None = None
    made_for_kids: bool | None = None
    contains_synthetic_media: bool | None = None
    publish_at: datetime | None = None
    unknown_keys: dict[str, Any] = Field(default_factory=dict)

    @field_validator("publish_at", mode="before")
    @classmethod
    def publish_at_timezone(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("publish_at must be an ISO 8601 string")
        from .scheduling import parse_iso_timestamp

        return parse_iso_timestamp(value)


class ContentFolder(BaseModel):
    folder: Path
    layout: Layout = "legacy"
    mp4: list[Path] = Field(default_factory=list)
    txt: list[Path] = Field(default_factory=list)
    thumbnails: list[Path] = Field(default_factory=list)
    json_files: list[Path] = Field(default_factory=list)
    captions: list[Path] = Field(default_factory=list)  # v1 captions/<language>.vtt|srt
    category: str | None = None
    playlist_id: str | None = None
    override: OverrideMetadata | None = None
    # v1 only: the parsed metadata.json (serendipity_format.Metadata), or None when it is
    # missing or invalid; validation reports why.
    v1_metadata: Any = Field(default=None, exclude=True)

    @property
    def json(self) -> list[Path]:
        return self.json_files


class ValidationIssue(BaseModel):
    folder: str
    # "error" blocks the folder; "warning" does not; "skipped" means the folder is not
    # finished yet (a v1 folder without ready.json): it is left out, but the run does not fail.
    level: str
    code: str
    message: str


class ValidationResult(BaseModel):
    valid: bool
    issues: list[ValidationIssue] = Field(default_factory=list)
    folders: list[ContentFolder] = Field(default_factory=list)


class GeneratedMetadata(BaseModel):
    title: str
    description: str
    tags: list[str] = Field(default_factory=list)
    language: str = "en"
    made_for_kids: bool = False
    contains_synthetic_media: bool = False
    # Set from configuration after generation, never by a model; stored so retries reuse it.
    youtube_category_id: str = "22"


class MetadataProvenance(BaseModel):
    """Audit record of how metadata was produced. Never contains prompts or keys."""

    provider: str
    model: str | None = None
    prompt_version: str | None = None
    # For v1 folders: the app that wrote metadata.json, as "name version".
    producer: str | None = None
    generated_at: str
    attempts: int = 1


class UploadPlan(BaseModel):
    folder: str
    category: str | None
    playlist_id: str | None
    layout: Layout = "legacy"
    kind: str = "video"  # v1 "video" or "short"; legacy folders are always "video"
    mp4: str
    txt: str | None = None  # v1 folders have no TXT source
    thumbnail: str | None = None  # a v1 Short may have no thumbnail
    # Caption files to upload, by language tag; empty when there are none or uploading
    # captions is turned off.
    captions: dict[str, str] = Field(default_factory=dict)
    metadata: GeneratedMetadata
    publish_at: datetime | None
    privacy_status: str = "private"
    provenance: MetadataProvenance | None = None
    channel: str | None = None  # channel profile name, when profiles are configured
    route: str | None = None  # which channel.md chose the channel or playlist
