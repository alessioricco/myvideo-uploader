from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import serendipity_format as sf

from .config import AppConfig
from .discovery import discover
from .llm import MetadataRequest, create_provider, provenance_for
from .metadata import apply_override, v1_metadata, v1_provenance, validate_metadata
from .models import ContentFolder, GeneratedMetadata, UploadPlan, ValidationIssue
from .playlists import resolve_playlist
from .records import write_record
from .scheduling import calculate_schedule
from .state import StateStore, content_fingerprint
from .validation import validate_folders
from .youtube_client import UncertainUploadError, YouTubeClient

DONE_STATUSES = {"completed", "skipped", "dry_run"}
UNCERTAIN_STATUSES = {"uploading", "uncertain"}
# "skipped": YouTube refused an optional (Short) thumbnail; "not_required": there is none.
THUMBNAIL_DONE = {"uploaded", "skipped", "not_required"}
# A caption track whose upload did not confirm may exist on YouTube: retried only with
# --allow-uncertain-retry, as a second copy of the track would appear.
CAPTION_UNCERTAIN = "uncertain"


def caption_language(path: str | Path) -> str:
    """captions/pt-BR.srt -> "pt-BR"."""
    return Path(path).stem


def plan_captions(folder: ContentFolder, config: AppConfig) -> dict[str, str]:
    """The caption files to upload, by language; none while uploading captions is off."""
    if not config.youtube.upload_captions:
        return {}
    return {caption_language(path): str(path) for path in folder.captions}


def load_captions(item: dict) -> dict[str, dict]:
    return json.loads(item["captions_json"]) if item.get("captions_json") else {}


def captions_to_send(tracks: dict[str, dict], allow_uncertain: bool) -> list[str]:
    """Languages still to upload: never an uploaded one, an uncertain one only if allowed."""
    return [
        language
        for language, track in tracks.items()
        if track["state"] != "uploaded" and (track["state"] != CAPTION_UNCERTAIN or allow_uncertain)
    ]


@dataclass
class ItemOutcome:
    folder: str
    status: str  # completed, partial, failed, uncertain, skipped, blocked, nothing_to_do
    video_id: str | None = None
    message: str | None = None


class RunInterrupted(Exception):
    """Ctrl-C during a live run. Progress up to this point is persisted."""

    def __init__(self, outcomes: list[ItemOutcome]):
        super().__init__("Run interrupted")
        self.outcomes = outcomes


def _now() -> str:
    return datetime.now(UTC).isoformat()


def folder_fingerprint(folder: ContentFolder) -> str:
    """v1: the SHA-256 of ready.json, which lists the size and SHA-256 of every file, so it
    changes exactly when the content does. Legacy: a hash of the content files."""
    if folder.layout == "v1":
        return sha256((folder.folder / "ready.json").read_bytes()).hexdigest()
    return content_fingerprint([*folder.mp4, *folder.txt, *folder.thumbnails, *folder.json])


def split_valid(
    folders: list[ContentFolder], config: AppConfig
) -> tuple[list[ContentFolder], list[ValidationIssue]]:
    """Return the folders that may be processed, and the issues that keep the rest out:
    errors, and "skipped" issues for v1 folders that are not sealed yet."""
    result = validate_folders(folders, config)
    blocking = [issue for issue in result.issues if issue.level in {"error", "skipped"}]
    bad = {issue.folder for issue in blocking}
    return [folder for folder in folders if str(folder.folder) not in bad], blocking


def only_errors(issues: list[ValidationIssue]) -> list[ValidationIssue]:
    return [issue for issue in issues if issue.level == "error"]


def changed_since_planning(folder: str | Path) -> str | None:
    """For a v1 folder, check the seal again right before uploading: a folder changed after
    planning must not be uploaded. Returns why it cannot be uploaded, or None."""
    problems = sf.errors(sf.verify(folder, checksums=True))
    if not problems:
        return None
    return "folder changed after planning; not uploaded: " + "; ".join(map(str, problems))


