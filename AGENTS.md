Save this as `AGENTS.md` in the project root.

# MyVideo Uploader — Project Instructions

## Mission

Build a production-quality, local, manual command-line application that discovers video content from folders, validates it, generates structured YouTube metadata with an optionally configured LLM provider, uploads videos privately to YouTube, schedules publication, assigns playlists, uploads thumbnails, and reliably recovers from interrupted runs.

The application is strictly a local operator tool. It must never upload, publish, schedule, delete, or modify YouTube content unless the user explicitly invokes a non-dry-run upload command with valid credentials.

Do not modify any user video-generation source content. The tool may read content folders and create its own SQLite state database, configuration files, logs, and test fixtures only. It must never rename, move, delete, overwrite, transcode, or otherwise alter discovered media, text, image, or JSON files.

## Required Project Structure

Use a clean Python package layout:

```text
myvideo-uploader/
├── AGENTS.md
├── README.md
├── pyproject.toml
├── .gitignore
├── doc/
│   ├── TODO.md
│   ├── memory.md
│   ├── architecture.md
│   └── configuration.md
├── src/
│   └── myvideo_uploader/
│       ├── __init__.py
│       ├── cli.py
│       ├── config.py
│       ├── discovery.py
│       ├── validation.py
│       ├── metadata.py
│       ├── llm.py
│       ├── playlists.py
│       ├── youtube_client.py
│       ├── state.py
│       ├── scheduling.py
│       ├── workflow.py
│       └── models.py
└── tests/
    ├── conftest.py
    ├── test_discovery.py
    ├── test_validation.py
    ├── test_metadata.py
    ├── test_playlists.py
    ├── test_scheduling.py
    ├── test_state.py
    └── test_workflow.py
```

Use standard-library modules wherever practical. Keep external dependencies focused and documented. Prefer:

- `typer` for the command-line interface.
- `pydantic` for typed configuration and validated structured data.
- `google-api-python-client`, `google-auth-oauthlib`, and `google-auth-httplib2` for YouTube OAuth and API access.
- `openai` for OpenAI metadata generation.
- `anthropic` for Anthropic metadata generation.
- `pytest` for tests.
- `ruff` for formatting and linting if configured.

Use Python 3.11 or newer.

## Documentation Files

Create these files first:

### `doc/TODO.md`

Maintain this as the active implementation checklist. It must include:

- Project setup and packaging status.
- Each required command and its completion state.
- Content discovery and validation status.
- LLM metadata support status.
- YouTube integration status.
- State and recovery status.
- Test coverage status.
- Remaining decisions, risks, and follow-up work.

Keep completed work checked off and add concise notes for material implementation decisions.

### `doc/memory.md`

Maintain this as durable project memory. Record:

- The product contract.
- Important folder-discovery rules.
- Upload safety requirements.
- State-machine behavior.
- Configuration conventions.
- Decisions that future contributors must preserve.
- Known limitations and intentionally deferred work.

Do not store credentials, OAuth tokens, personal video content, channel IDs, API keys, or sensitive user data in this file.

## Core Product Contract

The tool operates on a content root or one content folder.

### serendipity-format v1 folders (preferred)

