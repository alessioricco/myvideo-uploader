# Operator guide

A step-by-step guide to setting up the uploader, doing your first real upload, and recovering when
something goes wrong. For a feature overview see the [README](../README.md).

**Safety in short:** nothing touches YouTube unless you run `upload` or `retry` **with `--yes`**.
Every video is uploaded as **private**. The tool never makes a video public, never deletes anything
on YouTube, and never modifies your source files.

---

## 1. One-time setup

### 1.1 Install

Python 3.11 or newer is required.

```bash
cd myvideo-uploader
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[youtube,llm,dev]"
myvideo-uploader --help
```

Run `source .venv/bin/activate` in every new terminal before using the tool.

### 1.2 Create Google OAuth credentials

You need a Google Cloud project with the YouTube Data API enabled and an OAuth client for a desktop
app. The Google Cloud Console layout changes from time to time, but the steps are:

1. Go to <https://console.cloud.google.com/> and create a project (for example "myvideo-uploader").
2. **APIs & Services → Library**: search for **YouTube Data API v3** and click **Enable**.
3. **OAuth consent screen** (also shown as "Google Auth Platform"):
   - User type: **External**.
   - Fill in the app name and your email.
   - Under **Test users**, add the Google account that owns your YouTube channel.
4. **Credentials → Create credentials → OAuth client ID**, application type **Desktop app**.
5. Download the JSON file and save it in the project folder as `client_secret.json`.
   It is already in `.gitignore`. Never commit it or share it.

Things to know about this setup:

- **Login expires after 7 days while the consent screen is in "Testing".** For a tool only you
  use, staying in Testing is fine: when the saved login has expired, the next `upload` or
  `retry` says so, opens the browser to sign in again, and carries on. Choose the same account
  and channel; a wrong channel is still refused. Switching the consent screen to "In production"
  avoids the weekly login, but Google then asks for a verified domain with a home page and a
  privacy policy.
- **Your Google Cloud project needs the YouTube API Services audit.** Google locks videos uploaded
  through a project that has not passed its API compliance audit to private, and a scheduled
  `publishAt` will not make them public. Videos uploaded before the audit passed may stay locked;
  check them in YouTube Studio. Once it has passed, scheduling works as described below.
- **Daily quota.** After the audit, an upload costs 1 quota unit and a project may make up to 100
  upload requests a day. Setting a thumbnail and adding to a playlist still use the general daily
  quota. Check **APIs & Services → Quotas** for your project's limits.
- **Custom thumbnails require a verified channel** (phone verification in YouTube). Without it the
  thumbnail step fails; the video is still uploaded and you can `retry` after verifying.
- **Captions**: the first live run that has caption files opens the browser to sign in again
  (once per channel): allow the new permission. `[youtube] upload_captions = false` turns
  captions off.

### 1.3 Configure

```bash
cp myvideo-uploader.example.toml myvideo-uploader.toml   # skip if it already exists
```

Edit `myvideo-uploader.toml`:

- **`[playlists]`**: map each category folder name to a real playlist ID. The ID is the `list=`
  part of the playlist URL, e.g. `https://www.youtube.com/playlist?list=PLabc123...` → `PLabc123...`.
  Remove the placeholder `PLxxxxxxxxxxxxxxxx` / `PLyyyyyyyyyyyyyyyy` entries. A category without a
  mapping still uploads; it just isn't added to a playlist.
- **`[youtube]`**: set `expected_channel = "@YourHandle"` (or the `UC...` channel ID). Every live
  run prints the channel it is logged into and refuses to upload anywhere else. To switch
  account or channel, delete `.myvideo-uploader/token.json`; at the next login pick the Google
  account, then the channel (brand account) on Google's "Choose an account" screens.
  Also: `default_language`, `default_made_for_kids`, `contains_synthetic_media`. Set
  `contains_synthetic_media = true` if your videos include realistic AI-generated content.
  `category_id` sets the YouTube category (default `"22"`, People & Blogs), and
  `[youtube.category_ids]` can give each content category its own, e.g. `science = "28"` for
  Science & Technology. See `doc/configuration.md` for the list. `plan` shows the one it will use.
- **`[llm]`**: `provider = "offline"` (the default) builds the title from the folder name
  (`black-holes` → `Black Holes`) and uses the `.txt` file as the description. To generate titles,
  descriptions and tags with a model, set `provider = "openai"` or `"anthropic"`, `enabled = true`,
  and export the API key named in `[llm.openai]`/`[llm.anthropic]`. This calls a paid API on
  live `upload` only; `plan` and `--dry-run` stay offline. Generated text that is too long is
  shortened at a word boundary, extra tags are dropped, and `<`/`>` are removed. Values in a
  folder's JSON file always win and are never altered: if they break a rule, validation fails.

