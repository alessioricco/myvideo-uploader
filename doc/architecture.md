# Architecture

- `discovery` and `validation` perform local file and category checks. A folder whose
  `metadata.json` declares a `format_version` is a serendipity-format v1 folder: the
  `serendipity_format` library validates it (including the `ready.json` seal), and discovery
  never descends into it. Other folders follow the legacy loose layout.
- `metadata` and `llm` provide deterministic or provider-generated metadata for legacy
  folders. v1 folders take metadata from `metadata.json` only (`metadata.v1_metadata`), with
  provenance `serendipity-format` and the producer's name and version.
- `workflow` combines validation, scheduling, metadata, and plans. A v1 folder's fingerprint is
  the SHA-256 of its `ready.json`; its seal is verified again just before the upload stage.
- `state` owns SQLite runs, items, stages, and events.
- `records` writes a readable Markdown copy of each live item outside the content folders.
- `youtube_client` is the OAuth and YouTube Data API adapter.
- `cli` is the only network-triggering operator interface.

Live calls are possible only through `upload --yes` or `retry --yes`.
