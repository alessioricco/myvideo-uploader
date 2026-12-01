# Configuration

Copy `youtube-uploader.example.toml` to `youtube-uploader.toml`. Relative paths resolve from the configuration file.

Set provider API keys in environment variables. Never place OAuth credentials or API keys in content JSON or source folders.

Live YouTube operations require a Google OAuth client-secrets file and create a local token file. Keep both outside version control.