def find_already_uploaded(
    folders: list[ContentFolder], store: StateStore | None, channel_name: str | None = None
) -> tuple[dict[str, str], dict[str, dict]]:
    """Fingerprint each folder and look up prior live uploads of the same folder or content.

    Returns (fingerprints by folder, prior state item by folder)."""
    fingerprints: dict[str, str] = {}
    prior: dict[str, dict] = {}
    for folder in folders:
        key = str(folder.folder)
        fingerprints[key] = folder_fingerprint(folder)
        if store is not None:
            existing = store.find_prior_upload(key, fingerprints[key], channel_name)
            if existing:
                prior[key] = existing
    return fingerprints, prior


def describe_prior(existing: dict) -> str:
    if existing.get("youtube_video_id"):
        return (
            f"already uploaded as video {existing['youtube_video_id']} "
            f"(run {existing['run_id']}); use `retry` for unfinished stages"
        )
    return (
        f"a previous upload in run {existing['run_id']} has unknown remote state; "
        "check YouTube Studio, then use `retry --allow-uncertain-retry` if no video exists"
    )


def build_plans(
    folders: list[ContentFolder],
    config: AppConfig,
    publish_at: str | None = None,
    interval_hours: float | None = None,
    generate_llm: bool = False,
    now: datetime | None = None,
) -> list[UploadPlan]:
    validation = validate_folders(folders, config, now)
    blocking = [issue for issue in validation.issues if issue.level in {"error", "skipped"}]
    if blocking:
        raise ValueError("; ".join(f"{issue.folder}: {issue.message}" for issue in blocking))

    timestamps = calculate_schedule(publish_at, interval_hours, len(folders), now=now)
    current = now or datetime.now(UTC)
    stale = [
        f"{folder.folder}: JSON publish_at {folder.override.publish_at.isoformat()} "
        "is not in the future"
        for folder in folders
        if folder.override and folder.override.publish_at and folder.override.publish_at <= current
    ]
    if stale:
        raise ValueError("; ".join(stale))
    legacy = [folder for folder in folders if folder.layout != "v1"]
    provider = create_provider(config) if legacy and generate_llm and config.llm.enabled else None
    if provider is None:
        from .llm import OfflineProvider

        provider = OfflineProvider()

    plans: list[UploadPlan] = []
    for index, folder in enumerate(folders):
        if folder.layout == "v1":
            plans.append(_v1_plan(folder, config, timestamps[index]))
            continue
        description = folder.txt[0].read_text(encoding="utf-8") if folder.txt else ""
        request = MetadataRequest(folder, description, folder.category, config)
        metadata = provider.generate(request)
        provenance = provenance_for(provider)
        metadata = validate_metadata(apply_override(metadata, folder.override), config)
        metadata.youtube_category_id = config.youtube.category_for(folder.category)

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
                provenance=provenance,
            )
        )
    return plans


def _v1_plan(folder: ContentFolder, config: AppConfig, publish_at: datetime | None) -> UploadPlan:
    """A v1 folder's plan: metadata.json is final, so no LLM call and no rewriting."""
    metadata = v1_metadata(folder, config)
    metadata.youtube_category_id = config.youtube.category_for(folder.category)
    return UploadPlan(
        folder=str(folder.folder),
        category=folder.category,
        playlist_id=resolve_playlist(folder, config),
        layout="v1",
        kind=folder.v1_metadata.kind,
        mp4=str(folder.mp4[0]),
        thumbnail=str(folder.thumbnails[0]) if folder.thumbnails else None,
        captions=plan_captions(folder, config),
        metadata=metadata,
        publish_at=publish_at,
        privacy_status="private",
        provenance=v1_provenance(folder),
    )


