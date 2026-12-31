# Configuration

Copy `myvideo-uploader.example.toml` to `myvideo-uploader.toml`. Relative paths resolve from the configuration file.

## Content root and channel.md

`[content] root` is the fixed top folder of your content. `channel.md` files (one line
`channel: @handle`, one line `playlist: ID or link`, both optional) are read from there down to
each folder, also when you upload one folder; a deeper file wins. A handle must match the
`handle` of a `[channels.NAME]` profile. Without `root`, `channel.md` files are ignored. See
`doc/operator-guide.md` §1.5.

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

## Captions

Each file in a v1 folder's `captions/` (`<language>.vtt` or `<language>.srt`, for example
`en.vtt`, `pt-BR.srt`) is uploaded as a caption track for that language, after the thumbnail.
A folder without captions has no caption step. `[youtube] upload_captions = false` turns this
off. The YouTube API accepts captions only with the `youtube.force-ssl` permission, which the
tool asks for only in a run that has captions to send: the first such run opens the browser
once per channel to sign in again. `plan` lists the caption files either way.

Set provider API keys in environment variables. Never place OAuth credentials or API keys in content JSON or source folders.

Live YouTube operations require a Google OAuth client-secrets file and create a local token file. Keep both outside version control.
