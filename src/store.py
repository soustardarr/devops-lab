"""One connection per request. PostgreSQL in the cluster, SQLite for a single VM."""
import os
import sqlite3
import threading
from contextlib import contextmanager, closing


class StoreUnavailable(Exception):
    pass


class Notes:
    def __init__(self, database_url="", sqlite_path="/tmp/notes.db"):
        self.url = database_url
        self.path = sqlite_path
        self._initialized = False
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls):
        return cls(os.getenv("DATABASE_URL"), os.getenv("SQLITE_PATH", "/tmp/notes.db"))

    def _init(self, db):
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            # A PostgreSQL advisory lock serializes schema creation across pods.
            if self.url:
                db.execute("SELECT pg_advisory_xact_lock(8467532)")
            key = "BIGSERIAL" if self.url else "INTEGER"
            db.execute(f"CREATE TABLE IF NOT EXISTS notes (id {key} PRIMARY KEY, body TEXT NOT NULL)")
            db.commit()
            self._initialized = True

    @contextmanager
    def connection(self):
        if self.url:
            import psycopg
            connect = lambda: psycopg.connect(self.url, connect_timeout=3)
            db_error = psycopg.Error
        else:
            connect = lambda: sqlite3.connect(self.path, timeout=3)
            db_error = sqlite3.Error
        try:
            with closing(connect()) as db:
                self._init(db)
                yield db
                db.commit()
        except db_error as exc:
            raise StoreUnavailable from exc

    def ready(self):
        with self.connection() as db:
            db.execute("SELECT id FROM notes LIMIT 1").fetchone()

    def recent(self):
        with self.connection() as db:
            rows = db.execute("SELECT id, body FROM notes ORDER BY id DESC LIMIT 100").fetchall()
        return [{"id": key, "text": text} for key, text in rows]

    def create(self, text):
        with self.connection() as db:
            placeholder = "%s" if self.url else "?"
            cur = db.execute(f"INSERT INTO notes (body) VALUES ({placeholder}) RETURNING id", (text,))
            key = cur.fetchone()[0]
        return {"id": key, "text": text}