def _upload_video_stage(
    store: StateStore,
    client: YouTubeClient,
    run_id: str,
    item_id: str,
    folder: str,
    mp4: Path,
    metadata: GeneratedMetadata,
    publish_at: str | None,
) -> tuple[str | None, ItemOutcome | None]:
    """Upload the video. Returns (video_id, None) on success or (None, outcome) on failure."""
    store.update_item(item_id, "uploading")
    store.add_event(run_id, item_id, "video_upload", "started")
    try:
        video_id = client.upload_video(
            mp4,
            metadata.title,
            metadata.description,
            metadata.tags,
            metadata.language,
            metadata.made_for_kids,
            metadata.contains_synthetic_media,
            publish_at,
            metadata.youtube_category_id,
        )
    except KeyboardInterrupt:
        message = "Interrupted during video upload; the video may exist on YouTube"
        store.update_item(
            item_id,
            "uncertain",
            error_class="KeyboardInterrupt",
            safe_error=message,
            failed_at=_now(),
        )
        store.add_event(run_id, item_id, "video_upload", "uncertain", message)
        raise
    except UncertainUploadError as exc:
        store.update_item(
            item_id,
            "uncertain",
            error_class=type(exc).__name__,
            safe_error=str(exc),
            failed_at=_now(),
        )
        store.add_event(run_id, item_id, "video_upload", "uncertain", str(exc))
        return None, ItemOutcome(folder, "uncertain", None, str(exc))
    except Exception as exc:
        store.update_item(
            item_id, "failed", error_class=type(exc).__name__, safe_error=str(exc), failed_at=_now()
        )
        store.add_event(run_id, item_id, "video_upload", "failed", str(exc))
        return None, ItemOutcome(folder, "failed", None, str(exc))
    store.update_item(item_id, "uploaded", youtube_video_id=video_id)
    store.add_event(run_id, item_id, "video_upload", "success")
    return video_id, None


def _finish_stages(
    store: StateStore,
    client: YouTubeClient,
    run_id: str,
    item_id: str,
    folder: str,
    video_id: str,
    thumbnail: Path | None,
    playlist_id: str | None,
    thumbnail_optional: bool = False,
    captions: dict[str, Path] | None = None,
    tracks: dict[str, dict] | None = None,
    captions_held: list[str] | None = None,
) -> ItemOutcome:
    """Run the thumbnail, caption and playlist stages independently. `thumbnail=None` or
    `playlist_id=None` means that stage is already done or not required.

    `tracks` is the stored state of every caption track by language; the ones in `captions`
    (language -> file) are uploaded now. `captions_held` explains tracks held back (uncertain,
    or captions turned off), which keep the item from completing.

    With `thumbnail_optional` (a Short), a refused thumbnail is a warning, not a failure."""
    errors: list[str] = []
    thumbnail_failed = False
    if thumbnail is not None:
        try:
            client.upload_thumbnail(video_id, thumbnail)
        except Exception as exc:
            if thumbnail_optional:
                store.update_item(item_id, "thumbnail_uploaded", thumbnail_state="skipped")
                store.add_event(run_id, item_id, "thumbnail", "warning", str(exc))
            else:
                thumbnail_failed = True
                errors.append(f"thumbnail: {exc}")
                store.update_item(
                    item_id,
                    "thumbnail_pending",
                    thumbnail_state="failed",
                    error_class=type(exc).__name__,
                    safe_error=str(exc),
                    failed_at=_now(),
                )
                store.add_event(run_id, item_id, "thumbnail", "failed", str(exc))
        else:
            store.update_item(item_id, "thumbnail_uploaded", thumbnail_state="uploaded")
            store.add_event(run_id, item_id, "thumbnail", "success")

    captions_failed = bool(captions_held)
    errors.extend(captions_held or [])
    tracks = dict(tracks or {})
    for language, path in (captions or {}).items():
        track = dict(tracks.get(language) or {"file": path.name})
        try:
            track["caption_id"] = client.upload_caption(video_id, language, path)
        except Exception as exc:
            # An HTTP reply means YouTube refused it; anything else may have added the track.
            track["state"] = "failed" if _http_status(exc) is not None else CAPTION_UNCERTAIN
            captions_failed = True
            errors.append(f"captions {language}: {exc}")
            tracks[language] = track
            store.update_item(
                item_id,
                "captions_pending",
                captions_json=json.dumps(tracks, sort_keys=True),
                error_class=type(exc).__name__,
                safe_error=str(exc),
                failed_at=_now(),
            )
            store.add_event(run_id, item_id, f"captions:{language}", track["state"], str(exc))
        else:
            track["state"] = "uploaded"
            tracks[language] = track
            store.update_item(
                item_id, "captions_pending", captions_json=json.dumps(tracks, sort_keys=True)
            )
            store.add_event(run_id, item_id, f"captions:{language}", "success")

    playlist_failed = False
    if playlist_id:
        try:
            client.insert_playlist(video_id, playlist_id)
        except Exception as exc:
            playlist_failed = True
            errors.append(f"playlist: {exc}")
            store.update_item(
                item_id,
                "playlist_pending",
                playlist_state="failed",
                error_class=type(exc).__name__,
                safe_error=str(exc),
                failed_at=_now(),
            )
            store.add_event(run_id, item_id, "playlist", "failed", str(exc))
        else:
            store.update_item(item_id, "playlist_inserted", playlist_state="inserted")
            store.add_event(run_id, item_id, "playlist", "success")

    if thumbnail_failed or captions_failed or playlist_failed:
        # The status names the first stage still to do.
        if thumbnail_failed:
            store.update_item(item_id, "thumbnail_pending")
        elif captions_failed:
            store.update_item(item_id, "captions_pending")
        else:
            store.update_item(item_id, "playlist_pending")
        return ItemOutcome(folder, "partial", video_id, "; ".join(errors))
    store.update_item(item_id, "completed")
    return ItemOutcome(folder, "completed", video_id)


