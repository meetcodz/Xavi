"""Persistent SQLite + FTS5 Meeting Vault and config store in %APPDATA%/Xavi."""

import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from logger import get_data_dir, setup_logger

logger = setup_logger("xavi.storage")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_FTS_STOPWORDS = {
    "am", "an", "and", "any", "are", "as", "at", "be", "been", "being", "but",
    "by", "can", "could", "did", "do", "does", "doing", "done", "explain",
    "for", "from", "get", "getting", "give", "good", "got", "had", "has",
    "have", "he", "hello", "help", "her", "here", "hey", "him", "his", "how",
    "if", "in", "into", "is", "it", "its", "just", "know", "let", "like",
    "look", "made", "make", "many", "may", "me", "mean", "meaning", "means",
    "meet", "meeting", "might", "more", "most", "much", "my", "need", "nice",
    "no", "not", "now", "of", "off", "ok", "okay", "on", "one", "only", "or",
    "other", "our", "out", "over", "please", "really", "right", "said", "say",
    "see", "she", "should", "show", "so", "some", "something", "still", "such",
    "sure", "take", "talk", "tell", "than", "thank", "thanks", "that", "the",
    "their", "them", "then", "there", "these", "they", "thing", "think", "this",
    "those", "time", "to", "today", "too", "try", "up", "us", "use", "used",
    "using", "very", "want", "was", "way", "we", "well", "were", "what", "whats",
    "when", "where", "which", "while", "who", "why", "will", "with", "would",
    "yeah", "yes", "yet", "you", "your", "youre",
}

_TECH_2CHAR_TERMS = {
    "ai", "cd", "ci", "cr", "db", "gc", "go", "id", "io", "ip", "js", "ml",
    "os", "pr", "ts", "ui", "ux", "ws",
}


def _fts_query(raw: str, *, drop_stopwords: bool = False) -> str:
    tokens = re.findall(r"[a-zA-Z0-9_]{2,}", raw)
    if drop_stopwords:
        tokens = [
            t for t in tokens
            if t.lower() not in _FTS_STOPWORDS
            and (len(t) >= 3 or t.lower() in _TECH_2CHAR_TERMS)
        ]
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"*' for t in tokens[:10])


