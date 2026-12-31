from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path

SCHEMA_VERSION = 4
NOW_SQL = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"

# Schema version -> statements that upgrade from the previous version.
MIGRATIONS: dict[int, list[str]] = {
    # 2: audit how metadata was produced (provider, model, prompt version, time).
    2: ["ALTER TABLE content_items ADD COLUMN provenance_json TEXT"],
    # 3: which channel profile and YouTube channel a run acted on.
    3: [
        "ALTER TABLE runs ADD COLUMN channel_name TEXT",
        "ALTER TABLE runs ADD COLUMN channel_id TEXT",
    ],
    # 4: caption tracks, as JSON {language: {"file", "state", "caption_id"}}.
    4: ["ALTER TABLE content_items ADD COLUMN captions_json TEXT"],
}


class StateStore:
    @classmethod
    def open_existing(cls, database_path: str | Path) -> StateStore | None:
        """Open the database only if it already exists; never creates files."""
        return cls(database_path) if Path(database_path).is_file() else None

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
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES ('schema_version', '1')"
            )
            self._migrate(connection)

    def _migrate(self, connection: sqlite3.Connection) -> None:
        """Apply each migration above the stored version, in order, in one transaction."""
        version = self.schema_version(connection)
        for target, statements in sorted(MIGRATIONS.items()):
            if target <= version:
                continue
            for statement in statements:
                connection.execute(statement)
            connection.execute(
                "UPDATE schema_meta SET value = ? WHERE key = 'schema_version'", (str(target),)
            )
            version = target

    def schema_version(self, connection: sqlite3.Connection | None = None) -> int:
        if connection is None:
            with self._connect() as owned:
                return self.schema_version(owned)
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        return int(row["value"]) if row else 0

    def create_run(
        self,
        kind: str = "upload",
        dry_run: bool = False,
        channel_name: str | None = None,
        channel_id: str | None = None,
    ) -> str:
        run_id = str(uuid.uuid4())
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO runs(id, kind, dry_run, status, channel_name, channel_id, "
                f"created_at, updated_at) VALUES (?, ?, ?, 'pending', ?, ?, {NOW_SQL}, {NOW_SQL})",
                (run_id, kind, int(dry_run), channel_name, channel_id),
            )
        return run_id

    def get_run(self, run_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            return dict(row) if row else None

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
        provenance: dict | None = None,
    ) -> str:
        item_id = str(uuid.uuid4())
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO content_items("
                "id, run_id, folder_path, fingerprint, category, playlist_id, metadata_json, "
                "publish_at, status, provenance_json, created_at, updated_at"
                f") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {NOW_SQL}, {NOW_SQL})",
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
                    json.dumps(provenance, sort_keys=True) if provenance else None,
                ),
            )
        return item_id

    def update_item(self, item_id: str, status: str, **fields: object) -> None:
        allowed = {
            "youtube_video_id",
            "thumbnail_state",
            "playlist_state",
            "captions_json",
            "error_class",
            "safe_error",
            "failed_at",
        }
        assignments = ["status = ?", f"updated_at = {NOW_SQL}"]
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
                f"VALUES (?, ?, ?, ?, ?, {NOW_SQL})",
                (run_id, item_id, stage, status, safe_message),
            )

    def update_run_status(self, run_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute(
                f"UPDATE runs SET status = ?, updated_at = {NOW_SQL} WHERE id = ?",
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
                    "SELECT * FROM content_items WHERE run_id = ? ORDER BY created_at, rowid",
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
                "SELECT * FROM content_items WHERE folder_path = ? AND status != 'skipped' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (str(Path(folder).resolve()),),
            ).fetchone()
            return dict(row) if row else None

    def get_item(self, item_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM content_items WHERE id = ?", (item_id,)
            ).fetchone()
            return dict(row) if row else None

    def item_events(self, item_id: str) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM events WHERE item_id = ? ORDER BY id", (item_id,)
            ).fetchall()
            return [dict(row) for row in rows]

    def items_for_folder(self, folder: str, channel_name: str | None = None) -> list[dict]:
        """Every recorded item of a folder (all runs, dry or live), oldest first. With a
        channel name, only that channel's runs and runs recorded without a channel."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT ci.*, r.channel_name AS run_channel_name FROM content_items ci "
                "JOIN runs r ON r.id = ci.run_id WHERE ci.folder_path = ? "
                "AND (? IS NULL OR r.channel_name IS NULL OR r.channel_name = ?) "
                "ORDER BY ci.created_at, ci.rowid",
                (str(Path(folder).resolve()), channel_name, channel_name),
            ).fetchall()
            return [dict(row) for row in rows]

    def forget_items(self, item_ids: list[str]) -> None:
        """Delete these items and their events in one transaction, then any run left with
        no items. Local state only: nothing on YouTube changes."""
        if not item_ids:
            return
        marks = ",".join("?" for _ in item_ids)
        with self._connect() as connection:
            run_ids = [
                row["run_id"]
                for row in connection.execute(
                    f"SELECT DISTINCT run_id FROM content_items WHERE id IN ({marks})", item_ids
                )
            ]
            connection.execute(f"DELETE FROM events WHERE item_id IN ({marks})", item_ids)
            connection.execute(f"DELETE FROM content_items WHERE id IN ({marks})", item_ids)
            for run_id in run_ids:
                left = connection.execute(
                    "SELECT 1 FROM content_items WHERE run_id = ? LIMIT 1", (run_id,)
                ).fetchone()
                if not left:
                    connection.execute("DELETE FROM events WHERE run_id = ?", (run_id,))
                    connection.execute("DELETE FROM runs WHERE id = ?", (run_id,))

    def find_prior_upload(
        self, folder: str, fingerprint: str, channel_name: str | None = None
    ) -> dict | None:
        """Latest live item for this folder or identical content that has (or may have) a
        YouTube video: a recorded video ID, or an upload that never reported back.

        With a channel name, only that channel's runs count, so the same video may go to
        several channels. Runs recorded without a channel count for every channel."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT ci.* FROM content_items ci JOIN runs r ON r.id = ci.run_id "
                "WHERE r.dry_run = 0 AND (ci.folder_path = ? OR ci.fingerprint = ?) "
                "AND (ci.youtube_video_id IS NOT NULL OR ci.status IN ('uploading', 'uncertain')) "
                "AND (? IS NULL OR r.channel_name IS NULL OR r.channel_name = ?) "
                "ORDER BY ci.created_at DESC, ci.rowid DESC LIMIT 1",
                (folder, fingerprint, channel_name, channel_name),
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
