from pathlib import Path

from typer.testing import CliRunner

from myvideo_uploader.cli import app


def test_upload_dry_run_never_requires_yes(content_folder: Path) -> None:
    result = CliRunner().invoke(app, ["upload", str(content_folder), "--dry-run"])
    assert result.exit_code == 0


def test_status_does_not_create_a_database(tmp_path) -> None:
    from typer.testing import CliRunner

    from myvideo_uploader.cli import app

    config = tmp_path / "myvideo-uploader.toml"
    config.write_text('[state]\ndatabase_path = "state/db.sqlite3"\n', encoding="utf-8")
    result = CliRunner().invoke(app, ["status", "--config", str(config)])
    assert result.exit_code == 0
    assert "No runs found." in result.output
    assert not (tmp_path / "state").exists()