A folder whose `metadata.json` declares a `format_version` is a serendipity-format v1 folder (https://github.com/alessioricco/serendipity-format, library pinned in `pyproject.toml`). For these folders the rules below about loose files, TXT descriptions and JSON overrides do not apply; instead:

- Validate with the `serendipity_format` library. Never upload a folder without a valid `ready.json` seal; report it as skipped (not ready) without failing the run. Verify the seal again right before upload.
- Take all metadata from `metadata.json`; send `final_description` as the description. Do not call an LLM, shorten, or rewrite producer text, and never override `made_for_kids` or `contains_synthetic_media` with configuration. Report values that break this tool's limits as errors.
- Never read `youtube.txt` or anything under `source/`, and never discover subfolders of a v1 folder as content.
- v1 has no `publish_at` or privacy field: scheduling comes from `--publish-at`, and uploads stay private.
- Playlist: `playlist_id`, then the nearest `channel.md` playlist, then the channel's mapping of `category`, then the path-based category.
- `channel.md` (serendipity-format SPEC 7) is read through the library from the fixed `[content] root` down, never from the path given for one run. Its channel (a handle) must match a configured profile, else the folder is an error; a bad file blocks every folder below it. `--channel` fills in where no file names a channel; folders that a file sends to another channel are skipped, never uploaded there. One run may serve several channels, one run record and login check per channel.
- Captions in `captions/` are uploaded (unless `[youtube] upload_captions = false`) as normal (not draft) tracks named after the file's language tag, after the thumbnail. The tool asks for the extra `youtube.force-ssl` OAuth scope only in a run that has captions to send. Each track's state is stored; `retry` sends only the missing ones, and a track whose upload did not confirm needs `--allow-uncertain-retry`, since re-sending could add it twice.

### Legacy folders (deprecated)

Folders in the loose layout below keep working, with a deprecation warning, until every producer writes v1. Remove legacy support only in its own change, when the owner asks.

A valid legacy content folder contains exactly:

- One video file with extension `.mp4`.
- One plain-text description file with extension `.txt`.
- One thumbnail image with extension `.jpg`, `.jpeg`, or `.png`.
- Zero or one `.json` file containing optional structured overrides.

Filenames do not need to match. The association is based solely on files within the same folder.

The discovery process must be recursive when given a root directory. It must detect every valid content folder at any depth.

A content folder is invalid if it has:

- No MP4 file.
- More than one MP4 file.
- No TXT file.
- More than one TXT file.
- No supported thumbnail file.
- More than one supported thumbnail file.
- More than one JSON file.
- Unsupported required-file ambiguity.
- Invalid JSON when a JSON file exists.

Invalid folders must never upload. Validation errors must identify the precise folder and issue.

A user may target:

- A root directory containing categories and nested content folders.
- A single valid content folder.
- A single category folder containing multiple content folders.

## Category and Playlist Resolution

Playlist selection is based on the first-level category beneath the selected discovery root.

Example:

```text
/content-root/
├── science/
│   ├── black-holes/
│   │   ├── video.mp4
│   │   ├── description.txt
│   │   └── thumbnail.jpg
│   └── quantum/
│       └── ...
└── history/
    └── roman-empire/
        └── ...
```

For `/content-root/science/black-holes`, the category is `science`.

Rules:

1. When a root directory is selected, resolve the category as the first path component below that root.
2. When a category directory is selected, use that selected category directory’s basename.
3. When a leaf content folder is selected directly, walk upward until locating a configured discovery root or a parent that can establish category context.
4. If category resolution is ambiguous, do not guess. Require `--category` explicitly or fail validation with a clear message.
5. Playlist mappings are configuration-driven, mapping category names to YouTube playlist IDs.
6. A missing playlist mapping is not a reason to prevent uploading unless the configuration explicitly requires one.
7. If a playlist ID is resolved, insert the uploaded video into that playlist immediately after the YouTube upload succeeds and before marking the upload fully complete.
8. Playlist insertion must be independently retryable from the video upload.

## Optional JSON Overrides

If present, the single JSON file may override or supplement generated metadata.

Support these optional fields:

```json
{
  "title": "Optional explicit title",
  "description": "Optional explicit description",
  "tags": ["tag one", "tag two"],
  "category": "science",
  "playlist_id": "PL...",
  "playlist_name": "Science",
  "language": "en",
  "made_for_kids": false,
  "contains_synthetic_media": false,
  "publish_at": "2026-12-01T18:00:00Z"
}
```

Rules:

- Explicit JSON values take precedence over generated metadata.
- JSON may not override the source MP4, TXT, or thumbnail selection.
- Validate field types and values strictly.
- Preserve unknown JSON keys in a metadata audit field or report them as warnings; do not silently invent behavior.
- Never put API credentials or OAuth data in content JSON files.

## Configuration

Use one documented configuration file, preferably `myvideo-uploader.toml`, with an optional explicit `--config PATH` override.

Support environment variables for secrets and provider keys. Never require secrets to be stored in the project repository.

Example configuration shape:

```toml
[state]
database_path = ".myvideo-uploader/state.sqlite3"

[youtube]
client_secrets_file = "client_secret.json"
token_file = ".myvideo-uploader/token.json"
privacy_status = "private"
default_language = "en"
default_made_for_kids = false
contains_synthetic_media = false

[playlists]
science = "PLxxxxxxxxxxxxxxxx"
history = "PLyyyyyyyyyyyyyyyy"

[llm]
provider = "openai"
model = "gpt-5"
enabled = true

[llm.openai]
api_key_env = "OPENAI_API_KEY"

[llm.anthropic]
api_key_env = "ANTHROPIC_API_KEY"

[metadata]
title_max_length = 100
description_max_length = 5000
max_tags = 20
```

Configuration requirements:

- Validate configuration before any network operation.
- Default to safe values.
- Resolve relative paths relative to the configuration file location.
- Print actionable errors for missing configuration.
- Ensure token and state directories are created with restrictive local permissions where the operating system permits.
- Add secret paths, OAuth token files, SQLite state directories, and local configuration files to `.gitignore`.
- Provide a checked-in example configuration file containing no secrets.

## CLI Requirements

Expose a manual CLI entry point such as:

```bash
myvideo-uploader --help
```

Implement these commands:

```bash
myvideo-uploader validate PATH [--config PATH] [--category NAME] [--json]
myvideo-uploader discover PATH [--config PATH] [--json]
myvideo-uploader plan PATH [--config PATH] [--category NAME] [--publish-at DATETIME] [--interval-hours HOURS] [--dry-run] [--json]
myvideo-uploader upload PATH [--config PATH] [--category NAME] [--publish-at DATETIME] [--interval-hours HOURS] [--dry-run] [--yes]
myvideo-uploader status [--config PATH] [--run-id ID] [--json]
myvideo-uploader retry [--config PATH] (--run-id ID | --folder PATH) [--dry-run] [--yes]
myvideo-uploader forget --folder PATH [--config PATH] [--channel NAME] [--yes]
myvideo-uploader mark-uploaded --folder PATH --video-id ID [--config PATH] [--channel NAME]
```

Every command accepts `-h` / `--help`. Keep `doc/commands.md` (the full option reference) in step with the CLI.

Command behavior:

### `discover`

- Recursively list detected candidate content folders.
- Report file associations, category resolution, optional JSON detection, and validation state.
- Never access the network.
- Exit nonzero if invalid candidate folders are found unless an explicit future option changes this behavior.

### `validate`

- Run all local checks without accessing an LLM or YouTube.
- Report each folder as valid, invalid, or warning.
- Validate file counts, file extensions, JSON shape, config availability, category resolution, and scheduling input.
- Support machine-readable JSON output.

### `plan`

- Validate and prepare the complete intended operation without uploading.
- Generate metadata only if the user explicitly enables LLM generation for planning, or use deterministic fallback metadata otherwise.
- Show the calculated publication timestamps, resolved playlist, proposed title, tags, privacy state, and all source file paths.
- Default to dry-run behavior.
- Never authenticate with YouTube or mutate SQLite state unless a deliberate planning-run record is part of the documented design.

### `upload`

- Require explicit confirmation via `--yes` for any non-dry-run upload.
- Default to dry-run if `--dry-run` is provided.
- Refuse to execute if validation fails.
- Upload each video with privacy status `private`.
- If a schedule is requested, set the YouTube publication timestamp correctly while preserving private-upload safety.
- Upload the thumbnail after a successful video upload.
- Insert into a playlist immediately after successful video upload when a playlist mapping exists.
- Persist progress after every externally visible step.
- Continue processing independent folders after an individual failure, then return a nonzero summary result when failures occurred.
- Print a concise per-folder outcome summary and final run summary.
- Do not delete remote uploads automatically after a later step fails.

### `status`

- Read local SQLite state only.
- List runs and content-folder states, including YouTube video IDs when available.
- Clearly distinguish success, partial success, failure, skipped, pending retry, dry-run, and unknown state.
- Never call YouTube.

### `retry`

- Retry only unfinished or failed stages.
- Never create a duplicate YouTube upload if the database already records a successfully uploaded YouTube video ID.
- If upload succeeded but thumbnail failed, retry thumbnail only.
- If upload and thumbnail succeeded but playlist insertion failed, retry playlist insertion only.
- If the remote state is uncertain, require an explicit override such as `--allow-uncertain-retry` and explain the duplication risk.
- Require `--yes` for live retries.

### `forget`

- Remove a folder's items, their events, and runs left empty from the local database, so the folder can be uploaded again.
- Without `--yes`, only list what would be removed, including video IDs that remain on YouTube.
- Never call YouTube, delete remote videos, or delete content files or upload records.

### `mark-uploaded`

- Record a folder uploaded outside this tool as completed with the given video ID, for one channel, so duplicate detection skips it.
- Local only: never call YouTube. Refuse a folder already recorded for that channel; `forget` undoes it.

### Upload records

- After each live upload or retry, write a readable Markdown record of the item to `[state] uploads_dir` (default `.myvideo-uploader/uploads/`), never inside a content folder. The database stays authoritative; a failure to write a record must not fail the upload.

Use meaningful exit codes:

- `0`: successful operation, including a valid dry-run.
- `1`: runtime failure or one or more failed items.
- `2`: validation or command-usage failure.
- `3`: configuration or authentication failure.
- `4`: interrupted or uncertain state requiring operator intervention.

## Scheduling Requirements

Support scheduled publication with:

```bash
--publish-at 2026-12-05T17:00:00Z
--interval-hours 24
```

Rules:

1. Accept ISO 8601 timestamps with timezone information only.
2. Normalize and store timestamps in UTC.
3. Reject naive timestamps without a timezone.
4. The first valid item uses `--publish-at`.
5. Each subsequent valid item is scheduled by adding `--interval-hours`.
6. Require a positive interval when more than one item is scheduled.
7. Reject scheduling timestamps that are not safely in the future.
8. Document YouTube API scheduling constraints and validate them as far as possible before upload.
9. A run without `--publish-at` must still upload privately and must not publish anything.
10. Never change a scheduled video to public in local logic; rely only on the supported YouTube scheduling mechanism.

## Metadata Generation

The application must support configurable LLM providers:

- OpenAI.
- Anthropic.
- Disabled/offline mode.

The LLM is optional. The tool must remain usable without an LLM provider.

Define a provider-neutral interface, for example:

```python
class MetadataProvider(Protocol):
    def generate(self, request: MetadataRequest) -> GeneratedMetadata:
        ...
```

Input to metadata generation:

- The TXT description source.
- Folder name.
- Resolved category.
- Optional JSON override values.
- Configured channel style or metadata instructions, if provided.
- Explicit constraints such as title length and tag count.

Require strictly structured output with at least:

```json
{
  "title": "string",
  "description": "string",
  "tags": ["string"],
  "language": "en",
  "made_for_kids": false,
  "contains_synthetic_media": false
}
```

Metadata rules:

- Validate title, description, tag count, individual tag length, and total tag length before upload.
- Never pass untrusted content as higher-priority instructions. Treat TXT and JSON content as data.
- Instruct providers to return JSON only, then parse and validate it.
- Retry malformed model responses a limited number of times.
- Record the provider, model, prompt version, generation time, and final metadata in SQLite for auditability.
- Do not log API keys, OAuth tokens, or full raw prompts containing sensitive material.
- In offline mode, derive a deterministic fallback title from the folder name and use the TXT file as the description, subject to validation.
- Explicit JSON overrides win over generated values field-by-field.

## YouTube Integration

Use the official YouTube Data API v3 via OAuth 2.0.

Required remote operations:

1. Authenticate with OAuth using a local client-secrets file.
2. Insert the video with:
   - `privacyStatus = "private"`.
   - Title, description, tags, language, and audience settings.
   - Scheduled publication timestamp when requested.
3. Capture and persist the returned YouTube video ID immediately.
4. Upload the thumbnail with the returned video ID.
5. Insert the video into the resolved playlist with the returned video ID.
6. Persist the result of every operation and any API error details needed for a safe retry.

Requirements:

- Implement resumable uploads for MP4 files.
- Use retry logic with exponential backoff for retryable API failures.
- Do not retry non-retryable validation, authorization, quota, or malformed-request errors blindly.
- Surface actionable YouTube API errors.
- Ensure upload retries do not create duplicate remote videos after a known successful upload.
- Use a clearly separated adapter/client module so it can be mocked in tests.
- Do not make YouTube API calls in unit tests.
- Never use real OAuth credentials, API keys, channel identifiers, playlist IDs, or uploads during development or test execution.

## SQLite State and Recovery

Use SQLite as the authoritative local state store.

Default database path:

```text
.myvideo-uploader/state.sqlite3
```

Model state around immutable content fingerprints, not mutable filenames alone.

For each discovered content folder, persist at minimum:

- Canonical folder path.
- Stable content fingerprint.
- MP4 path, size, modification time, and digest or strong file identity.
- TXT path and digest.
- Thumbnail path and digest.
- JSON path and digest, if present.
- Resolved category.
- Resolved playlist ID.
- Generated/final metadata.
- Planned publication timestamp.
- Run ID.
- YouTube video ID after upload.
- Thumbnail state.
- Playlist insertion state.
- Overall status.
- Error class, safe error message, and failure timestamp.
- Created and updated timestamps.

Suggested states:

```text
discovered
validated
planned
uploading
uploaded
thumbnail_pending
thumbnail_uploaded
playlist_pending
playlist_inserted
completed
failed
uncertain
skipped
dry_run
```

State requirements:

- Use transactions.
- Write state before and after every remote operation.
- Treat interruptions between remote success and local persistence as potentially uncertain.
- Detect changed input content using fingerprints before retrying.
- Refuse automatic retry when content has changed since the original run unless an explicit documented override is supplied.
- Preserve event history rather than overwriting all previous error context.
- Provide a migration mechanism, even if initially only schema version 1.
- Keep database access isolated behind a repository/store interface.

## Safety Rules

These rules are non-negotiable:

- Default behavior must not make network calls.
- Default behavior must not upload or publish.
- Dry-run must not authenticate, call an LLM provider, call YouTube, upload files, modify playlists, set thumbnails, or create durable remote state.
- Live upload must require both:
  - A direct `upload` or `retry` command.
  - The `--yes` confirmation flag.
- Every live upload must begin as private.
- Never make a video public as a fallback.
- Never delete local media or remote YouTube resources automatically.
- Never place credentials, OAuth tokens, secrets, private descriptions, or local absolute paths in committed files, normal logs, or test fixtures.
- Do not modify discovered content folders.
- Do not run tests against real network services.
- Do not use production credentials in development.
- Print a final warning before a non-dry-run operation stating the number of folders and whether any scheduling action will occur.

## Validation Rules

Validation must happen before LLM generation and again before any upload.

Validate:

- Required file-count contract.
- Extensions and readable files.
- JSON syntax and schema.
- Config structure.
- Playlist mapping format.
- Schedule timestamp format and future time.
- Metadata length and shape.
- Existence of client-secrets path for live upload.
- LLM provider prerequisites only when LLM generation is actually enabled.
- Existing state to prevent duplicate uploads.
- Potential content mutations since a prior run.

Warnings should not block execution unless they indicate an unsafe or ambiguous condition.

## Testing Requirements

Write tests as implementation is added.

At minimum, test:

- Discovery of valid nested content folders.
- Discovery with arbitrary/non-matching filenames.
- Rejection of zero or multiple MP4 files.
- Rejection of zero or multiple TXT files.
- Rejection of zero or multiple thumbnail files.
- Acceptance and validation of optional JSON.
- Category resolution from a root.
- Category resolution from a selected category directory.
- Parent-category resolution from a selected leaf content folder.
- Ambiguous category resolution.
- Playlist mapping behavior.
- Metadata override precedence.
- Deterministic offline metadata fallback.
- Malformed LLM structured output handling.
- Scheduling arithmetic and UTC normalization.
- Rejection of timezone-naive dates.
- SQLite state transitions.
- Retry behavior after a thumbnail failure.
- Retry behavior after playlist failure.
- Duplicate-upload prevention.
- Dry-run behavior with zero mocked network calls.
- CLI exit codes and JSON output shape.

Use temporary directories and generated placeholder files in tests. Do not add actual video assets, API credentials, OAuth secrets, or real user content to the repository.

Mock the YouTube adapter and LLM providers in all tests.

Run the full test suite, formatter, and linter before considering implementation complete.

## README Requirements

The README must provide:

- Purpose and safety model.
- Python version and installation instructions.
- Configuration setup.
- How to create Google OAuth credentials at a high level, without embedding secrets.
- OpenAI and Anthropic provider setup.
- Folder-content contract.
- Category and playlist mapping examples.
- Commands for discovery, validation, planning, dry-run upload, live upload, status, and retry.
- Scheduling examples.
- Explanation of SQLite state and recovery.
- Test and lint commands.
- Explicit warning that real uploads require OAuth, `upload`, and `--yes`.
- Explicit statement that this project does not alter source content files.

## Implementation Style

- Use type hints throughout.
- Prefer dataclasses or Pydantic models for domain data.
- Keep side effects behind narrow interfaces.
- Separate domain logic from CLI rendering and external API calls.
- Use clear error types.
- Keep functions focused and testable.
- Avoid global mutable state.
- Avoid hidden network behavior.
- Add concise docstrings where behavior is non-obvious.
- Do not over-engineer abstractions that are used only once.
- Use structured logs where useful, but keep normal CLI output readable.
- Never log secrets.

## Completion Criteria

The project is complete only when:

1. `AGENTS.md`, `doc/TODO.md`, and `doc/memory.md` exist and reflect the project.
2. The application installs locally.
3. All required CLI commands exist and provide help text.
4. Discovery and validation work without network access.
5. Dry-run produces an accurate plan with no network calls.
6. SQLite state records runs and supports status/retry workflows.
7. The YouTube API adapter supports private upload, scheduled publishing, thumbnail upload, and playlist insertion.
8. OpenAI, Anthropic, and offline metadata modes are implemented behind a common interface.
9. Unit tests cover the critical safety and recovery paths.
10. Tests, linting, and formatting pass locally.
11. The README explains safe operation clearly.
12. No real videos are uploaded, no videos are published, and no real credentials are used during implementation.