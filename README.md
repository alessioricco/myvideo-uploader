# YouTube Uploader

A local, manual command-line tool for discovering content folders, generating YouTube metadata, privately uploading videos, scheduling publication, adding thumbnails, and inserting playlists.

## Safety model

- Discover, validate, and plan operations do not use the network or create SQLite state.
- Live upload requires both the `upload` or `retry` command and `--yes`.
- Every upload begins with `private` privacy. This tool never makes a video public.
- Source media, text, images, and JSON files are only read; they are never renamed, moved, deleted, or modified.

## Install

Python 3.11 or newer is required.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[youtube,llm,dev]"
youtube-uploader --help
```

## Configuration

Copy `youtube-uploader.example.toml` to `youtube-uploader.toml` and review its paths. Relative paths resolve from the configuration file.

Google OAuth credentials must be obtained from Google Cloud's YouTube Data API setup. Download the OAuth client-secrets JSON locally and set `youtube.client_secrets_file`; the first live authorization writes a local token file.

OpenAI and Anthropic keys are read from environment variables configured under `[llm.openai]` and `[llm.anthropic]`.

## Content folders

Each leaf folder must contain exactly:

- one `.mp4`
- one `.txt`
- one `.jpg`, `.jpeg`, or `.png`
- zero or one `.json`

Discovery is recursive and filenames need not match.

Example:

```text
content/
  science/
    black-holes/
      lecture.mp4
      notes.txt
      cover.jpg
      overrides.json
```

The default playlist map belongs in configuration:

```toml
[playlists]
science = "PLxxxxxxxxxxxxxxxx"
history = "PLyyyyyyyyyyyyyyyy"
```

## Commands

```bash
youtube-uploader discover content/
youtube-uploader validate content/science --category science --json
youtube-uploader plan content/science --dry-run --json
youtube-uploader upload content/science --dry-run
youtube-uploader upload content/science --yes
youtube-uploader status --json
youtube-uploader retry --run-id RUN_ID --dry-run
youtube-uploader retry --run-id RUN_ID --yes
```

Scheduling uses timezone-aware ISO 8601 timestamps:

```bash
youtube-uploader plan content/ --publish-at 2026-12-05T17:00:00Z --interval-hours 24
youtube-uploader upload content/ --publish-at 2026-12-05T17:00:00Z --interval-hours 24 --yes
```

## Recovery

SQLite state defaults to `.youtube-uploader/state.sqlite3`. It records runs, fingerprints, metadata, YouTube video IDs, thumbnail and playlist stages, errors, and events. A known video ID prevents a retry from uploading the video again. Content fingerprints detect changed source files.

## Tests and quality

```bash
pytest
ruff format --check src tests
ruff check src tests
```
