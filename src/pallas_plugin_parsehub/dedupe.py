import hashlib
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from nonebot import logger

_MAX_AGE_SECONDS = 3600


class Dedupe:
    """按会话去重；可选 SQLite 文件用于跨进程协调。"""

    def __init__(self, database_path: Path | None = None):
        self._database_path = database_path
        self._seen: dict[tuple[str, str], float] = {}
        self._inflight: dict[tuple[str, str], float] = {}
        self._owners: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()
        self._warning_logged = False

    def claim(self, session: str, key: str, window: int) -> bool:
        now = time.monotonic()
        identity = (session, key)
        with self._lock:
            self._prune(now)
            if identity in self._inflight:
                return False
            last_seen = self._seen.get(identity)
            if window > 0 and last_seen is not None and now - last_seen < window:
                return False

            if self._database_path is None:
                self._inflight[identity] = now
                return True

            owner = uuid4().hex
            if not self._claim_database(session, key, window, owner):
                return False
            self._inflight[identity] = now
            self._owners[identity] = owner
            return True

    def commit(self, session: str, key: str, window: int = 120) -> None:
        identity = (session, key)
        with self._lock:
            self._inflight.pop(identity, None)
            owner = self._owners.pop(identity, None)
            if self._database_path is None:
                if window > 0:
                    self._seen[identity] = time.monotonic()
                return
            if owner:
                self._finish_database(session, key, owner, commit=window > 0)

    def release(self, session: str, key: str) -> None:
        identity = (session, key)
        with self._lock:
            self._inflight.pop(identity, None)
            owner = self._owners.pop(identity, None)
            if self._database_path is not None and owner:
                self._finish_database(session, key, owner, commit=False)

    def renew(self, session: str, key: str) -> bool:
        identity = (session, key)
        with self._lock:
            if identity not in self._inflight:
                return False
            self._inflight[identity] = time.monotonic()
            owner = self._owners.get(identity)
            if self._database_path is None:
                return True
            return bool(owner and self._renew_database(session, key, owner))

    def _connect(self) -> sqlite3.Connection:
        path = self._database_path
        if path is None:
            raise RuntimeError("SQLite dedupe path is not configured")
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=5)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS claims (
                identity TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                at REAL NOT NULL,
                owner TEXT
            )
            """
        )
        return connection

    def _claim_database(self, session: str, key: str, window: int, owner: str) -> bool:
        identity = self._shared_identity(session, key)
        now = time.time()
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    DELETE FROM claims
                    WHERE (state = 'inflight' AND at <= ?)
                       OR (state = 'seen' AND at <= ?)
                    """,
                    (now - _MAX_AGE_SECONDS, now - window),
                )
                existing = connection.execute(
                    "SELECT state, at FROM claims WHERE identity = ?",
                    (identity,),
                ).fetchone()
                if existing:
                    state, started_at = existing
                    age = now - started_at
                    if state == "inflight" or (window > 0 and age < window):
                        return False
                connection.execute(
                    """
                    INSERT OR REPLACE INTO claims(identity, state, at, owner)
                    VALUES (?, 'inflight', ?, ?)
                    """,
                    (identity, now, owner),
                )
            return True
        except Exception as exc:
            self._warn_database(exc)
            return False

    def _finish_database(self, session: str, key: str, owner: str, *, commit: bool) -> None:
        identity = self._shared_identity(session, key)
        now = time.time()
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                existing = connection.execute(
                    "SELECT owner FROM claims WHERE identity = ?",
                    (identity,),
                ).fetchone()
                if not existing or existing[0] != owner:
                    return
                if commit:
                    connection.execute(
                        """
                        UPDATE claims SET state = 'seen', at = ?, owner = NULL
                        WHERE identity = ?
                        """,
                        (now, identity),
                    )
                else:
                    connection.execute(
                        "DELETE FROM claims WHERE identity = ?",
                        (identity,),
                    )
        except Exception as exc:
            self._warn_database(exc)

    def _renew_database(self, session: str, key: str, owner: str) -> bool:
        identity = self._shared_identity(session, key)
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                cursor = connection.execute(
                    """
                    UPDATE claims SET at = ?
                    WHERE identity = ? AND owner = ? AND state = 'inflight'
                    """,
                    (time.time(), identity, owner),
                )
            return cursor.rowcount == 1
        except Exception as exc:
            self._warn_database(exc)
            return False

    @staticmethod
    def _shared_identity(session: str, key: str) -> str:
        raw = f"{session}\0{key}".encode("utf-8", errors="replace")
        return hashlib.sha256(raw).hexdigest()

    def _warn_database(self, exc: Exception) -> None:
        if self._warning_logged:
            return
        self._warning_logged = True
        logger.warning(
            "ParseHub shared dedupe database operation failed [{}]",
            type(exc).__name__,
        )

    def _prune(self, now: float) -> None:
        for identity, seen_at in list(self._seen.items()):
            if now - seen_at >= _MAX_AGE_SECONDS:
                self._seen.pop(identity, None)
        for identity, started_at in list(self._inflight.items()):
            if now - started_at >= _MAX_AGE_SECONDS:
                self._inflight.pop(identity, None)
                self._owners.pop(identity, None)
