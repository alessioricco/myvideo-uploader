from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from .config import ConfigError, load_config
from .discovery import discover
from .models import ValidationIssue
from .state import StateStore, content_fingerprint
from .validation import validate_folders
from .workflow import build_plans

app = typer.Typer(add_completion=False, help="Local, manual YouTube uploader")


def _config_or_exit(config_path: str | None) -> object:
    try:
        return load_config(config_path)
    except ConfigError as exc:
        typer.echo(f"Configuration error: {exc}", err=True)
        raise typer.Exit(code=3) from exc


def _json_issues(issues: list[ValidationIssue]) -> list[dict]:
    return [issue.model_dump() for issue in issues]


@app.command("discover")
def discover_command(
    path: Annotated[str, typer.Argument(help="Root, category, or content folder")],
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    category: Annotated[str | None, typer.Option("--category", help="Explicit category")] = None,
    json_output: Annotated[bool, typer.Option("--json", help="JSON output")] = False,
) -> None:
    """Recursively discover candidate content folders."""
    try:
        app_config = _config_or_exit(config)
        folders = discover(path, category)
        result = validate_folders(folders, app_config)
    except (ConfigError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc

    if json_output:
        typer.echo(
            json.dumps(
                {
                    "valid": result.valid,
                    "folders": [
                        {
                            "folder": str(folder.folder),
                            "category": folder.category,
                            "playlist_id": folder.override.playlist_id
                            if folder.override
                            else (
                                app_config.playlists.get(folder.category)
                                if folder.category
                                else None
                            ),
                            "mp4": [str(item) for item in folder.mp4],
                            "txt": [str(item) for item in folder.txt],
                            "thumbnails": [str(item) for item in folder.thumbnails],
                            "json": [str(item) for item in folder.json],
                        }
                        for folder in folders
                    ],
                    "issues": _json_issues(result.issues),
                },
                indent=2,
            )
        )
    else:
        for folder in folders:
            state = (
                "valid"
                if not any(
                    issue.folder == str(folder.folder) and issue.level == "error"
                    for issue in result.issues
                )
                else "invalid"
            )
            typer.echo(f"{state}: {folder.folder}")
            typer.echo(f"  category: {folder.category or 'ambiguous'}")
        for issue in result.issues:
            typer.echo(
                f"{issue.level}: {issue.folder}: {issue.message}", err=issue.level == "error"
            )

    if not result.valid:
        raise typer.Exit(code=2)


@app.command("validate")
def validate(
    path: Annotated[str, typer.Argument(help="Root, category, or content folder")],
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    category: Annotated[str | None, typer.Option("--category", help="Explicit category")] = None,
    json_output: Annotated[bool, typer.Option("--json", help="JSON output")] = False,
) -> None:
    """Run local discovery and validation only."""
    try:
        app_config = _config_or_exit(config)
        folders = discover(path, category)
        result = validate_folders(folders, app_config)
    except (ConfigError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc

    if json_output:
        typer.echo(
            json.dumps(
                {
                    "valid": result.valid,
                    "folders": [str(folder.folder) for folder in folders],
                    "issues": _json_issues(result.issues),
                },
                indent=2,
            )
        )
    else:
        for issue in result.issues:
            typer.echo(
                f"{issue.level}: {issue.folder}: {issue.message}", err=issue.level == "error"
            )
        typer.echo("valid" if result.valid else "invalid")
    if not result.valid:
        raise typer.Exit(code=2)


@app.command("plan")
def plan(
    path: Annotated[str, typer.Argument(help="Root, category, or content folder")],
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    category: Annotated[str | None, typer.Option("--category", help="Explicit category")] = None,
    publish_at: Annotated[
        str | None, typer.Option("--publish-at", help="ISO 8601 UTC schedule")
    ] = None,
    interval_hours: Annotated[
        float | None, typer.Option("--interval-hours", help="Schedule interval")
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Do not create state or call APIs")
    ] = True,
    json_output: Annotated[bool, typer.Option("--json", help="JSON output")] = False,
) -> None:
    """Prepare a local plan without network calls or state mutation."""
    app_config = _config_or_exit(config)
    try:
        folders = discover(path, category)
        plans = build_plans(
            folders,
            app_config,
            publish_at=publish_at,
            interval_hours=interval_hours,
            generate_llm=False,
        )
    except (ValueError, RuntimeError) as exc:
        typer.echo(f"Plan error: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    payload = [item.model_dump(mode="json") for item in plans]
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
    else:
        for item in payload:
            typer.echo(f"folder: {item['folder']}")
            typer.echo(f"  title: {item['metadata']['title']}")
            typer.echo(f"  playlist: {item['playlist_id'] or 'none'}")
            typer.echo(f"  publish_at: {item['publish_at'] or 'not scheduled'}")
            typer.echo(f"  privacy: {item['privacy_status']}")


@app.command("upload")
def upload(
    path: Annotated[str, typer.Argument(help="Root, category, or content folder")],
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    category: Annotated[str | None, typer.Option("--category", help="Explicit category")] = None,
    publish_at: Annotated[
        str | None, typer.Option("--publish-at", help="ISO 8601 UTC schedule")
    ] = None,
    interval_hours: Annotated[
        float | None, typer.Option("--interval-hours", help="Schedule interval")
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Do not authenticate or upload")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Confirm live upload")] = False,
) -> None:
    """Upload valid folders privately, unless --dry-run is set."""
    app_config = _config_or_exit(config)
    try:
        folders = discover(path, category)
        plans = build_plans(
            folders,
            app_config,
            publish_at=publish_at,
            interval_hours=interval_hours,
            generate_llm=False if dry_run else app_config.llm.enabled,
        )
    except (ValueError, RuntimeError) as exc:
        typer.echo(f"Upload planning error: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    if dry_run:
        for item in plans:
            typer.echo(f"dry-run: {item.folder}: {item.metadata.title}")
        return

    if not yes:
        typer.echo("Live upload refused: pass --yes to confirm.", err=True)
        raise typer.Exit(code=2)

    schedule_warning = "with scheduled publication" if publish_at else "without scheduling"
    typer.echo(
        f"WARNING: This will privately upload {len(plans)} folder(s) {schedule_warning}. "
        "No video will be made public by this tool."
    )

    store = StateStore(app_config.state.database_path)
    run_id = store.create_run("upload", dry_run=False)
    failures = 0
    from .youtube_client import YouTubeAdapter

    client = YouTubeAdapter(
        app_config.youtube.client_secrets_file,
        app_config.youtube.token_file,
    )

    for folder, plan in zip(folders, plans, strict=True):
        fingerprint = content_fingerprint(
            [*folder.mp4, *folder.txt, *folder.thumbnails, *folder.json]
        )
        item_id = store.create_item(
            run_id,
            str(folder.folder),
            fingerprint,
            plan.category,
            plan.playlist_id,
            plan.metadata.model_dump(),
            plan.publish_at.isoformat() if plan.publish_at else None,
            "uploading",
        )
        try:
            video_id = client.upload_video(
                Path(plan.mp4),
                plan.metadata.title,
                plan.metadata.description,
                plan.metadata.tags,
                plan.metadata.language,
                plan.metadata.made_for_kids,
                plan.metadata.contains_synthetic_media,
                plan.publish_at.isoformat() if plan.publish_at else None,
            )
            store.update_item(item_id, "uploaded", youtube_video_id=video_id)
            store.add_event(run_id, item_id, "video_upload", "success")

            client.upload_thumbnail(video_id, Path(plan.thumbnail))
            store.update_item(item_id, "thumbnail_uploaded", thumbnail_state="uploaded")
            store.add_event(run_id, item_id, "thumbnail", "success")

            if plan.playlist_id:
                try:
                    client.insert_playlist(video_id, plan.playlist_id)
                    store.update_item(item_id, "playlist_inserted", playlist_state="inserted")
                    store.add_event(run_id, item_id, "playlist", "success")
                except Exception as exc:
                    store.update_item(
                        item_id,
                        "playlist_pending",
                        playlist_state="failed",
                        error_class=type(exc).__name__,
                        safe_error=str(exc),
                        failed_at="datetime('now')",
                    )
                    store.add_event(run_id, item_id, "playlist", "failed", str(exc))
                    failures += 1
            else:
                store.update_item(item_id, "completed")
        except Exception as exc:
            failures += 1
            store.update_item(
                item_id,
                "failed",
                error_class=type(exc).__name__,
                safe_error=str(exc),
                failed_at="datetime('now')",
            )
            store.add_event(run_id, item_id, "video_upload", "failed", str(exc))
            typer.echo(f"failed: {folder.folder}: {exc}", err=True)
        else:
            if plan.playlist_id:
                current = store.get_item_by_folder(str(folder.folder))
                if current and current["status"] != "playlist_pending":
                    store.update_item(item_id, "completed")
            typer.echo(f"uploaded: {folder.folder}")

    store.update_run_status(run_id, "completed" if failures == 0 else "partial_failure")
    if failures:
        raise typer.Exit(code=1)


@app.command("status")
def status(
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    run_id: Annotated[str | None, typer.Option("--run-id", help="Specific run")] = None,
    json_output: Annotated[bool, typer.Option("--json", help="JSON output")] = False,
) -> None:
    """List local SQLite runs and item states."""
    app_config = _config_or_exit(config)
    store = StateStore(app_config.state.database_path)
    status_rows = store.list_status(run_id)
    if json_output:
        typer.echo(json.dumps(status_rows, indent=2))
    else:
        for row in status_rows:
            run = row["run"]
            typer.echo(
                f"run {run['id']}: {run['status']} ({'dry-run' if run['dry_run'] else 'live'})"
            )
            for item in row["items"]:
                typer.echo(
                    f"  {item['folder_path']}: {item['status']} "
                    f"video={item['youtube_video_id'] or 'none'} "
                    f"thumbnail={item['thumbnail_state']} playlist={item['playlist_state']}"
                )
        if not status_rows:
            typer.echo("No runs found.")


@app.command("retry")
def retry(
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    run_id: Annotated[str | None, typer.Option("--run-id", help="Run to retry")] = None,
    folder: Annotated[str | None, typer.Option("--folder", help="Folder to retry")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Report retry plan only")] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Confirm live retry")] = False,
    allow_uncertain_retry: Annotated[
        bool, typer.Option("--allow-uncertain-retry", help="Permit uncertain remote retry")
    ] = False,
) -> None:
    """Retry unfinished stages without duplicating a known video upload."""
    if not run_id and not folder:
        typer.echo("Retry requires --run-id or --folder.", err=True)
        raise typer.Exit(code=2)
    app_config = _config_or_exit(config)
    store = StateStore(app_config.state.database_path)

    if run_id:
        rows = store.list_status(run_id)
    else:
        item = store.get_item_by_folder(folder or "")
        rows = [{"run": {"id": item["run_id"]}, "items": [item]}] if item else []

    if dry_run:
        for row in rows:
            for item in row["items"]:
                typer.echo(
                    f"{item['folder_path']}: {item['status']} "
                    f"video={item['youtube_video_id'] or 'none'}"
                )
        return
    if not yes:
        typer.echo("Live retry refused: pass --yes to confirm.", err=True)
        raise typer.Exit(code=2)

    from .youtube_client import YouTubeAdapter

    client = YouTubeAdapter(
        app_config.youtube.client_secrets_file,
        app_config.youtube.token_file,
    )
    failures = 0
    for row in rows:
        run_id_value = row["run"]["id"]
        for item in row["items"]:
            item_id = item["id"]
            video_id = item["youtube_video_id"]
            folder_path = Path(item["folder_path"])
            try:
                if not video_id:
                    if item["status"] == "uncertain" and not allow_uncertain_retry:
                        raise RuntimeError(
                            "Remote state is uncertain; pass --allow-uncertain-retry"
                        )
                    folders = discover(folder_path, item["category"])
                    plans = build_plans(folders, app_config)
                    if not plans:
                        raise RuntimeError("Folder is no longer discoverable")
                    plan = plans[0]
                    video_id = client.upload_video(
                        Path(plan.mp4),
                        plan.metadata.title,
                        plan.metadata.description,
                        plan.metadata.tags,
                        plan.metadata.language,
                        plan.metadata.made_for_kids,
                        plan.metadata.contains_synthetic_media,
                        plan.publish_at.isoformat() if plan.publish_at else None,
                    )
                    store.update_item(item_id, "uploaded", youtube_video_id=video_id)
                    store.add_event(run_id_value, item_id, "video_upload", "success")

                if item["thumbnail_state"] != "uploaded":
                    folders = discover(folder_path, item["category"])
                    if not folders or not folders[0].thumbnails:
                        raise RuntimeError("Thumbnail is no longer available")
                    client.upload_thumbnail(video_id, folders[0].thumbnails[0])
                    store.update_item(item_id, "thumbnail_uploaded", thumbnail_state="uploaded")
                    store.add_event(run_id_value, item_id, "thumbnail", "success")

                if item["playlist_id"] and item["playlist_state"] != "inserted":
                    client.insert_playlist(video_id, item["playlist_id"])
                    store.update_item(item_id, "completed", playlist_state="inserted")
                    store.add_event(run_id_value, item_id, "playlist", "success")
                else:
                    store.update_item(item_id, "completed")
                typer.echo(f"retried: {item['folder_path']}")
            except Exception as exc:
                failures += 1
                store.update_item(
                    item_id,
                    "failed",
                    error_class=type(exc).__name__,
                    safe_error=str(exc),
                    failed_at="datetime('now')",
                )
                store.add_event(run_id_value, item_id, "retry", "failed", str(exc))
                typer.echo(f"failed: {item['folder_path']}: {exc}", err=True)
    if failures:
        raise typer.Exit(code=1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
