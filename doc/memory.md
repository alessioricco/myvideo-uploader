# Project memory

## Product contract

This is a local operator tool. It discovers content, validates it, plans metadata, and performs explicit live YouTube operations. It never modifies discovered source media or text.

## Discovery and category rules

- serendipity-format v1 is the preferred layout (`metadata.json` with `format_version`, sealed by
  `ready.json`), validated by the pinned `serendipity_format` library. A folder whose
  `metadata.json` is broken or has a `ready.json` is still v1 (an invalid one), never legacy.
  Discovery never descends into a v1 folder (`source/`, `captions/`).
- v1 rules to preserve: never upload an unsealed folder; re-verify the seal (full SHA-256)
  right before upload, including a retry that re-uploads; elsewhere check seals by size only,
  because hashing a 30 GB video takes minutes; never read `youtube.txt` or `source/`; send `final_description` as the description;
  never rewrite producer text or override `made_for_kids` / `contains_synthetic_media` with
  configuration; v1 has no `publish_at` (use `--publish-at`). Unsealed folders are reported as
  skipped and do not fail the run. Playlist: `playlist_id`, then `category` mapping, then the
  path category. v1 fingerprint = SHA-256 of `ready.json`.
- Legacy layout (below) is deprecated and warned about; remove it in its own change after every
  producer writes v1.
- A legacy content folder has exactly one MP4, one TXT, one supported thumbnail, and optionally one JSON.
- Discovery is recursive from a root and does not use filename matching.
- Category resolution uses the first component below a discovery root, the basename of a selected category directory, or a valid explicitly supplied category.
- Ambiguous category context must not be guessed.
- Hidden files and directories (dotfiles, including macOS `._*` AppleDouble files) are ignored.
- A folder containing an MP4 is always a candidate. A folder with only TXT/JSON/image files is a
  candidate only if it has no subfolders, so stray files in root or category folders do not hide
  the content beneath them.

## Safety

- Discovery, validation, and planning are local by default.
- Live upload requires an explicit live command and `--yes`.
- Uploads always use `private` privacy.
- Scheduling never changes a private video to public locally.
- Source files are never renamed, moved, deleted, overwritten, or transcoded.

## State

