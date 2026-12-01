from pathlib import Path

from typer.testing import CliRunner

from youtube_uploader.cli import app


def test_upload_dry_run_never_requires_yes(content_folder: Path) -> None:
    result = CliRunner().invoke(app, ["upload", str(content_folder), "--dry-run"])
    assert result.exit_code == 0
