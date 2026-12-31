# MyVideo Uploader

A local, manual command-line tool for discovering content folders, generating YouTube metadata, privately uploading videos, scheduling publication, adding thumbnails, and inserting playlists.

For step-by-step setup, first upload, and recovery instructions, see the
[operator guide](doc/operator-guide.md).

## Privacy, terms and YouTube API Services

MyVideo Uploader uses **YouTube API Services**. By using it you agree to the
[YouTube Terms of Service](https://www.youtube.com/t/terms); Google's handling of data is
described in the [Google Privacy Policy](https://policies.google.com/privacy).

- [Privacy Policy](PRIVACY.md)
- [Terms of Service](TERMS.md)
- Revoke access at any time in your
  [Google account permissions](https://myaccount.google.com/permissions).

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
myvideo-uploader --help
```

## Configuration

Copy `myvideo-uploader.example.toml` to `myvideo-uploader.toml` and review its paths. Relative paths resolve from the configuration file.

Google OAuth credentials must be obtained from Google Cloud's YouTube Data API setup. Download the OAuth client-secrets JSON locally and set `youtube.client_secrets_file`; the first live authorization writes a local token file.

OpenAI and Anthropic keys are read from environment variables configured under `[llm.openai]` and `[llm.anthropic]`.

## Content folders

### serendipity-format v1 (preferred)

Folders written in the [serendipity-format](https://github.com/alessioricco/serendipity-format)
v1 layout are validated with that library:

```text
content/
  ambient/
    rain-01/
      video.mp4
      thumbnail.jpg        (optional for a Short)
      metadata.json        the only metadata source
      youtube.txt          generated copy for people; never read
      captions/            optional <language>.vtt|srt; uploaded as caption tracks
      source/              producer's own files; never read
      ready.json           the seal, written last
```

- A folder without `ready.json` is not finished: it is listed as `skipped (not ready)` and the
  run does not fail. A folder changed after it was sealed is rejected, and the seal is checked
  again right before each upload.
- Title, tags, language, `made_for_kids` and `contains_synthetic_media` come from
  `metadata.json` exactly as written; the description is the format's final description
  (description plus chapter lines). No LLM is called and nothing is shortened: if a value
  breaks this tool's own limits (for example `[metadata] max_tags`), validation reports it.
- The playlist is `playlist_id` from `metadata.json`, else the mapping of its `category`, else
  the mapping of the folder's category from its path.
- Scheduling comes only from `--publish-at`; privacy is always private.

### Legacy layout (deprecated)

Older folders keep working, with a `legacy_layout` warning, until every producer writes v1.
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

Every command lists its options with `-h` (or `--help`), e.g. `myvideo-uploader upload -h`.
The full reference, with every option, is in [`doc/commands.md`](doc/commands.md).

```bash
myvideo-uploader -h
myvideo-uploader discover content/
myvideo-uploader validate content/science --category science --json
myvideo-uploader plan content/science --dry-run --json
myvideo-uploader upload content/science --dry-run
myvideo-uploader upload content/science --yes
myvideo-uploader upload content/ --yes --skip-invalid   # upload valid folders, report invalid ones
myvideo-uploader status --json
myvideo-uploader retry --run-id RUN_ID --dry-run
myvideo-uploader retry --run-id RUN_ID --yes
myvideo-uploader retry --folder content/science/black-holes --yes
myvideo-uploader forget --folder content/science/black-holes          # preview
myvideo-uploader forget --folder content/science/black-holes --yes    # allow re-uploading
myvideo-uploader mark-uploaded --folder content/science/quantum --video-id VIDEO_ID  # uploaded by hand
```

With several channels configured under `[channels.NAME]`, each has its own login, playlists and
duplicate history. Choose the channel per run, or per folder tree with a `channel.md` file
(`channel: @handle` and `playlist: ID or link`, both optional) read from `[content] root` down;
see `doc/operator-guide.md` §1.4 and §1.5:

```bash
myvideo-uploader plan content/alien --channel serendipity
myvideo-uploader upload content --yes        # each folder to the channel its channel.md names
```

Scheduling uses timezone-aware ISO 8601 timestamps:

```bash
myvideo-uploader plan content/ --publish-at 2026-12-05T17:00:00Z --interval-hours 24
myvideo-uploader upload content/ --publish-at 2026-12-05T17:00:00Z --interval-hours 24 --yes
```

## Recovery

SQLite state defaults to `.myvideo-uploader/state.sqlite3`. It records runs, fingerprints, metadata, YouTube video IDs, thumbnail and playlist stages, errors, and events. A known video ID prevents a retry from uploading the video again. Content fingerprints detect changed source files.

- Re-running `upload` on the same root is safe: folders already uploaded (same path, or identical
  content in another folder) are skipped and do not take a schedule slot.
- If an upload is interrupted (Ctrl-C, network drop, server error) the item is marked `uncertain`,
  because YouTube may have created the video. Check YouTube Studio, then run
  `retry --folder PATH --yes --allow-uncertain-retry` only if the video is not there.
- `retry` reuses the title, description, tags and publish time stored with the original run. It
  refuses if the source files changed (override with `--allow-changed-content`) or if the stored
  publish time has passed.
- Hidden files such as macOS `._video.mp4` and `.DS_Store` are ignored during discovery.
- After each live upload or retry, a readable Markdown record of the item (video ID and links,
  times, upload duration, file size, metadata, events) is written to
  `.myvideo-uploader/uploads/`, never into the content folder. See `doc/commands.md`.
- `forget --folder PATH --yes` removes a folder's records from the database so it can be
  uploaded again (handy when testing). It never touches YouTube; the old video stays there.

Exit codes: `0` success, `1` failed or partially failed items, `2` validation/usage error (including
invalid folders skipped with `--skip-invalid`), `3` configuration/authentication error, `4`
interrupted or uncertain items needing operator attention.

## Tests and quality

```bash
pytest
ruff format --check src tests
ruff check src tests
```
