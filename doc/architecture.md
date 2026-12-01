# Architecture

- `discovery` and `validation` perform local file and category checks.
- `metadata` and `llm` provide deterministic or provider-generated metadata.
- `workflow` combines validation, scheduling, metadata, and plans.
- `state` owns SQLite runs, items, stages, and events.
- `youtube_client` is the OAuth and YouTube Data API adapter.
- `cli` is the only network-triggering operator interface.

Live calls are possible only through `upload --yes` or `retry --yes`.
