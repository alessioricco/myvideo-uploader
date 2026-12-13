from pathlib import Path

from myvideo_uploader.config import AppConfig
from myvideo_uploader.discovery import discover
from myvideo_uploader.workflow import build_plans


def test_dry_run_plan_never_requires_network(content_folder: Path) -> None:
    config = AppConfig()
    folders = discover(content_folder, "science")
    plans = build_plans(folders, config)
    assert plans[0].privacy_status == "private"
    assert plans[0].metadata.title
