# Configuration

Copy `myvideo-uploader.example.toml` to `myvideo-uploader.toml`. Relative paths resolve from the configuration file.

## State and upload records

`[state] database_path` is the SQLite state database (default
`.myvideo-uploader/state.sqlite3`). `[state] uploads_dir` is where readable Markdown upload
records are written (default: `uploads` next to the database). Both are local and gitignored by
default; records contain local folder paths and video IDs, so keep a custom `uploads_dir`
out of any repository.

## YouTube category

`[youtube] category_id` sets the YouTube video category for uploads (default `"22"`, People &
Blogs). `[youtube.category_ids]` maps a content category folder to its own ID and wins over the
default. IDs must be numeric. Common IDs: 1 Film & Animation, 10 Music, 17 Sports, 20 Gaming,
22 People & Blogs, 23 Comedy, 24 Entertainment, 25 News & Politics, 26 Howto & Style,
27 Education, 28 Science & Technology. Available categories vary by region; YouTube rejects an
ID that is not assignable. The ID is stored with each item, so `retry` reuses the original one.

Set provider API keys in environment variables. Never place OAuth credentials or API keys in content JSON or source folders.

Live YouTube operations require a Google OAuth client-secrets file and create a local token file. Keep both outside version control.