The tool reads `myvideo-uploader.toml` from the current directory. To use another file, pass
`--config PATH` to any command.

### 1.4 Several channels

One Google account can own several YouTube channels (brand accounts), and one OAuth client can
upload to all of them. Give each channel a section:

```toml
[channels.serendipity]
handle = "@SerendipityHere"
[channels.serendipity.playlists]
alien = "PL..."              # playlists of this channel only

[channels.second]
handle = "@SecondChannel"
category_id = "10"           # optional, overrides [youtube] category_id
```

Then say which channel each folder goes to, in one of two ways:

- **`channel.md` files** (see below): no option needed, and one run can serve several channels.
- **`--channel NAME`** on `plan` and `upload`, for folders that no `channel.md` sends anywhere:

```bash
myvideo-uploader upload content/alien --channel serendipity --yes
```

- The first live run for a channel opens the Google login. Pick your Google account, then **that
  channel** on the "Choose an account or brand account" screen. The login is saved in
  `.myvideo-uploader/tokens/NAME.json`, so each channel logs in once.
- Every live run prints the channel it is logged into and stops (exit 3) if it is not the
  channel's `handle`. A sign-in for the wrong channel is discarded by itself: run again and pick
  the channel named in the message.
- Once `[channels]` exists, a folder with neither a `channel.md` channel nor `--channel` is
  refused, so a run never guesses.
- Each channel uses only its own playlists; the global `[playlists]` table is ignored.
- Duplicate protection is per channel: a folder already on one channel is skipped there, but can
  still be uploaded to another.
- `retry` goes back to the channel of the original run by itself, and refuses if the login is a
  different channel, even one with the same handle.

### 1.5 channel.md: channel and playlist by folder

Set the fixed top folder of your content once:

```toml
[content]
root = "~/Videos/content"
```

Then put a `channel.md` in any folder above the videos, only where you want something else
than the defaults. It applies to that folder and every folder below it; a deeper file wins,
line by line. Both lines are optional:

```
channel: @SecondChannel
playlist: https://www.youtube.com/playlist?list=PL...
```

- The channel is a handle, and must be the `handle` of one of your `[channels]`.
- The playlist is an ID or a playlist link. A file that names a different channel than the one
  above it does not inherit the playlist from above: a playlist belongs to one channel.
- A video's own `playlist_id` in `metadata.json` still wins; where neither says, the channel's
  `[channels.NAME.playlists]` mapping applies.
- A wrong line stops every folder below it (`invalid_channel_file`); nothing is guessed.
- `channel.md` goes in a folder that holds video folders, never inside a video folder.
- Without `--channel`, one run uploads to every channel it finds, one channel at a time, each
  with its own login check. With `--channel NAME`, folders that `channel.md` sends to another
  channel are skipped and listed. `--publish-at` needs a single channel per run.
- `plan` shows, for each folder, the channel and which `channel.md` chose it.
- Files are read from `[content] root` down, also when you upload one single folder. Without
  `[content] root`, `channel.md` files are ignored.

---

## 2. Organise your content

### serendipity-format v1 folders (preferred)

