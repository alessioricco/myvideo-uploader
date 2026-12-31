# Implementation checklist

- [x] Project setup and packaging status. Python 3.11 package skeleton and pyproject configured.
- [x] Required CLI commands.
  - [x] `discover`
  - [x] `validate`
  - [x] `plan`
  - [x] `upload`
  - [x] `status`
  - [x] `retry`
- [x] Content discovery and validation.
- [x] Offline and provider-neutral LLM metadata support.
- [x] YouTube integration adapter with private upload, thumbnails, and playlists.
- [x] SQLite state and recovery.
- [x] Test coverage for critical local and safety paths.
- [x] README and configuration documentation.
- [x] Read serendipity-format v1 folders (library pinned at v1.1.0); legacy layout deprecated.
- [x] `mark-uploaded`: record videos uploaded by hand so they are not uploaded again.
- [x] Hash big v1 videos once per upload; plan and discover check seals by size only.
- [x] Renew an expired Google login automatically (browser sign-in instead of exit code 3).
- [x] Readable Markdown upload records, `forget` command, `-h` on every command,
  `doc/commands.md` reference.

## Decisions and risks

- [x] Multiple channels: `--channel NAME` profiles with own token, playlists, category; per-channel
  dedup; retry pinned to the original channel.

- [x] Sectioned TXT (TITLE / DESCRIPTION / TAGS) read as exact operator values; YouTube-style
  tag-length count; `validate` checks offline metadata.
- [ ] Generator folders with two MP4s / TXTs / JSONs and no thumbnail (AIVideoStudio output) are
  still invalid; decide whether the uploader should select `video.mp4` / `youtube.*` itself.
- [ ] Chapters from generator JSON are not written into the description.

- State database and all local state are never created by `discover` or `validate`.
- Live operations require the `upload` or `retry` command plus `--yes`.
- Real YouTube operations are adapter-backed and excluded from the unit test suite.
- YouTube scheduling constraints remain subject to API validation and account capability.
- [x] Duplicate-upload prevention in `upload` (folder path or content fingerprint).
- [x] Interrupted/unconfirmed uploads recorded as `uncertain`; retry requires
  `--allow-uncertain-retry`.
- [x] Retry reuses stored metadata and schedule; checks fingerprints.
- [x] Discovery ignores hidden files; stray files in root/category folders no longer hide content.
- [x] `--skip-invalid` for `upload`/`plan`.
- [x] `--yes` checked before any LLM call.
- [x] Retry transport errors inside the adapter: chunked resumable upload resumes the same
  session after drops/429/5xx; thumbnails retry drops; playlist inserts don't (not idempotent).
- [x] LLM output robustness: code-fenced JSON tolerated, both providers retry malformed output
  (3 attempts), limits stated in the prompt, overflow shortened instead of aborting, provenance
  stored in SQLite (schema v2 migration). Overrides now apply before the final validation.
- [x] Configurable YouTube category ID: `[youtube] category_id` plus per-category
  `[youtube.category_ids]`; stored per item and reused by retry.
- [x] Reject `<`/`>` in titles and descriptions (stripped from generated text, rejected in JSON).
- [x] JSON `publish_at` in the past: warning in `validate`, error in `plan`/`upload`.

## Improvements backlog

Not started; order is not a priority ranking.

- [ ] Accept AIVideoStudio generator folders as they are (pick `video.mp4` / `youtube.*` among
  two MP4s, TXTs and JSONs; handle the missing thumbnail).
- [x] Turn generator-JSON chapters into description timestamps (v1 `chapters`, via
  `final_description`).
- [x] Upload subtitle files as YouTube captions (v1 `captions/`, on by default,
  `[youtube] upload_captions = false` turns it off; asks for the `youtube.force-ssl` scope only in
  a run that has captions). Tried live 2026-12-31: a video and a Short, English tracks.
- [x] Choose channel and playlist per folder tree from `channel.md` files (`channel: @handle`,
  `playlist: ID or link`, nearest file wins), read from `[content] root`; library v1.1.0.
  Tried live 2026-12-31: a top-level `channel.md` chose the channel without `--channel`.
- [x] Discard a sign-in made with the wrong channel, and name the channel to pick.
- [x] Upload the vertical video as a Short (v1 `kind: "short"`, thumbnail optional).
- [x] Try one real private upload with a serendipity-format v1 folder: a 26 GB, 2-hour ambient
  video uploaded privately with its thumbnail and upload record (2026-12-31). `forget` and the
  progress line are still tested only with a fake YouTube connection.
- [ ] Remove the legacy folder layout once every producer writes serendipity-format v1.
- [x] Show upload progress for large files (sent, total, speed, time left).
- [ ] Quota-aware batches: estimate API units per run and stop before the daily quota.
  Less urgent after the audit: an upload costs 1 unit, up to 100 a day.
- [ ] Resolve `uncertain` uploads automatically by looking the video up on the channel.
- [ ] Check processing status after upload and report failed or rejected processing.
- [ ] Create playlists by name when no playlist ID is configured.
- [x] YouTube API Services audit passed: uploads are no longer locked private, so scheduled
  publication takes effect. Uploads now cost 1 quota unit, up to 100 a day.
