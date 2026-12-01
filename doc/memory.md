# Project memory

## Product contract

This is a local operator tool. It discovers content, validates it, plans metadata, and performs explicit live YouTube operations. It never modifies discovered source media or text.

## Discovery and category rules

- A content folder has exactly one MP4, one TXT, one supported thumbnail, and optionally one JSON.
- Discovery is recursive from a root and does not use filename matching.
- Category resolution uses the first component below a discovery root, the basename of a selected category directory, or a valid explicitly supplied category.
- Ambiguous category context must not be guessed.

## Safety

- Discovery, validation, and planning are local by default.
- Live upload requires an explicit live command and `--yes`.
- Uploads always use `private` privacy.
- Scheduling never changes a private video to public locally.
- Source files are never renamed, moved, deleted, overwritten, or transcoded.

## State

- SQLite is authoritative for upload and recovery state.
- A known YouTube video ID prevents duplicate upload.
- Video, thumbnail, and playlist stages have independent retry behavior.
- Fingerprints detect content mutations before retry.

## Configuration

- Configuration is named `youtube-uploader.toml` by default.
- Relative paths resolve from the configuration file.
- Credentials come from environment variables or OAuth files, never content JSON.

## Known limitations

- YouTube publication requires a sufficiently future timestamp and account-specific eligibility.
- Offline metadata is deterministic; provider metadata is optional.