- Upload records (`records.py`): one Markdown file per live item in `[state] uploads_dir`
  (default `.myvideo-uploader/uploads/`), rewritten after each upload or retry. Never written
  inside content folders (that would break the rule above and a v1 folder's seal), never read
  back, and a failure to write one never fails an upload.
- `mark-uploaded` records a hand-made upload as a run of kind `manual` with one completed
  item (thumbnail and playlist state `manual`), so duplicate detection skips the folder.
- `forget --folder` deletes a folder's items, their events and emptied runs from the database
  (preview without `--yes`). It never contacts YouTube or deletes files; it appends a
  "Forgotten" note to the records, which keep the old video ID.

- SQLite is authoritative for upload and recovery state.
- Schema changes go in `state.MIGRATIONS` (version → statements), applied in order on open.
  Current version: 2.
- A JSON `publish_at` in the past is a validation warning (already-uploaded folders keep their old
  date) but a planning error for folders about to be uploaded.
- `upload` skips any folder whose path or content fingerprint matches a prior live item that has a
  video ID or is `uploading`/`uncertain`. Skipped folders do not consume schedule slots.
- Video upload outcomes: success (ID stored), `failed` (YouTube 4xx rejection, safe to retry), or
  `uncertain` (network error, 5xx, missing ID, Ctrl-C: the video may exist). Uncertain items need
  `retry --allow-uncertain-retry` after the operator checks YouTube Studio.
- Thumbnail and playlist stages run independently after upload; a thumbnail failure does not skip
  the playlist. `retry` runs only stages not recorded as done.
- `retry` re-uploads with the metadata and `publish_at` stored at the original run, and refuses
  when the stored schedule has passed or the fingerprint changed (`--allow-changed-content`).
- The MP4 upload is sent with `next_chunk()` in 16 MB chunks. After a dropped connection or
  429/5xx, calling it again resumes the same session (the library first asks YouTube what it
  holds), so these retries cannot duplicate the video. Budget: 6 consecutive failures, reset by
  any successful chunk. 4xx errors are never retried. Exhaustion → `uncertain`.
- The YouTube category ID comes from config (`category_id`, `category_ids`), is stored in the
  item's metadata as `youtube_category_id`, and is reused by `retry`. Never set by a model.
- After login, live runs call `channels.list(mine=True)`, print the channel, and exit 3 if it
  does not match `[youtube] expected_channel` (handle case-insensitive, or exact channel ID),
  before any state is written or file uploaded.
- Channel profiles (`[channels.NAME]`): `AppConfig.for_channel(name)` returns the effective
  config (token file, expected handle, the profile's own playlists only, category). With any
  profile configured, each folder needs a channel from `channel.md` or `--channel`. Runs store `channel_name` and `channel_id`
  (schema v3); dedup is per channel (runs without a channel match every channel); `retry` uses
  the original run's channel and refuses a login whose channel ID differs.
- A live run whose sign-in is for another channel than the profile's handle exits 3 and deletes
  that profile's token file, so the next run opens the browser again (the message names the
  handle to pick). Nothing is uploaded first.
- `channel.md` (serendipity-format SPEC 7, library >= 1.1.0) is resolved by `routing.py` from the
  fixed `[content] root` down (never the run's path, so one folder still sees the files above
  it). Handle -> profile by `AppConfig.channel_for_handle`; unknown handle or a bad file =
  `invalid_channel_file` error. Precedence for the playlist: folder's own `playlist_id`, then
  `channel.md`, then the profile's category mapping. A run groups folders by channel and makes
  one run record and login check per channel; `--publish-at` is refused across channels.
- Tests run from an empty working directory (autouse fixture), so a developer's local config or
  state is never read.
- Live runs and the adapter are in `workflow.execute_uploads` / `execute_retry`; the CLI injects
  the client via `cli._make_client`, which tests replace with a fake.

## Metadata

- Order: provider output (LLM or offline) → fitted to limits → JSON overrides applied field by
  field → validated. Only generated text is shortened or stripped of `<`/`>`; operator-supplied
  JSON values are never altered, and invalid ones fail validation.
- Prompt rules live in the system/instructions channel; TXT and folder data go in the user turn
  inside `<source>` as JSON, treated as data. Bump `llm.PROMPT_VERSION` when the prompt changes.
- Malformed model output is retried up to `llm.MAX_ATTEMPTS` times, then the plan fails.
- Each live item stores `provenance_json` (provider, model, prompt version, time, attempts).
  Raw prompts and responses are never stored.
- Providers take an injectable `complete(system, user) -> str`; tests use scripted fakes.

- A TXT starting with a `TITLE` line is parsed into TITLE / DESCRIPTION / TAGS sections
  (`metadata.parse_sectioned_text`). Those values are operator-written: used exactly, never
  fitted; JSON still overrides them. Plain TXT keeps the old behaviour.
- Tag total is counted as YouTube does (`metadata.tags_length`: quotes around multi-word tags,
  commas between), limit 500.
- `validate` builds offline metadata when the LLM is disabled, so metadata errors surface there
  rather than at `plan`.

## Configuration

- Configuration is named `myvideo-uploader.toml` by default.
- Relative paths resolve from the configuration file.
- Credentials come from environment variables or OAuth files, never content JSON.

## Known limitations

- YouTube publication requires a sufficiently future timestamp and account-specific eligibility.
- Offline metadata is deterministic; provider metadata is optional.
- Videos uploaded through a Google API project that has not passed the YouTube API Services audit
  stay private regardless of `publishAt`. This project's API client has passed it; videos
  uploaded before that may remain locked.
- Upload quota: 1 unit per upload, up to 100 upload requests a day; thumbnails and playlist
  inserts still use the general daily quota.
- Transport errors (connection drops) are not retried inside the adapter; they mark the item
  `uncertain`.
- An `uncertain` item whose stored schedule has passed cannot be retried or re-uploaded without
  manual database intervention.
- Captions in v1 folders upload by default (`[youtube] upload_captions`, default true). The
  `youtube.force-ssl` scope is requested only by a run with caption tracks to send; a stored
  token without it then triggers one new browser sign-in. Tracks are stored per language in `captions_json` (schema 4). A caption
  insert is not idempotent: only 429/5xx are retried, and a dropped connection marks the track
  `uncertain`, retried only with `--allow-uncertain-retry`. Track name is empty, so the player
  shows the language alone.
- Thumbnail uploads retry dropped connections; playlist inserts retry only 429/5xx, because
  re-sending an insert after a lost reply could add the video twice.

## Login

- The OAuth app stays in Testing (the owner's choice: a personal tool), so Google ends the
  login every 7 days. When refreshing fails with `RefreshError`, the adapter says so and opens
  the browser sign-in; the old token file is replaced only after a successful sign-in, and the
  expected-channel check still runs afterwards.

## Naming

- The app is named MyVideo Uploader (`myvideo-uploader`, package `myvideo_uploader`). YouTube's
  API terms forbid "YouTube" in an API client's name, and the YouTube API Services audit
  checks it, so do not reintroduce it in the app name, command, package or OAuth app name.