def _http_status(exc: BaseException) -> int | None:
    code = getattr(getattr(exc, "resp", None), "status", None)
    return code if isinstance(code, int) else None


def execute_uploads(
    folders: list[ContentFolder],
    plans: list[UploadPlan],
    fingerprints: dict[str, str],
    store: StateStore,
    client: YouTubeClient,
    run_id: str,
    channel_name: str | None = None,
    records_dir: Path | None = None,
) -> list[ItemOutcome]:
    """Live upload of already-validated, already-deduplicated plans. With `records_dir`, a
    readable Markdown record of each uploaded item is written there (see `records`)."""
    outcomes: list[ItemOutcome] = []
    try:
        for folder, plan in zip(folders, plans, strict=True):
            current: str | None = None
            try:
                key = str(folder.folder)
                # Re-check right before uploading, in case another run recorded it meanwhile.
                existing = store.find_prior_upload(key, fingerprints[key], channel_name)
                if existing:
                    item_id = store.create_item(
                        run_id,
                        key,
                        fingerprints[key],
                        plan.category,
                        plan.playlist_id,
                        plan.metadata.model_dump(),
                        None,
                        "skipped",
                    )
                    store.add_event(
                        run_id, item_id, "duplicate_check", "skipped", describe_prior(existing)
                    )
                    outcomes.append(
                        ItemOutcome(
                            key,
                            "skipped",
                            existing.get("youtube_video_id"),
                            describe_prior(existing),
                        )
                    )
                    continue

                publish_at = plan.publish_at.isoformat() if plan.publish_at else None
                item_id = store.create_item(
                    run_id,
                    key,
                    fingerprints[key],
                    plan.category,
                    plan.playlist_id,
                    plan.metadata.model_dump(),
                    publish_at,
                    "validated",
                    provenance=plan.provenance.model_dump() if plan.provenance else None,
                )
                current = item_id
                store.update_item(
                    item_id,
                    "validated",
                    playlist_state="pending" if plan.playlist_id else "not_required",
                    thumbnail_state="pending" if plan.thumbnail else "not_required",
                    captions_json=json.dumps(
                        {
                            language: {"file": Path(path).name, "state": "pending"}
                            for language, path in plan.captions.items()
                        },
                        sort_keys=True,
                    )
                    if plan.captions
                    else None,
                )
                changed = changed_since_planning(key) if plan.layout == "v1" else None
                if changed:
                    store.update_item(
                        item_id,
                        "failed",
                        error_class="ContentChanged",
                        safe_error=changed,
                        failed_at=_now(),
                    )
                    store.add_event(run_id, item_id, "seal_check", "failed", changed)
                    outcomes.append(ItemOutcome(key, "failed", None, changed))
                    continue
                video_id, failure = _upload_video_stage(
                    store, client, run_id, item_id, key, Path(plan.mp4), plan.metadata, publish_at
                )
                if failure is not None:
                    outcomes.append(failure)
                    continue
                assert video_id is not None
                outcomes.append(
                    _finish_stages(
                        store,
                        client,
                        run_id,
                        item_id,
                        key,
                        video_id,
                        Path(plan.thumbnail) if plan.thumbnail else None,
                        plan.playlist_id,
                        thumbnail_optional=plan.kind == "short",
                        captions={lang: Path(path) for lang, path in plan.captions.items()},
                        tracks=load_captions(store.get_item(item_id) or {}),
                    )
                )
            finally:
                if current and records_dir is not None:
                    write_record(store, records_dir, current)
    except KeyboardInterrupt as exc:
        store.update_run_status(run_id, "interrupted")
        raise RunInterrupted(outcomes) from exc
    store.update_run_status(run_id, run_status(outcomes))
    return outcomes


VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
VIDEO_ID_IN_URL = re.compile(r"(?:youtu\.be/|[?&]v=|/video/|/shorts/|/live/)([A-Za-z0-9_-]{11})")


def parse_video_id(value: str) -> str:
    """A YouTube video ID, given as the ID itself or inside a watch, youtu.be, Shorts or
    YouTube Studio link. Raises ValueError otherwise."""
    value = value.strip()
    if VIDEO_ID.fullmatch(value):
        return value
    match = VIDEO_ID_IN_URL.search(value)
    if match:
        return match.group(1)
    raise ValueError(
        f"Not a YouTube video ID or link: {value!r} (an ID has 11 letters, digits, - or _)"
    )


def record_manual_upload(
    folder: ContentFolder, video_id: str, store: StateStore, channel_name: str | None
) -> tuple[str, str]:
    """Record a folder that was uploaded by hand as completed with this video ID. Local only.

    Refuses a folder (or identical content) already recorded for this channel. Returns
    (run_id, item_id)."""
    key = str(folder.folder)
    if folder.layout == "v1" and not (folder.folder / "ready.json").is_file():
        raise ValueError(f"{key}: not sealed (no ready.json), so its content cannot be identified")
    fingerprint = folder_fingerprint(folder)
    existing = store.find_prior_upload(key, fingerprint, channel_name)
    if existing:
        raise ValueError(
            f"{key}: already recorded as video {existing['youtube_video_id'] or 'unknown'} "
            f"(run {existing['run_id']}); use `forget` first to replace it"
        )
    metadata: dict = {}
    provenance = None
    if folder.layout == "v1" and folder.v1_metadata is not None:
        meta = folder.v1_metadata
        metadata = {
            "title": meta.title,
            "description": sf.final_description(meta),
            "tags": list(meta.tags),
            "language": meta.language,
            "made_for_kids": meta.made_for_kids,
            "contains_synthetic_media": meta.contains_synthetic_media,
        }
        provenance = v1_provenance(folder).model_dump()
    run_id = store.create_run("manual", dry_run=False, channel_name=channel_name)
    item_id = store.create_item(
        run_id,
        key,
        fingerprint,
        folder.category,
        None,
        metadata,
        None,
        "completed",
        provenance=provenance,
    )
    store.update_item(
        item_id,
        "completed",
        youtube_video_id=video_id,
        thumbnail_state="manual",
        playlist_state="manual",
    )
    store.add_event(
        run_id, item_id, "manual_record", "success", "uploaded by hand; recorded with mark-uploaded"
    )
    store.update_run_status(run_id, "completed")
    return run_id, item_id


def run_status(outcomes: list[ItemOutcome]) -> str:
    statuses = {outcome.status for outcome in outcomes}
    if "uncertain" in statuses or "blocked" in statuses:
        return "needs_attention"
    if statuses & {"failed", "partial"}:
        return "partial_failure"
    return "completed"


def execute_retry(
    items: list[dict],
    store: StateStore,
    client: YouTubeClient,
    config: AppConfig,
    allow_uncertain: bool = False,
    allow_changed_content: bool = False,
    now: datetime | None = None,
    records_dir: Path | None = None,
) -> list[ItemOutcome]:
    """Retry only the unfinished stages of recorded items, reusing the stored metadata and
    schedule. Never re-uploads an item with a recorded video ID."""
    outcomes: list[ItemOutcome] = []
    try:
        for item in items:
            try:
                outcomes.append(
                    _retry_item(
                        item, store, client, config, allow_uncertain, allow_changed_content, now
                    )
                )
            finally:
                if records_dir is not None:
                    write_record(store, records_dir, item["id"])
    except KeyboardInterrupt as exc:
        raise RunInterrupted(outcomes) from exc
    return outcomes


