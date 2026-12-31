"""Readable upload records: one Markdown file per uploaded item, outside the content folders.

The SQLite database stays authoritative; these files are a convenience copy for people,
rewritten after every live upload or retry of the item. They are never read back."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from .state import StateStore

STUDIO_URL = "https://studio.youtube.com/video/{}/edit"
WATCH_URL = "https://youtu.be/{}"


def record_path(records_dir: Path, item: dict) -> Path:
    """Stable per item: `<date>-<folder name>-<item id prefix>.md`."""
    date = (item.get("created_at") or "")[:10] or "undated"
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(item["folder_path"]).name).strip("-") or "item"
    return records_dir / f"{date}-{name}-{item['id'][:8]}.md"


def _parse(timestamp: str | None) -> datetime | None:
    if not timestamp:
        return None
    try:
        return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return None


def _duration(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _video_file(folder: Path) -> Path | None:
    """The folder's MP4, by name only (no content is read)."""
    v1 = folder / "video.mp4"
    if v1.is_file():
        return v1
    found = [p for p in folder.glob("*.mp4") if not p.name.startswith(".")]
    return found[0] if len(found) == 1 else None


def _cell(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).replace("|", "\\|").replace("\n", " ")


def _captions_cell(item: dict) -> str:
    tracks = json.loads(item["captions_json"]) if item.get("captions_json") else {}
    if not tracks:
        return "none"
    return ", ".join(f"{lang} ({track['state']})" for lang, track in sorted(tracks.items()))


def render_record(item: dict, run: dict | None, events: list[dict]) -> str:
    metadata = json.loads(item["metadata_json"]) if item.get("metadata_json") else {}
    provenance = json.loads(item["provenance_json"]) if item.get("provenance_json") else {}
    video_id = item.get("youtube_video_id")
    folder = Path(item["folder_path"])

    started = finished = None
    for event in events:
        if event["stage"] == "video_upload" and event["status"] == "started":
            started = event["created_at"]  # the latest attempt wins
            finished = None
        elif event["stage"] == "video_upload" and event["status"] != "started":
            finished = event["created_at"]
    start_dt, end_dt = _parse(started), _parse(finished)
    seconds = (end_dt - start_dt).total_seconds() if start_dt and end_dt else None

    video_file = _video_file(folder)
    size = video_file.stat().st_size if video_file else None

    rows: list[tuple[str, object]] = [("Status", item["status"])]
    if video_id:
        rows += [
            ("Video ID", video_id),
            ("YouTube Studio", STUDIO_URL.format(video_id)),
            ("Watch link", WATCH_URL.format(video_id)),
        ]
    else:
        rows.append(("Video ID", "none (no video was confirmed on YouTube)"))
    if run:
        channel = run.get("channel_name") or "default"
        if run.get("channel_id"):
            channel += f" ({run['channel_id']})"
        rows += [("Channel", channel), ("Run", run["id"])]
    manual = bool(run and run.get("kind") == "manual")
    if manual:
        rows.append(("Uploaded", "by hand; recorded with mark-uploaded"))
    rows.append(("Folder", folder))
    if provenance.get("provider") == "serendipity-format":
        rows.append(("Layout", f"serendipity-format v1, made by {provenance.get('producer')}"))
    else:
        rows.append(("Layout", "legacy"))
        if provenance.get("provider"):
            model = f" ({provenance['model']})" if provenance.get("model") else ""
            rows.append(("Metadata from", f"{provenance['provider']}{model}"))
    if start_dt:
        rows.append(("Upload started", started))
    if end_dt:
        rows.append(("Upload ended", finished))
    if seconds is not None:
        rows.append(("Upload time", _duration(seconds)))
    if size is not None:
        rows.append(("Video file size", _size(size)))
        if seconds and seconds >= 1:
            rows.append(("Average speed", f"{size * 8 / seconds / 1_000_000:.1f} Mbit/s"))
    rows += [
        ("Privacy", "as set by hand in YouTube Studio" if manual else "private"),
        ("Publish at", item.get("publish_at") or "not scheduled"),
        ("Category", item.get("category") or "none"),
        ("YouTube category ID", metadata.get("youtube_category_id", "")),
        ("Playlist", item.get("playlist_id") or "none"),
        ("Thumbnail", item.get("thumbnail_state")),
        ("Playlist insert", item.get("playlist_state")),
        ("Captions", _captions_cell(item)),
        ("Made for kids", metadata.get("made_for_kids")),
        ("Contains synthetic media", metadata.get("contains_synthetic_media")),
        ("Language", metadata.get("language")),
    ]
    if item.get("safe_error"):
        rows.append(("Last error", item["safe_error"]))

    lines = [
        f"# Upload record: {metadata.get('title') or folder.name}",
        "",
        "Written by myvideo-uploader. The state database is authoritative; this file is a "
        "readable copy and is rewritten on retry.",
        "",
        "| | |",
        "|---|---|",
        *(f"| {label} | {_cell(value)} |" for label, value in rows),
        "",
        "## Tags",
        "",
        ", ".join(metadata.get("tags") or []) or "none",
        "",
        "## Description",
        "",
        "```text",
        metadata.get("description", ""),
        "```",
        "",
        "## Events",
        "",
        "| Time (UTC) | Stage | Result | Message |",
        "|---|---|---|---|",
        *(
            f"| {e['created_at']} | {e['stage']} | {e['status']} "
            f"| {_cell(e['safe_message'] or '')} |"
            for e in events
        ),
        "",
        f"_Updated {datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}_",
        "",
    ]
    return "\n".join(lines)


def write_record(store: StateStore, records_dir: Path, item_id: str) -> Path | None:
    """Write or rewrite the record of one item. Never raises: a record is a convenience, and
    failing to write it must not fail an upload. Returns the path, or None."""
    try:
        item = store.get_item(item_id)
        if item is None:
            return None
        run = store.get_run(item["run_id"])
        path = record_path(records_dir, item)
        records_dir.mkdir(parents=True, exist_ok=True)
        try:
            records_dir.chmod(0o700)
        except OSError:
            pass
        temporary = path.with_suffix(".md.tmp")
        temporary.write_text(render_record(item, run, store.item_events(item_id)), "utf-8")
        os.replace(temporary, path)
        return path
    except Exception as exc:  # noqa: BLE001 - see docstring
        try:
            store.add_event(None, item_id, "record", "failed", str(exc))
        except Exception:  # noqa: BLE001
            pass
        return None


def mark_forgotten(records_dir: Path, item: dict) -> Path | None:
    """Append a note to the item's record that its local state was removed. The record is
    kept: it may hold the ID of a video that still exists on YouTube."""
    path = record_path(records_dir, item)
    if not path.is_file():
        return None
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(
            f"\n**Forgotten {stamp}:** removed from the state database with `forget`. "
            "Anything on YouTube is unchanged.\n"
        )
    return path
