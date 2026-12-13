# Privacy Policy

Effective date: 13 December 2026

This policy describes how this application (the "Application"), a local command-line tool
for uploading videos to YouTube, accesses, uses, stores and shares data.

## YouTube API Services

The Application uses YouTube API Services. By using the Application you agree to be bound by
the YouTube Terms of Service: https://www.youtube.com/t/terms

Google's handling of your data is described in the Google Privacy Policy:
https://policies.google.com/privacy

## Where the Application runs

The Application runs entirely on the user's own computer. It has no server, no website
backend, no user accounts and no analytics. The developer receives no data from it.

## Data the Application accesses

When the user explicitly runs an upload or retry command and signs in with Google, the
Application uses the following YouTube API scopes:

- `https://www.googleapis.com/auth/youtube.upload` to upload videos.
- `https://www.googleapis.com/auth/youtube` to read the signed-in channel's ID, title and
  handle, set video thumbnails and add videos to playlists.

It reads basic information about the signed-in channel (channel ID, title, handle) only to
show the user which channel they are signed in to and to refuse uploads to a channel other
than the one the user configured. It does not read the user's other videos, comments,
subscribers, analytics or any other account data.

## Data the Application sends

- **To YouTube (Google):** the video files, thumbnails, titles, descriptions, tags,
  language, audience settings, scheduling times and playlist assignments that the user
  chooses to upload from their own folders.
- **To OpenAI or Anthropic, only if the user enables metadata generation in the
  configuration:** the text description, folder name, category and optional metadata from
  the content folder, used to draft a title, description and tags. No Google or YouTube
  account data and no credentials are sent to these providers. Their own privacy policies
  apply to that processing.

The Application sends no data anywhere else, and does not sell, share or transfer data to
any third party.

## Data stored on the user's computer

- **Google authorization tokens** are saved in local files readable only by the user
  (permission mode 600) and are used only to call YouTube API Services on the user's behalf.
- **A local SQLite database** records upload runs: folder paths, file fingerprints, the
  metadata used, the resulting YouTube video IDs, channel name and ID, and errors. It is
  used to prevent duplicate uploads and to resume interrupted ones.

This data stays on the user's computer. It is kept until the user deletes it.

## Revoking access and deleting data

- Revoke the Application's access to a Google account at any time at
  https://myaccount.google.com/permissions or through Google's security settings:
  https://security.google.com/settings/security/permissions
- Delete the local token files and the local state database (by default in the
  `.myvideo-uploader` folder next to the configuration file) to remove all stored data.

The Application never deletes videos or other content from YouTube.

## Terms

Use of the Application is also governed by its [Terms of Service](TERMS.md).

## Changes

Changes to this policy are published in this file, with a new effective date.

## Contact

Questions about this policy: open an issue in this project's GitHub repository.
