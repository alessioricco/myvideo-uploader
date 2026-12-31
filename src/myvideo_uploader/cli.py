from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer

from .config import AppConfig, ConfigError, load_config
from .discovery import discover
from .models import ContentFolder, UploadPlan, ValidationIssue
from .playlists import resolve_playlist
from .progress import UploadProgress
from .records import mark_forgotten, write_record
from .routing import Routing, route_folders, route_of
from .state import StateStore
from .validation import validate_folders
from .workflow import (
    DONE_STATUSES,
    ItemOutcome,
    RunInterrupted,
    build_plans,
    captions_to_send,
    describe_prior,
    execute_retry,
    execute_uploads,
    find_already_uploaded,
    load_captions,
    only_errors,
    parse_video_id,
    record_manual_upload,
    retry_blocker,
    split_valid,
)
from .youtube_client import ChannelInfo, YouTubeClient

app = typer.Typer(
    add_completion=False,
    help="Local, manual uploader for YouTube. Run any command with -h for its options.",
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _config_or_exit(config_path: str | None) -> AppConfig:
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
                            "layout": folder.layout,
                            "category": folder.category,
                            "playlist_id": resolve_playlist(folder, app_config),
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
            levels = {issue.level for issue in result.issues if issue.folder == str(folder.folder)}
            state = (
                "invalid" if "error" in levels else "not ready" if "skipped" in levels else "valid"
            )
            layout = "serendipity-format v1" if folder.layout == "v1" else "legacy"
            typer.echo(f"{state}: {folder.folder}")
            typer.echo(f"  layout: {layout}")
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
    quick: Annotated[
        bool,
        typer.Option(
            "--quick", help="Check serendipity-format seals by file size only, not SHA-256"
        ),
    ] = False,
) -> None:
    """Run local discovery and validation only.

    Verifies the full SHA-256 of sealed serendipity-format folders, which reads every video;
    `discover` and `plan` check sizes only, and `upload` verifies SHA-256 right before each
    video is sent."""
    try:
        app_config = _config_or_exit(config)
        folders = discover(path, category)
        result = validate_folders(folders, app_config, checksums=not quick)
        # A bad channel.md, or one naming an unconfigured channel, blocks its folders.
        routing = route_folders(folders, app_config, require_channel=False)
        if routing.issues:
            result.issues.extend(routing.issues)
            result.valid = False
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


def _channel_config_or_exit(app_config: AppConfig, channel: str | None) -> AppConfig:
    try:
        return app_config.for_channel(channel)
    except ConfigError as exc:
        typer.echo(f"Configuration error: {exc}", err=True)
        raise typer.Exit(code=3) from exc


@dataclass
class _Group:
    """The folders of one run that go to one channel profile (None: no profiles)."""

    config: AppConfig
    folders: list[ContentFolder]
    fingerprints: dict[str, str]
    prior: dict[str, dict]

    @property
    def new_folders(self) -> list[ContentFolder]:
        return [folder for folder in self.folders if str(folder.folder) not in self.prior]


def _check_channel_name(app_config: AppConfig, channel: str | None) -> None:
    if channel is not None:
        _channel_config_or_exit(app_config, channel)


def _prepare(
    path: str,
    category: str | None,
    app_config: AppConfig,
    skip_invalid: bool,
    channel: str | None = None,
) -> tuple[list[_Group], list[ValidationIssue], Routing]:
    """Local-only preparation: discover, validate, route each folder to its channel (channel.md,
    else --channel), fingerprint, and check prior uploads per channel.

    Returns the issues that keep folders out: errors, v1 folders not sealed yet and folders
    for another channel (level "skipped"), which are left out without failing the run."""
    folders = discover(path, category)
    valid, blocking = split_valid(folders, app_config)
    routing = route_folders(valid, app_config, channel)
    blocking = [*blocking, *routing.issues]
    errors = only_errors(blocking)
    if errors and not skip_invalid:
        raise ValueError(
            "; ".join(f"{issue.folder}: {issue.message}" for issue in errors)
            + " (fix these, or pass --skip-invalid to process only the valid folders)"
        )
    store = StateStore.open_existing(app_config.state.database_path)
    groups = []
    for name, members in routing.groups.items():
        group_config = app_config.for_channel(name)
        fingerprints, prior = find_already_uploaded(members, store, group_config.active_channel)
        groups.append(_Group(group_config, members, fingerprints, prior))
    return groups, blocking, routing