class XaviStorage:
    """Thread-safe SQLite (WAL) store for meetings, utterances, context chunks, and prefs."""

    def __init__(self, db_path: str | None = None, config_path: str | None = None) -> None:
        data_dir = get_data_dir()
        self.db_path = db_path or os.path.join(data_dir, "xavi.db")
        self.config_path = config_path or os.path.join(data_dir, "config.json")
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meetings (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    profile TEXT NOT NULL DEFAULT 'general',
                    context TEXT NOT NULL DEFAULT '',
                    summary_md TEXT NOT NULL DEFAULT '',
                    follow_up_md TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    ended_at TEXT
                );

                CREATE TABLE IF NOT EXISTS utterances (
                    id TEXT PRIMARY KEY,
                    meeting_id TEXT NOT NULL,
                    speaker TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (meeting_id) REFERENCES meetings(id) ON DELETE CASCADE
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS utterances_fts USING fts5(
                    text,
                    speaker UNINDEXED,
                    meeting_id UNINDEXED,
                    content='utterances',
                    content_rowid='rowid'
                );

                CREATE TRIGGER IF NOT EXISTS utterances_ai AFTER INSERT ON utterances BEGIN
                    INSERT INTO utterances_fts(rowid, text, speaker, meeting_id)
                    VALUES (new.rowid, new.text, new.speaker, new.meeting_id);
                END;

                CREATE TRIGGER IF NOT EXISTS utterances_ad AFTER DELETE ON utterances BEGIN
                    INSERT INTO utterances_fts(utterances_fts, rowid, text, speaker, meeting_id)
                    VALUES ('delete', old.rowid, old.text, old.speaker, old.meeting_id);
                END;

                CREATE TABLE IF NOT EXISTS context_sources (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS context_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    start_line INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    FOREIGN KEY (source_id) REFERENCES context_sources(id) ON DELETE CASCADE
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    label,
                    content,
                    source_id UNINDEXED,
                    content='context_chunks',
                    content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON context_chunks BEGIN
                    INSERT INTO chunks_fts(rowid, label, content, source_id)
                    VALUES (new.id, new.label, new.content, new.source_id);
                END;

                CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON context_chunks BEGIN
                    INSERT INTO chunks_fts(chunks_fts, rowid, label, content, source_id)
                    VALUES ('delete', old.id, old.label, old.content, old.source_id);
                END;
                """
            )

    # ---------------- Non-secret Preferences (config.json) ----------------
    def load_config(self) -> dict[str, Any]:
        if not os.path.isfile(self.config_path):
            return {}
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning("Failed to read config %s: %s", self.config_path, exc)
            return {}

    def save_config(self, data: dict[str, Any]) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.config_path)), exist_ok=True)
        tmp = f"{self.config_path}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, self.config_path)
        except Exception as exc:
            logger.warning("Failed to save config %s: %s", self.config_path, exc)

    # ---------------- Meetings & Utterances ----------------
    def create_meeting(self, title: str, profile: str = "general", context: str = "") -> str:
        meeting_id = uuid.uuid4().hex[:12]
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO meetings(id, title, profile, context, started_at) VALUES (?, ?, ?, ?, ?)",
                (meeting_id, title.strip() or "Untitled Meeting", profile, context, _now_iso()),
            )
        return meeting_id

    def append_utterance(
        self, meeting_id: str, speaker: str, text: str, uid: str | None = None
    ) -> str:
        rec_id = uid or uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO utterances(id, meeting_id, speaker, text, created_at) VALUES (?, ?, ?, ?, ?)",
                (rec_id, meeting_id, speaker, text, _now_iso()),
            )
        return rec_id

    def update_meeting_summary(
        self, meeting_id: str, summary_md: str, follow_up_md: str = ""
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE meetings SET summary_md = ?, follow_up_md = ?, ended_at = COALESCE(ended_at, ?) WHERE id = ?",
                (summary_md, follow_up_md, _now_iso(), meeting_id),
            )

    def end_meeting(self, meeting_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE meetings SET ended_at = COALESCE(ended_at, ?) WHERE id = ?",
                (_now_iso(), meeting_id),
            )

    def list_meetings(self, query: str = "", limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            q = query.strip()
            if q:
                fts = _fts_query(q)
                if not fts:
                    return []
                rows = conn.execute(
                    """
                    SELECT m.id, m.title, m.profile, m.started_at, m.ended_at,
                           length(m.summary_md) > 0 AS has_summary,
                           (SELECT COUNT(*) FROM utterances u WHERE u.meeting_id = m.id) AS turn_count
                    FROM meetings m
                    WHERE m.title LIKE ?
                       OR m.summary_md LIKE ?
                       OR m.id IN (SELECT meeting_id FROM utterances_fts WHERE utterances_fts MATCH ?)
                    ORDER BY m.started_at DESC
                    LIMIT ?
                    """,
                    (f"%{q}%", f"%{q}%", fts, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT m.id, m.title, m.profile, m.started_at, m.ended_at,
                           length(m.summary_md) > 0 AS has_summary,
                           (SELECT COUNT(*) FROM utterances u WHERE u.meeting_id = m.id) AS turn_count
                    FROM meetings m
                    ORDER BY m.started_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_meeting(self, meeting_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
            if not row:
                return None
            utts = conn.execute(
                "SELECT id, speaker, text, created_at FROM utterances WHERE meeting_id = ? ORDER BY rowid ASC",
                (meeting_id,),
            ).fetchall()
            data = dict(row)
            data["utterances"] = [dict(u) for u in utts]
            return data

    def delete_meeting(self, meeting_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))

    # ---------------- Windowed Context Index (RAG) ----------------
    def replace_source_chunks(
        self,
        source_id: str,
        name: str,
        kind: str,
        origin: str,
        chunks: list[tuple[str, int, str]],
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM context_sources WHERE id = ?", (source_id,))
            conn.execute(
                "INSERT INTO context_sources(id, name, kind, origin, updated_at) VALUES (?, ?, ?, ?, ?)",
                (source_id, name, kind, origin, _now_iso()),
            )
            conn.executemany(
                "INSERT INTO context_chunks(source_id, label, start_line, content) VALUES (?, ?, ?, ?)",
                [(source_id, label, line_no, text) for label, line_no, text in chunks],
            )

    def replace_kind_batch(
        self,
        kind: str,
        sources: list[tuple[str, str, str, list[tuple[str, int, str]]]],
    ) -> int:
        """Replaces all sources & chunks of a kind in ONE SQLite transaction (100x faster on Windows)."""
        now = _now_iso()
        total = 0
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM context_sources WHERE kind = ?", (kind,))
            for source_id, name, origin, chunks in sources:
                conn.execute(
                    "INSERT INTO context_sources(id, name, kind, origin, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (source_id, name, kind, origin, now),
                )
                conn.executemany(
                    "INSERT INTO context_chunks(source_id, label, start_line, content) VALUES (?, ?, ?, ?)",
                    [(source_id, label, line_no, text) for label, line_no, text in chunks],
                )
                total += len(chunks)
        return total

    def clear_source_kind(self, kind: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM context_sources WHERE kind = ?", (kind,))

    def search_chunks(
        self, query: str, limit: int = 4, max_chars: int = 5000
    ) -> list[dict[str, Any]]:
        fts = _fts_query(query, drop_stopwords=True)
        if not fts:
            return []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT c.label, c.start_line, c.content, s.name, s.kind,
                       bm25(chunks_fts) AS rank
                FROM chunks_fts f
                JOIN context_chunks c ON c.id = f.rowid
                JOIN context_sources s ON s.id = c.source_id
                WHERE chunks_fts MATCH ?
                ORDER BY rank ASC
                LIMIT ?
                """,
                (fts, limit * 2),
            ).fetchall()

        results: list[dict[str, Any]] = []
        total = 0
        for r in rows:
            content = r["content"]
            if total + len(content) > max_chars and results:
                break
            results.append(
                {
                    "source": r["name"],
                    "kind": r["kind"],
                    "label": r["label"],
                    "startLine": r["start_line"],
                    "content": content,
                }
            )
            total += len(content)
            if len(results) >= limit:
                break
        return results