Apps that write the [serendipity-format](https://github.com/alessioricco/serendipity-format) v1
layout need nothing else: one folder per video with `video.mp4`, `thumbnail.jpg|png`,
`metadata.json`, `youtube.txt` and `ready.json`. Everything uploaded comes from
`metadata.json`; `youtube.txt` and `source/` are never read. The app writes `ready.json` last:
until then the folder shows as `skipped (not ready)` and nothing fails. If a file changes after
`ready.json` was written, the folder is refused; ask the app to write it again. `plan`
compares file sizes only, so it stays fast with long videos; `validate` and the upload itself
read every file to compare its SHA-256.

The playlist comes from `playlist_id` in `metadata.json`, else from its `category`, else from
the folder path as below. Files in `captions/` (`en.vtt`, `pt-BR.srt`, …) become caption
tracks. Schedule with `--publish-at`. Check a folder by hand with
`python -m serendipity_format validate FOLDER`.

### Legacy folders (deprecated)

Folders in the older layout below still work, with a `legacy_layout` warning.

```text
content/
├── science/                 ← category (maps to a playlist)
│   ├── black-holes/         ← one video per folder
│   │   ├── final.mp4
│   │   ├── description.txt
│   │   ├── thumb.jpg
│   │   └── meta.json        ← optional
│   └── quantum/
│       └── ...
└── history/
    └── roman-empire/
        └── ...
```

Each video folder must contain **exactly**:

| File | Rule |
|---|---|
| `.mp4` | exactly one |
| `.txt` | exactly one, used as the description, or as title/description/tags (see below) |
| `.jpg` / `.jpeg` / `.png` | exactly one, used as the thumbnail |
| `.json` | zero or one, optional overrides |

Filenames don't matter. Hidden files (`.DS_Store`, macOS `._*` files) are ignored. Other files in a
video folder are fine, but a second `.mp4` or `.txt` makes the folder invalid.

If the `.txt` file starts with a line reading exactly `TITLE`, it is read in sections, each
header alone on its line:

```text
TITLE
Corundel: A Pulsar Over Red Sun Oases

DESCRIPTION
Everything until the next header, kept as written.

TAGS
Corundel, pulsar, giant planet, sleep music
```

These values are used exactly as written; if one breaks a limit (title length, `max_tags`, the
500-character tag total), `validate` reports it rather than cutting it. A JSON file still wins
field by field. With an LLM provider enabled, the whole file is instead given to the model as
source material.

The category is the first folder below the path you point the tool at. If you point it at a single
video folder, the parent folder name is used. Pass `--category NAME` to set it explicitly.

### Optional `meta.json`

Any field you set here replaces the generated value:

```json
{
  "title": "Black Holes Explained in 10 Minutes",
  "description": "Overrides the .txt file if present.",
  "tags": ["space", "black holes", "physics"],
  "playlist_id": "PLabc123...",
  "language": "en",
  "made_for_kids": false,
  "contains_synthetic_media": false,
  "publish_at": "2026-12-20T17:00:00Z"
}
```

Limits checked before upload: title ≤ 100 characters, description ≤ 5000, at most 20 tags, tags
≤ 500 characters in total. Avoid `<` and `>` in titles and descriptions; YouTube rejects them.

---

## 3. Your first real upload

Do this once with a single folder before uploading a batch.

```bash
# 1. Check the folder structure (no network)
myvideo-uploader validate content/

# 2. See exactly what would be uploaded: titles, playlists, schedule (no network)
myvideo-uploader plan content/science/black-holes

# 3. Dry run of the upload command (no network)
myvideo-uploader upload content/science/black-holes --dry-run

# 4. Real upload of ONE folder
myvideo-uploader upload content/science/black-holes --yes
```

On step 4 a browser window opens for Google login the first time. Pick the channel's account and
allow access. The token is saved to `.myvideo-uploader/token.json` so you aren't asked again.

Then open **YouTube Studio → Content** and check the video: private, correct title, description,
thumbnail and playlist.

---

## 4. Everyday use

```bash
myvideo-uploader validate content/
myvideo-uploader plan content/
myvideo-uploader upload content/ --yes
myvideo-uploader status
```

- **Re-running is safe.** Folders that were already uploaded (same folder, or the same files copied
  to another folder) are skipped with `skipped (duplicate)`. Add new folders and run the same
  command again; only the new ones are uploaded.
- **One invalid folder blocks the batch** by default. To upload the valid folders anyway:
  `myvideo-uploader upload content/ --yes --skip-invalid`. The invalid ones are listed, and the
  command exits with code 2 so you notice.
- You can point the tool at the whole content root, one category (`content/science`), or one video
  folder.

### Scheduling

```bash
myvideo-uploader plan   content/science --publish-at 2026-12-20T17:00:00Z --interval-hours 24
myvideo-uploader upload content/science --publish-at 2026-12-20T17:00:00Z --interval-hours 24 --yes
```

- The first video is scheduled at `--publish-at`, each next one `--interval-hours` later, in the
  order shown by `plan`.
- Timestamps must include a timezone: `Z` for UTC, or an offset like `+01:00`. They must be in the
  future.
- A `publish_at` in a folder's `meta.json` overrides the calculated time for that folder. Once
  that time has passed, `validate` shows a warning and `plan`/`upload` refuse the folder until
  you change it (folders already uploaded are skipped as usual, so old dates do no harm there).
- Without `--publish-at`, videos stay private until you publish them yourself.
- Scheduling needs an API project that passed the YouTube API Services audit (section 1.2);
  without it, scheduled videos remain private.

---

## 5. Reading the output

During a live run each folder ends with one line, followed by a summary:

| Result | Meaning | What to do |
|---|---|---|
| `completed` | Video, thumbnail and playlist all done | Nothing |
| `skipped` | Already uploaded earlier | Nothing |
| `skipped (not ready)` | A v1 folder without `ready.json` yet | Wait for the app to finish |
| `partial` | Video uploaded, but thumbnail or playlist failed | `retry` (see below) |
| `failed` | YouTube rejected the upload; no video was created | Fix the cause, then `retry` |
| `uncertain` | The upload didn't confirm; **the video may exist** | Check YouTube Studio first (see below) |
| `blocked` | `retry` refused for safety; the message says why | Follow the message |

Exit codes: `0` all good · `1` some items failed · `2` invalid input or usage · `3` configuration
or login problem · `4` interrupted or uncertain, needs your attention.

While a video is sent you see a progress line, for example
`uploading: 7.8 GB of 26.0 GB (30%) · 112 Mbit/s · about 23 min left`.

Each uploaded item also gets a readable record in `.myvideo-uploader/uploads/` (one Markdown
file: video ID and Studio link, when, how long, file size, title, tags, description, events).
Open it in any editor; the run's output ends with the folder's path.

Check what happened at any time (local only, never contacts YouTube):

```bash
myvideo-uploader status
myvideo-uploader status --run-id RUN_ID --json
```

---

## 6. Recovering from problems

Always preview a retry first. `--dry-run` shows what would be done for each item:

```bash
myvideo-uploader retry --run-id RUN_ID --dry-run
myvideo-uploader retry --folder content/science/black-holes --dry-run
```

### Thumbnail, captions or playlist failed (`partial`)

The video is already on YouTube, and `retry` never uploads it again. It only redoes the missing
step, and of the captions only the tracks that failed:

```bash
myvideo-uploader retry --folder content/science/black-holes --yes
```

Common causes: unverified channel (thumbnail), wrong playlist ID or a playlist owned by another
account (playlist), a malformed caption file (captions). If a caption upload lost its
connection, the track may already be there: `status` shows it as `uncertain`. Check the
video's Subtitles page in YouTube Studio; if the track is missing, retry with
`--allow-uncertain-retry`.

### Upload rejected (`failed`)

YouTube refused the request, so no video exists. Read the error in the output or `status`, fix it
(for example a title that is too long or a bad tag), then:

```bash
myvideo-uploader retry --folder content/science/black-holes --yes
```

`retry` uses the title, tags and publish time saved at the original run. If you changed the files
or `meta.json`, `retry` refuses. Add `--allow-changed-content` to go ahead with the current files.

### Interrupted or unconfirmed upload (`uncertain`)

This happens after Ctrl-C, or when the connection or YouTube's servers keep failing during upload.
Short drops are handled for you: the upload is sent in 16 MB pieces and resumes where it stopped,
retrying up to 6 times in a row with growing pauses (up to 32 seconds). Only when that runs out,
or you press Ctrl-C, does the item become `uncertain`. The video may or may not exist on YouTube.
The tool won't guess, because guessing wrong creates a duplicate.

1. Open **YouTube Studio → Content** and look for the video. Check drafts and private videos too.
2. **If the video is there**, don't retry the upload. Add the thumbnail and playlist in YouTube
   Studio. The tool keeps skipping this folder.
3. **If the video is not there**, retry with the override:

   ```bash
   myvideo-uploader retry --folder content/science/black-holes --yes --allow-uncertain-retry
   ```

### Scheduled time has passed

If a failed or uncertain item's stored `publish_at` is now in the past, `retry` refuses because
YouTube would reject it. For a `failed` item, run `upload` again with a new `--publish-at`; the
folder isn't treated as a duplicate because no video was created. For an `uncertain` item, upload
it manually in YouTube Studio after checking it doesn't already exist.

### Login problems (exit code 3)

- `client secrets file not found`: check `client_secrets_file` in the config. It is resolved
  relative to the config file.
- Token expired or revoked: the tool opens the browser to sign in again by itself. If the
  token file is damaged or the login keeps failing, delete the token file and run again.

---

## 7. Local files

| Path | Contents | Back it up? |
|---|---|---|
| `myvideo-uploader.toml` | Your configuration | Yes |
| `client_secret.json` | OAuth client, secret | Keep private |
| `.myvideo-uploader/token.json` | Login token, secret | No, it can be recreated |
| `.myvideo-uploader/tokens/NAME.json` | Login token per channel, secret | No, it can be recreated |
| `.myvideo-uploader/state.sqlite3` | Upload history, video IDs, retry state | **Yes** |
| `.myvideo-uploader/uploads/*.md` | Readable record of each upload | Optional |

The state database is what prevents duplicate uploads. If you delete it, the tool no longer knows
which folders were already uploaded, and running `upload` again will upload them again.

If you upload a video by hand in YouTube Studio, tell the tool, or it will upload the folder
again:

```bash
myvideo-uploader mark-uploaded --folder PATH --video-id VIDEO_ID [--channel NAME]
```

The video ID is the part after `youtu.be/` (a full link works too).

To upload one folder again on purpose (for example while testing), don't edit or delete the
database: use `forget`. It shows what it would remove, and removes it only with `--yes`:

```bash
myvideo-uploader forget --folder PATH
myvideo-uploader forget --folder PATH --yes
```

It only changes the local database. The earlier video stays on YouTube; delete it in YouTube
Studio if you don't want two copies.
