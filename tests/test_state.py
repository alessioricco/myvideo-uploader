from pathlib import Path

from myvideo_uploader.state import SCHEMA_VERSION, StateStore


def test_state_run_and_retry_transitions(tmp_path: Path) -> None:
    store = StateStore(tmp_path / ".myvideo-uploader" / "state.sqlite3")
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


def test_version_1_database_is_migrated(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "state.sqlite3"
    legacy = sqlite3.connect(path)
    legacy.executescript(
        """
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO schema_meta VALUES ('schema_version', '1');
        CREATE TABLE runs (id TEXT PRIMARY KEY, kind TEXT NOT NULL, dry_run INTEGER NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE content_items (id TEXT PRIMARY KEY, run_id TEXT NOT NULL,
            folder_path TEXT NOT NULL, fingerprint TEXT NOT NULL, category TEXT,
            playlist_id TEXT, metadata_json TEXT, publish_at TEXT, youtube_video_id TEXT,
            thumbnail_state TEXT NOT NULL DEFAULT 'pending',
            playlist_state TEXT NOT NULL DEFAULT 'pending', status TEXT NOT NULL,
            error_class TEXT, safe_error TEXT, failed_at TEXT, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL);
        """
    )
    legacy.commit()
    legacy.close()

    store = StateStore(path)
    assert store.schema_version() == SCHEMA_VERSION
    run_id = store.create_run()
    store.create_item(run_id, "f", "fp", None, None, {}, None, provenance={"provider": "x"})
    assert store.list_status(run_id)[0]["items"][0]["provenance_json"] == '{"provider": "x"}'
    StateStore(path)  # reopening an up-to-date database is a no-op
    assert store.schema_version() == SCHEMA_VERSION
