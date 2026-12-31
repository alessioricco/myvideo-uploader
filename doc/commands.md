# Command reference

Every command prints its options with `-h` or `--help`:

```bash
myvideo-uploader -h
myvideo-uploader upload -h
```

Only `upload --yes` and `retry --yes` contact YouTube. Everything else is local.

## Options shared by several commands

| Option | Commands | Meaning |
|---|---|---|
| `--config PATH` | all | Configuration file. Default: `myvideo-uploader.toml` in the current folder. |
| `--category NAME` | discover, validate, plan, upload | Category to use when it cannot be read from the folder path. |
| `--channel NAME` | plan, upload, retry, forget, mark-uploaded | Channel profile from `[channels.NAME]`. With channels configured, needed for folders that no `channel.md` sends to a channel; folders that `channel.md` sends elsewhere are skipped. |
| `--json` | discover, validate, plan, status | Machine-readable output. |
| `-h`, `--help` | all | Show the command's options and exit. |

## discover

```bash
myvideo-uploader discover PATH [--config PATH] [--category NAME] [--json]
```

Lists every content folder found under `PATH`, with its layout (serendipity-format v1 or
legacy), category, and whether it is valid. Exit code 2 if any folder is invalid.

## validate

```bash
myvideo-uploader validate PATH [--config PATH] [--category NAME] [--quick] [--json]
```

Runs every local check and prints each issue as `error`, `warning`, or `skipped` (a v1 folder
without `ready.json` yet). Exit code 2 if any folder has an error.

For serendipity-format folders it verifies the SHA-256 of every file against `ready.json`,
which reads each whole video (a 30 GB video takes a while). `--quick` compares file sizes only.

How each command checks a v1 seal:

| Command | Check |
|---|---|
| `discover`, `plan`, `upload --dry-run` | file sizes only (fast) |
| `validate` | full SHA-256, or sizes with `--quick` |
| `upload --yes`, `retry --yes` (re-upload) | sizes while planning, then full SHA-256 once, right before each video is sent |

## plan

```bash
myvideo-uploader plan PATH [--config PATH] [--category NAME] [--channel NAME]
                          [--publish-at TIME] [--interval-hours HOURS]
                          [--skip-invalid] [--json]
```

Shows what an upload would do, per folder: layout, title, tags, thumbnail, playlist, YouTube
category, publish time, privacy, and the full description. Writes nothing and makes no network
call. Folders already uploaded are left out.

| Option | Meaning |
|---|---|
| `--publish-at TIME` | Publish time of the first video, ISO 8601 with a timezone, e.g. `2026-12-20T17:00:00Z`. Without it, nothing is scheduled. |
| `--interval-hours HOURS` | Hours between the publish times of consecutive videos. Required when scheduling more than one. |
| `--skip-invalid` | Plan the valid folders and report the invalid ones, instead of stopping. |
| `--dry-run` | Accepted for symmetry with `upload`; `plan` is always a dry run. |

## upload

```bash
myvideo-uploader upload PATH [--config PATH] [--category NAME] [--channel NAME]
                            [--publish-at TIME] [--interval-hours HOURS]
                            [--skip-invalid] (--dry-run | --yes)
```

Uploads every valid, not-yet-uploaded folder as a **private** video, then sets the thumbnail and
adds it to the playlist. While a video is sent, a progress line shows how much is sent, the
speed, and the time left (on a terminal it is rewritten in place; in a log, one line every
10%). After each folder, a readable record is written to the uploads folder
(see [Upload records](#upload-records)).

| Option | Meaning |
|---|---|
| `--yes` | Required for a real upload. Without it (and without `--dry-run`) nothing happens. |
| `--dry-run` | Show what would be uploaded; no login, no network, no state. |
| `--publish-at`, `--interval-hours` | Schedule publication, as for `plan`. |
| `--skip-invalid` | Upload the valid folders and report the invalid ones, instead of stopping. |

## status

```bash
myvideo-uploader status [--config PATH] [--run-id ID] [--json]
```

Lists runs and their items from the local database: status, video ID, thumbnail and playlist
state. Never creates a database.

## retry

```bash
myvideo-uploader retry (--run-id ID | --folder PATH) [--config PATH] [--channel NAME]
                       [--allow-uncertain-retry] [--allow-changed-content] (--dry-run | --yes)
```

Finishes what a run left undone (thumbnail, playlist, or the upload itself), reusing the
metadata and publish time stored with the original run. Never uploads a second copy of an item
with a recorded video ID. Rewrites the item's upload record.

| Option | Meaning |
|---|---|
| `--run-id ID` | Retry the unfinished items of this run. |
| `--folder PATH` | Retry the latest recorded item of this folder. |
| `--channel NAME` | Defaults to the channel of the original run; a different one is refused. |
| `--dry-run` | Show what would be retried. |
| `--yes` | Required for a real retry. |
| `--allow-uncertain-retry` | Re-upload an item whose earlier upload may have succeeded. Check YouTube Studio first: this can create a duplicate. |
| `--allow-changed-content` | Retry although the folder's files changed since the original run. |

## forget

```bash
myvideo-uploader forget --folder PATH [--config PATH] [--channel NAME] [--yes]
```

Removes every record of a folder from the local state database, so the folder can be uploaded
again: useful when testing. Without `--yes` it only lists what would be removed.

- Local only: it never contacts YouTube, and never deletes videos, content files, or upload
  records. Each record of the folder gets a "Forgotten" note, because it may hold the ID of a
  video that still exists.
- It lists the video IDs that stay on YouTube. Uploading the folder again creates a new,
  separate video; delete the old one in YouTube Studio if you do not want two.
- `--channel NAME` removes only that channel profile's records of the folder.

## mark-uploaded

```bash
myvideo-uploader mark-uploaded --folder PATH --video-id ID [--config PATH] [--channel NAME]
```

Records a folder you uploaded by hand (for example in YouTube Studio) as uploaded, so `plan`
and `upload` skip it from now on, also when the same files are copied to another folder.

- `--video-id` takes the ID (`dQw4w9WgXcQ`) or a link to the video: `youtu.be/…`,
  `watch?v=…`, `/shorts/…` or a YouTube Studio link.
- With channels configured, the channel comes from `channel.md` or `--channel NAME` (they must
  agree): a folder counts as uploaded only for that channel.
- Local only: it never contacts YouTube and does not check that the video exists.
- It writes an upload record marked "by hand". A v1 folder must be sealed.
- If the folder is already recorded for that channel, it refuses; `forget` removes the record
  first if you need to change it.

## Upload records

After every live upload or retry, one Markdown file per item is written to the uploads folder:
`.myvideo-uploader/uploads/` by default, or `[state] uploads_dir`. The name is
`<date>-<folder name>-<id>.md`, and a retry rewrites the same file. It holds:

- status, video ID, YouTube Studio and watch links;
- channel, run ID, content folder, layout and producer (or metadata source);
- upload start and end time, upload duration, video file size and average speed;
- privacy, publish time, category, playlist, thumbnail and playlist results, audience settings;
- tags, the full description, and every recorded event with its time.

Records are a readable copy: the database stays authoritative, and the tool never reads them
back. Nothing is ever written inside content folders. If a record cannot be written, the upload
still succeeds and the failure is noted in the item's events.

## Exit codes

`0` success (including a dry run) · `1` some items failed · `2` invalid input or usage ·
`3` configuration or login problem · `4` interrupted or uncertain, needs attention.