def retry_blocker(item: dict, allow_uncertain: bool, now: datetime | None = None) -> str | None:
    """Why this item cannot be retried without operator action (local checks only)."""
    if item["youtube_video_id"]:
        return None
    if item["status"] in UNCERTAIN_STATUSES and not allow_uncertain:
        return (
            "Remote state is uncertain: the upload was interrupted or did not confirm, so the "
            "video may already exist. Check YouTube Studio; if it is not there, rerun with "
            "--allow-uncertain-retry (otherwise you will get a duplicate)."
        )
    if item["publish_at"]:
        scheduled = datetime.fromisoformat(item["publish_at"])
        if scheduled <= (now or datetime.now(UTC)):
            return (
                f"The stored publish time {item['publish_at']} has passed; YouTube would reject "
                "it. Run `upload` again with a new --publish-at."
            )
    return None


def _retry_item(
    item: dict,
    store: StateStore,
    client: YouTubeClient,
    config: AppConfig,
    allow_uncertain: bool,
    allow_changed_content: bool,
    now: datetime | None,
) -> ItemOutcome:
    folder_path = item["folder_path"]
    item_id = item["id"]
    run_id = item["run_id"]
    video_id = item["youtube_video_id"]
    if item["status"] in DONE_STATUSES:
        return ItemOutcome(folder_path, "nothing_to_do", video_id, item["status"])

    blocker = retry_blocker(item, allow_uncertain, now)
    if blocker:
        return ItemOutcome(folder_path, "blocked", video_id, blocker)

    needs_thumbnail = item["thumbnail_state"] not in THUMBNAIL_DONE
    tracks = load_captions(item)
    if not video_id:
        # A new video has none of the old tracks.
        tracks = {
            lang: {"file": track["file"], "state": "pending"} for lang, track in tracks.items()
        }
    to_send = captions_to_send(tracks, allow_uncertain)
    held: list[str] = []
    uncertain = [lang for lang, t in tracks.items() if t["state"] == CAPTION_UNCERTAIN]
    if uncertain and not allow_uncertain:
        held.append(
            f"captions {', '.join(uncertain)}: upload did not confirm; check YouTube Studio, "
            "then retry with --allow-uncertain-retry if the track is missing"
        )
    if to_send and not config.youtube.upload_captions:
        held.append(
            f"captions {', '.join(to_send)}: not uploaded, [youtube] upload_captions is off"
        )
        to_send = []
    content: ContentFolder | None = None
    if not video_id or needs_thumbnail or to_send:
        try:
            found = discover(folder_path, item["category"])
        except ValueError as exc:
            return ItemOutcome(folder_path, "blocked", video_id, f"Folder unavailable: {exc}")
        valid, errors = split_valid(found, config)
        if len(found) != 1 or not valid:
            detail = "; ".join(issue.message for issue in errors) or "not a single content folder"
            return ItemOutcome(folder_path, "blocked", video_id, f"Folder is not valid: {detail}")
        content = valid[0]
        if folder_fingerprint(content) != item["fingerprint"] and not allow_changed_content:
            return ItemOutcome(
                folder_path,
                "blocked",
                video_id,
                "Content files changed since the original run; rerun with "
                "--allow-changed-content to retry with the current files.",
            )

    if not video_id:
        assert content is not None
        if content.layout == "v1":
            changed = changed_since_planning(content.folder)
            if changed:
                return ItemOutcome(folder_path, "blocked", None, changed)
        metadata = GeneratedMetadata.model_validate(json.loads(item["metadata_json"]))
        video_id, failure = _upload_video_stage(
            store,
            client,
            run_id,
            item_id,
            folder_path,
            content.mp4[0],
            metadata,
            item["publish_at"],
        )
        if failure is not None:
            return failure
        assert video_id is not None
        needs_thumbnail = True
        if tracks:
            store.update_item(item_id, "uploaded", captions_json=json.dumps(tracks, sort_keys=True))

    playlist_needed = bool(item["playlist_id"]) and item["playlist_state"] != "inserted"
    is_short = bool(content and content.v1_metadata and content.v1_metadata.kind == "short")
    return _finish_stages(
        store,
        client,
        run_id,
        item_id,
        folder_path,
        video_id,
        content.thumbnails[0] if (needs_thumbnail and content and content.thumbnails) else None,
        item["playlist_id"] if playlist_needed else None,
        thumbnail_optional=is_short,
        captions={lang: content.folder / "captions" / tracks[lang]["file"] for lang in to_send}
        if content
        else None,
        tracks=tracks,
        captions_held=held,
    )