def _all_prior(groups: list[_Group]) -> dict[str, dict]:
    return {key: value for group in groups for key, value in group.prior.items()}


def _report_skips(blocking: list[ValidationIssue], prior: dict[str, dict]) -> None:
    for issue in blocking:
        if issue.code == "other_channel":
            typer.echo(f"skipped (other channel): {issue.folder}: {issue.message}")
        elif issue.level == "skipped":
            typer.echo(f"skipped (not ready): {issue.folder}: {issue.message}")
        else:
            typer.echo(f"skipped (invalid): {issue.folder}: {issue.message}", err=True)
    for folder, existing in prior.items():
        typer.echo(f"skipped (duplicate): {folder}: {describe_prior(existing)}")


def _build_group_plans(
    groups: list[_Group],
    routing: Routing,
    publish_at: str | None,
    interval_hours: float | None,
    generate_llm: bool,
) -> list[tuple[_Group, list[UploadPlan]]]:
    if publish_at and len([group for group in groups if group.new_folders]) > 1:
        raise ValueError(
            "--publish-at with folders for several channels: schedule one channel at a time "
            "with --channel"
        )
    planned = []
    for group in groups:
        plans = build_plans(
            group.new_folders,
            group.config,
            publish_at=publish_at,
            interval_hours=interval_hours,
            generate_llm=generate_llm,
        )
        for item in plans:
            item.channel = group.config.active_channel
            route = routing.routes.get(item.folder)
            item.route = route.describe() if route else None
        planned.append((group, plans))
    return planned


