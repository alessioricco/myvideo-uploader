from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path

SCHEMA_VERSION = 1


class StateStore:
    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.database_path.parent.chmod(0o700)
        except OSError:
            pass
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    dry_run INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS content_items (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    folder_path TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    category TEXT,
                    playlist_id TEXT,
                    metadata_json TEXT,
                    publish_at TEXT,
                    youtube_video_id TEXT,
                    thumbnail_state TEXT NOT NULL DEFAULT 'pending',
                    playlist_state TEXT NOT NULL DEFAULT 'pending',
                    status TEXT NOT NULL,
                    error_class TEXT,
                    safe_error TEXT,
                    failed_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES runs(id)
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT,
                    item_id TEXT,
                    stage TEXT NOT NULL,
                    status TEXT NOT NULL,
                    safe_message TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES runs(id),
                    FOREIGN KEY(item_id) REFERENCES content_items(id)
                );
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    def create_run(self, kind: str = "upload", dry_run: bool = False) -> str:
        run_id = str(uuid.uuid4())
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO runs(id, kind, dry_run, status, created_at, updated_at) "
                "VALUES (?, ?, ?, 'pending', datetime('now'), datetime('now'))",
                (run_id, kind, int(dry_run)),
            )
        return run_id

    def create_item(
        self,
        run_id: str,
        folder: str,
        fingerprint: str,
        category: str | None,
        playlist_id: str | None,
        metadata: dict,
        publish_at: str | None,
        status: str = "planned",
    ) -> str:
        item_id = str(uuid.uuid4())
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO content_items("
                "id, run_id, folder_path, fingerprint, category, playlist_id, metadata_json, "
                "publish_at, status, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
                (
                    item_id,
                    run_id,
                    folder,
                    fingerprint,
                    category,
                    playlist_id,
                    json.dumps(metadata, sort_keys=True),
                    publish_at,
                    status,
                ),
            )
        return item_id

    def update_item(self, item_id: str, status: str, **fields: object) -> None:
        allowed = {
            "youtube_video_id",
            "thumbnail_state",
            "playlist_state",
            "error_class",
            "safe_error",
            "failed_at",
        }
        assignments = ["status = ?", "updated_at = datetime('now')"]
        values: list[object] = [status]
        for key, value in fields.items():
            if key in allowed:
                assignments.append(f"{key} = ?")
                values.append(value)
        values.append(item_id)
        with self._connect() as connection:
            connection.execute(
                f"UPDATE content_items SET {', '.join(assignments)} WHERE id = ?", values
            )

    def add_event(
        self,
        run_id: str | None,
        item_id: str | None,
        stage: str,
        status: str,
        safe_message: str | None = None,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO events(run_id, item_id, stage, status, safe_message, created_at) "
                "VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (run_id, item_id, stage, status, safe_message),
            )

    def update_run_status(self, run_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET status = ?, updated_at = datetime('now') WHERE id = ?",
                (status, run_id),
            )

    def list_status(self, run_id: str | None = None) -> list[dict]:
        with self._connect() as connection:
            if run_id:
                rows = connection.execute(
                    "SELECT * FROM runs WHERE id = ? ORDER BY created_at DESC", (run_id,)
                ).fetchall()
            else:
                rows = connection.execute("SELECT * FROM runs ORDER BY created_at DESC").fetchall()
            result = []
            for run in rows:
                items = connection.execute(
                    "SELECT * FROM content_items WHERE run_id = ? ORDER BY created_at",
                    (run["id"],),
                ).fetchall()
                result.append(
                    {
                        "run": dict(run),
                        "items": [dict(item) for item in items],
                    }
                )
            return result

    def get_item_by_folder(self, folder: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM content_items WHERE folder_path = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (str(Path(folder).resolve()),),
            ).fetchone()
            return dict(row) if row else None


def content_fingerprint(paths: Iterable[Path]) -> str:
    digest = sha256()
    for path in sorted((Path(path) for path in paths), key=lambda item: str(item)):
        if not path.is_file():
            continue
        digest.update(str(path.name).encode("utf-8"))
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()
