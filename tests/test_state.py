from pathlib import Path

from youtube_uploader.state import StateStore


def test_state_run_and_retry_transitions(tmp_path: Path) -> None:
    store = StateStore(tmp_path / ".youtube-uploader" / "state.sqlite3")
    run_id = store.create_run("upload", dry_run=False)
    item_id = store.create_item(
        run_id,
        str(tmp_path / "folder"),
        "fingerprint",
        "science",
        "PLscience",
        {"title": "Test"},
        None,
    )
    store.update_item(item_id, "uploaded", youtube_video_id="video123")
    store.update_item(item_id, "thumbnail_pending", thumbnail_state="failed")
    status = store.list_status(run_id)[0]
    item = status["items"][0]
    assert item["youtube_video_id"] == "video123"
    assert item["thumbnail_state"] == "failed"