@app.command("plan")
def plan(
    path: Annotated[str, typer.Argument(help="Root, category, or content folder")],
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    category: Annotated[str | None, typer.Option("--category", help="Explicit category")] = None,
    channel: Annotated[
        str | None,
        typer.Option(
            "--channel",
            help="Channel profile name, as configured under channels; channel.md files win",
        ),
    ] = None,
    publish_at: Annotated[
        str | None,
        typer.Option(
            "--publish-at", help="First publish time, ISO 8601 with timezone (2026-12-20T17:00:00Z)"
        ),
    ] = None,
    interval_hours: Annotated[
        float | None,
        typer.Option(
            "--interval-hours", help="Hours between scheduled videos when several are uploaded"
        ),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Do not create state or call APIs")
    ] = True,
    skip_invalid: Annotated[
        bool, typer.Option("--skip-invalid", help="Plan only the valid folders")
    ] = False,
    json_output: Annotated[bool, typer.Option("--json", help="JSON output")] = False,
) -> None:
    """Prepare a local plan without network calls or state mutation.

    Folders already uploaded (per local state) are excluded from the plan and schedule."""
    app_config = _config_or_exit(config)
    _check_channel_name(app_config, channel)
    try:
        groups, blocking, routing = _prepare(path, category, app_config, skip_invalid, channel)
        errors = only_errors(blocking)
        planned = _build_group_plans(groups, routing, publish_at, interval_hours, False)
    except ConfigError as exc:
        typer.echo(f"Configuration error: {exc}", err=True)
        raise typer.Exit(code=3) from exc
    except (ValueError, RuntimeError) as exc:
        typer.echo(f"Plan error: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    plans = [item for _, group_plans in planned for item in group_plans]
    to_plan = [folder for group in groups for folder in group.new_folders]
    prior = _all_prior(groups)
    payload = [item.model_dump(mode="json") for item in plans]
    folders_by_path = {str(folder.folder): folder for folder in to_plan}
    if json_output:
        typer.echo(
            json.dumps(
                {
                    "plans": payload,
                    "skipped_duplicates": {k: describe_prior(v) for k, v in prior.items()},
                    "not_ready": _json_issues(
                        [i for i in blocking if i.level == "skipped" and i.code != "other_channel"]
                    ),
                    "other_channel": _json_issues(
                        [i for i in blocking if i.code == "other_channel"]
                    ),
                    "invalid": _json_issues(errors),
                },
                indent=2,
            )
        )
    else:
        _report_skips(blocking, prior)
        for item in payload:
            if item["channel"]:
                typer.echo(f"channel: {item['channel']}")
            typer.echo(f"folder: {item['folder']}")
            if item["route"]:
                typer.echo(f"  chosen by: {item['route']}")
            if item["layout"] == "v1":
                producer = (item["provenance"] or {}).get("producer") or "unknown producer"
                typer.echo(f"  layout: serendipity-format v1 {item['kind']} ({producer})")
            else:
                typer.echo("  layout: legacy")
            typer.echo(f"  title: {item['metadata']['title']}")
            typer.echo(f"  tags: {', '.join(item['metadata']['tags']) or 'none'}")
            typer.echo(f"  thumbnail: {item['thumbnail'] or 'none'}")
            typer.echo(f"  captions: {_plan_captions_text(item, folders_by_path)}")
            typer.echo(f"  playlist: {item['playlist_id'] or 'none'}")
            typer.echo(f"  youtube category: {item['metadata']['youtube_category_id']}")
            typer.echo(f"  publish_at: {item['publish_at'] or 'not scheduled'}")
            typer.echo(f"  privacy: {item['privacy_status']}")
            typer.echo("  description:")
            for line in item["metadata"]["description"].splitlines() or [""]:
                typer.echo(f"    {line}")
    if errors:
        raise typer.Exit(code=2)


def _status_captions_text(item: dict) -> str:
    tracks = load_captions(item)
    if not tracks:
        return ""
    return " captions=" + ",".join(f"{lang}:{t['state']}" for lang, t in sorted(tracks.items()))


def _plan_captions_text(item: dict, folders_by_path: dict[str, ContentFolder]) -> str:
    if item["captions"]:
        return ", ".join(sorted(item["captions"]))
    folder = folders_by_path.get(item["folder"])
    if folder and folder.captions:
        names = ", ".join(path.name for path in folder.captions)
        return f"{names} (not uploaded: [youtube] upload_captions is off)"
    return "none"


def _make_client(app_config: AppConfig, captions: bool = False) -> YouTubeClient:
    """`captions`: this run will upload caption tracks, so ask for that permission too."""
    from .youtube_client import YouTubeAdapter

    return YouTubeAdapter(
        app_config.youtube.client_secrets_file,
        app_config.youtube.token_file,
        notify=lambda message: typer.echo(message, err=True),
        progress=UploadProgress(),
        captions=captions,
        channel_hint=app_config.youtube.expected_channel,
    )


def _authenticate_or_exit(client: YouTubeClient, app_config: AppConfig) -> ChannelInfo:
    """Log in, show which channel the login acts for, and stop if it is not the expected one."""
    try:
        client.authenticate()
        channel = client.channel()
    except Exception as exc:
        typer.echo(f"YouTube authentication failed: {exc}", err=True)
        raise typer.Exit(code=3) from exc
    typer.echo(f"YouTube channel: {channel.describe()}")
    expected = app_config.youtube.expected_channel
    if expected and not channel.matches(expected):
        # A sign-in for the wrong channel is useless to this profile and would make every
        # later run refuse too: throw it away, so the next run opens the browser again.
        app_config.youtube.token_file.unlink(missing_ok=True)
        typer.echo(
            f"Refusing: signed in as {channel.describe()}, but this channel profile is "
            f"{expected}. Nothing was uploaded, and that sign-in was discarded. Run again; in "
            f"the browser, pick {expected} on the 'Choose an account or brand account' screen.",
            err=True,
        )
        raise typer.Exit(code=3)
    if not expected:
        typer.echo(
            "Tip: set [youtube] expected_channel to refuse uploads to any other channel.",
            err=True,
        )
    return channel


def _print_outcomes(outcomes: list[ItemOutcome]) -> None:
    for outcome in outcomes:
        video = f" video={outcome.video_id}" if outcome.video_id else ""
        message = f": {outcome.message}" if outcome.message else ""
        typer.echo(
            f"{outcome.status}: {outcome.folder}{video}{message}",
            err=outcome.status in {"failed", "partial", "uncertain", "blocked"},
        )
    counts: dict[str, int] = {}
    for outcome in outcomes:
        counts[outcome.status] = counts.get(outcome.status, 0) + 1
    summary = ", ".join(f"{count} {status}" for status, count in sorted(counts.items()))
    typer.echo(f"Summary: {summary or 'nothing processed'}")


def _exit_code(outcomes: list[ItemOutcome], invalid: bool = False) -> int:
    statuses = {outcome.status for outcome in outcomes}
    if statuses & {"uncertain", "blocked"}:
        return 4
    if statuses & {"failed", "partial"}:
        return 1
    return 2 if invalid else 0


@app.command("upload")
def upload(
    path: Annotated[str, typer.Argument(help="Root, category, or content folder")],
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    category: Annotated[str | None, typer.Option("--category", help="Explicit category")] = None,
    channel: Annotated[
        str | None,
        typer.Option(
            "--channel",
            help="Channel profile name, as configured under channels; channel.md files win",
        ),
    ] = None,
    publish_at: Annotated[
        str | None,
        typer.Option(
            "--publish-at", help="First publish time, ISO 8601 with timezone (2026-12-20T17:00:00Z)"
        ),
    ] = None,
    interval_hours: Annotated[
        float | None,
        typer.Option(
            "--interval-hours", help="Hours between scheduled videos when several are uploaded"
        ),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Do not authenticate or upload")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Confirm live upload")] = False,
    skip_invalid: Annotated[
        bool,
        typer.Option("--skip-invalid", help="Upload the valid folders and report invalid ones"),
    ] = False,
) -> None:
    """Upload valid folders privately, unless --dry-run is set.

    Folders already uploaded (same folder or identical content in local state) are skipped."""
    app_config = _config_or_exit(config)
    _check_channel_name(app_config, channel)
    try:
        groups, blocking, routing = _prepare(path, category, app_config, skip_invalid, channel)
    except ConfigError as exc:
        typer.echo(f"Configuration error: {exc}", err=True)
        raise typer.Exit(code=3) from exc
    except (ValueError, RuntimeError) as exc:
        typer.echo(f"Upload validation error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    errors = only_errors(blocking)

    if not dry_run and not yes:
        # Checked before planning so that no LLM call happens without confirmation.
        typer.echo("Live upload refused: pass --yes to confirm.", err=True)
        raise typer.Exit(code=2)

    try:
        planned = _build_group_plans(
            groups,
            routing,
            publish_at,
            interval_hours,
            generate_llm=False if dry_run else app_config.llm.enabled,
        )
    except (ValueError, RuntimeError) as exc:
        typer.echo(f"Upload planning error: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    _report_skips(blocking, _all_prior(groups))
    plans = [item for _, group_plans in planned for item in group_plans]
    if dry_run:
        for item in plans:
            when = item.publish_at.isoformat() if item.publish_at else "not scheduled"
            where = f" -> {item.channel}" if item.channel else ""
            typer.echo(f"dry-run: {item.folder}{where}: {item.metadata.title} (publish_at: {when})")
        raise typer.Exit(code=2 if errors else 0)

    if not plans:
        typer.echo("Nothing to upload.")
        raise typer.Exit(code=2 if errors else 0)

    schedule_warning = (
        "with scheduled publication"
        if publish_at or any(plan.publish_at for plan in plans)
        else "without scheduling"
    )
    channels = sorted({plan.channel for plan in plans if plan.channel})
    where = f" to channel(s) {', '.join(channels)}" if channels else ""
    typer.echo(
        f"WARNING: This will privately upload {len(plans)} folder(s){where} {schedule_warning}. "
        "No video will be made public by this tool."
    )

    outcomes: list[ItemOutcome] = []
    for group, group_plans in planned:
        if not group_plans:
            continue
        group_config = group.config
        if group_config.active_channel:
            typer.echo(f"channel: {group_config.active_channel}")
        client = _make_client(group_config, captions=any(plan.captions for plan in group_plans))
        try:
            logged_in = _authenticate_or_exit(client, group_config)
        except typer.Exit:
            _print_outcomes(outcomes)  # what earlier channels already did
            raise
        store = StateStore(group_config.state.database_path)
        run_id = store.create_run(
            "upload",
            dry_run=False,
            channel_name=group_config.active_channel,
            channel_id=logged_in.id,
        )
        typer.echo(f"run: {run_id}")
        try:
            outcomes += execute_uploads(
                group.new_folders,
                group_plans,
                group.fingerprints,
                store,
                client,
                run_id,
                group_config.active_channel,
                records_dir=group_config.state.records_dir,
            )
        except RunInterrupted as exc:
            _print_outcomes(outcomes + exc.outcomes)
            typer.echo(
                f"Interrupted. Progress is saved; inspect with `status --run-id {run_id}` "
                f"and resume with `retry --run-id {run_id}`.",
                err=True,
            )
            raise typer.Exit(code=4) from exc
    _print_outcomes(outcomes)
    typer.echo(f"Upload records: {app_config.state.records_dir}")
    raise typer.Exit(code=_exit_code(outcomes, invalid=bool(errors)))


@app.command("status")
def status(
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    run_id: Annotated[str | None, typer.Option("--run-id", help="Specific run")] = None,
    json_output: Annotated[bool, typer.Option("--json", help="JSON output")] = False,
) -> None:
    """List local SQLite runs and item states. Never creates a database."""
    app_config = _config_or_exit(config)
    store = StateStore.open_existing(app_config.state.database_path)
    status_rows = store.list_status(run_id) if store else []
    if json_output:
        typer.echo(json.dumps(status_rows, indent=2))
    else:
        for row in status_rows:
            run = row["run"]
            typer.echo(
                f"run {run['id']}: {run['status']} ({'dry-run' if run['dry_run'] else 'live'})"
                + (f" channel={run['channel_name']}" if run.get("channel_name") else "")
            )
            for item in row["items"]:
                typer.echo(
                    f"  {item['folder_path']}: {item['status']} "
                    f"video={item['youtube_video_id'] or 'none'} "
                    f"thumbnail={item['thumbnail_state']} playlist={item['playlist_state']}"
                    + _status_captions_text(item)
                )
        if not status_rows:
            typer.echo("No runs found.")


@app.command("retry")
def retry(
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    channel: Annotated[
        str | None,
        typer.Option("--channel", help="Channel profile (defaults to the original run's)"),
    ] = None,
    run_id: Annotated[str | None, typer.Option("--run-id", help="Run to retry")] = None,
    folder: Annotated[str | None, typer.Option("--folder", help="Folder to retry")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Report retry plan only")] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Confirm live retry")] = False,
    allow_uncertain_retry: Annotated[
        bool,
        typer.Option(
            "--allow-uncertain-retry",
            help="Re-upload items whose earlier upload may have succeeded (duplicate risk)",
        ),
    ] = False,
    allow_changed_content: Annotated[
        bool,
        typer.Option(
            "--allow-changed-content",
            help="Retry even though the folder's files changed since the original run",
        ),
    ] = False,
) -> None:
    """Retry unfinished stages without duplicating a known video upload.

    Re-uploads reuse the metadata and publish time stored with the original run."""
    if not run_id and not folder:
        typer.echo("Retry requires --run-id or --folder.", err=True)
        raise typer.Exit(code=2)
    app_config = _config_or_exit(config)
    store = StateStore.open_existing(app_config.state.database_path)
    if store is None:
        typer.echo("No state database found; nothing to retry.", err=True)
        raise typer.Exit(code=2)

    if run_id:
        rows = store.list_status(run_id)
        items = [item for row in rows for item in row["items"]]
        if not rows:
            typer.echo(f"Run not found: {run_id}", err=True)
            raise typer.Exit(code=2)
    else:
        found = store.get_item_by_folder(folder or "")
        if not found:
            typer.echo(f"No recorded upload for folder: {folder}", err=True)
            raise typer.Exit(code=2)
        items = [found]

    pending = [item for item in items if item["status"] not in DONE_STATUSES]
    runs = {item["run_id"]: store.get_run(item["run_id"]) for item in items}
    recorded = {run["channel_name"] for run in runs.values() if run and run["channel_name"]}
    recorded_ids = {run["channel_id"] for run in runs.values() if run and run["channel_id"]}
    if len(recorded) > 1:
        typer.echo("These items belong to different channels; retry them separately.", err=True)
        raise typer.Exit(code=2)
    original = next(iter(recorded), None)
    if channel and original and channel != original:
        typer.echo(
            f"Refusing: these items were uploaded with channel '{original}', not '{channel}'.",
            err=True,
        )
        raise typer.Exit(code=2)
    app_config = _channel_config_or_exit(app_config, channel or original)
    if dry_run:
        for item in items:
            if item["status"] in DONE_STATUSES:
                action = "nothing to do"
            else:
                blocker = retry_blocker(item, allow_uncertain_retry)
                if blocker:
                    action = f"blocked: {blocker}"
                elif not item["youtube_video_id"]:
                    action = "would re-upload video, then thumbnail/captions/playlist"
                else:
                    steps = []
                    if item["thumbnail_state"] != "uploaded":
                        steps.append("thumbnail")
                    left = captions_to_send(load_captions(item), allow_uncertain_retry)
                    if left:
                        steps.append("captions " + ", ".join(left))
                    if item["playlist_id"] and item["playlist_state"] != "inserted":
                        steps.append("playlist")
                    action = "would retry " + (", ".join(steps) or "nothing")
            typer.echo(
                f"{item['folder_path']}: {item['status']} "
                f"video={item['youtube_video_id'] or 'none'} -> {action}"
            )
        return
    if not pending:
        typer.echo("Nothing to retry.")
        return
    if not yes:
        typer.echo("Live retry refused: pass --yes to confirm.", err=True)
        raise typer.Exit(code=2)

    client = _make_client(
        app_config,
        captions=app_config.youtube.upload_captions
        and any(captions_to_send(load_captions(item), True) for item in pending),
    )
    logged_in = _authenticate_or_exit(client, app_config)
    if recorded_ids and logged_in.id not in recorded_ids:
        typer.echo(
            f"Refusing: logged into {logged_in.describe()}, but these items were uploaded to "
            f"channel {', '.join(sorted(recorded_ids))}.",
            err=True,
        )
        raise typer.Exit(code=3)
    try:
        outcomes = execute_retry(
            pending,
            store,
            client,
            app_config,
            allow_uncertain=allow_uncertain_retry,
            allow_changed_content=allow_changed_content,
            records_dir=app_config.state.records_dir,
        )
    except RunInterrupted as exc:
        _print_outcomes(exc.outcomes)
        typer.echo("Interrupted. Progress is saved; run `retry` again to resume.", err=True)
        raise typer.Exit(code=4) from exc
    for touched_run in {item["run_id"] for item in pending}:
        run_items = [item for row in store.list_status(touched_run) for item in row["items"]]
        if all(item["status"] in DONE_STATUSES for item in run_items):
            store.update_run_status(touched_run, "completed")
    _print_outcomes(outcomes)
    typer.echo(f"Upload records: {app_config.state.records_dir}")
    raise typer.Exit(code=_exit_code(outcomes))


@app.command("forget")
def forget(
    folder: Annotated[str, typer.Option("--folder", help="Content folder to forget")],
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    channel: Annotated[
        str | None,
        typer.Option("--channel", help="Only this channel profile's records of the folder"),
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Confirm removal")] = False,
) -> None:
    """Remove a folder's records from the local state database, so it can be uploaded again.

    Local only: never contacts YouTube, and never deletes videos, content files or upload
    records (their Markdown file gets a "forgotten" note). Without --yes, only shows what
    would be removed. Uploading the folder again creates a new, separate YouTube video."""
    app_config = _config_or_exit(config)
    store = StateStore.open_existing(app_config.state.database_path)
    found = store.items_for_folder(folder, channel) if store else []
    if not found:
        typer.echo(f"No records for folder: {folder}")
        return
    on_youtube = [item for item in found if item["youtube_video_id"]]
    uncertain = [item for item in found if item["status"] in {"uploading", "uncertain"}]
    for item in found:
        typer.echo(
            f"{item['created_at'][:19]} run {item['run_id'][:8]} "
            f"channel={item['run_channel_name'] or 'default'} status={item['status']} "
            f"video={item['youtube_video_id'] or 'none'}"
        )
    if on_youtube:
        ids = ", ".join(item["youtube_video_id"] for item in on_youtube)
        typer.echo(
            f"Note: these videos stay on YouTube: {ids}. Delete them in YouTube Studio if you "
            "do not want two copies after uploading again."
        )
    if uncertain:
        typer.echo(
            "Note: an upload with unknown result is among these; check YouTube Studio for a "
            "video that may exist."
        )
    if not yes:
        typer.echo(f"Would remove {len(found)} record(s). Pass --yes to remove them.")
        return
    store.forget_items([item["id"] for item in found])
    for item in found:
        mark_forgotten(app_config.state.records_dir, item)
    typer.echo(f"Removed {len(found)} record(s) for {folder}.")


@app.command("mark-uploaded")
def mark_uploaded(
    folder: Annotated[str, typer.Option("--folder", help="Content folder uploaded by hand")],
    video_id: Annotated[
        str, typer.Option("--video-id", help="Its YouTube video ID, or a link to the video")
    ],
    config: Annotated[str | None, typer.Option("--config", help="Configuration file")] = None,
    channel: Annotated[
        str | None,
        typer.Option(
            "--channel",
            help="Channel profile name, as configured under channels; channel.md files win",
        ),
    ] = None,
) -> None:
    """Record a folder you uploaded by hand, so plan and upload skip it from now on.

    Local only: never contacts YouTube and does not check that the video exists. `forget`
    undoes it."""
    app_config = _config_or_exit(config)
    _check_channel_name(app_config, channel)
    try:
        parsed = parse_video_id(video_id)
        found = discover(folder)
        if len(found) != 1 or found[0].folder != Path(folder).expanduser().resolve():
            raise ValueError(f"{folder}: not a single content folder")
        routed = route_of(found[0].folder, app_config).channel
        if channel and routed and routed != channel:
            raise ValueError(f"{folder}: channel.md sends it to channel {routed}, not {channel}")
        app_config = _channel_config_or_exit(app_config, channel or routed)
        store = StateStore(app_config.state.database_path)
        _, item_id = record_manual_upload(found[0], parsed, store, app_config.active_channel)
    except ValueError as exc:
        typer.echo(f"Not recorded: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    path = write_record(store, app_config.state.records_dir, item_id)
    channel_text = f" on channel {app_config.active_channel}" if app_config.active_channel else ""
    typer.echo(f"Recorded {found[0].folder} as video {parsed}{channel_text}.")
    if path:
        typer.echo(f"Upload record: {path}")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
