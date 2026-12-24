"""Persistent SQLite + FTS5 Meeting Vault, Prep Profiles, hybrid embeddings, and config store."""

import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

import numpy as np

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
    """Thread-safe SQLite (WAL) store for meetings, profiles, hybrid chunks, suggestions, and prefs."""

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
                    live_insights TEXT NOT NULL DEFAULT '',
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

                CREATE TABLE IF NOT EXISTS suggestions (
                    id TEXT PRIMARY KEY,
                    meeting_id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    how_to_say TEXT NOT NULL DEFAULT '',
                    what_to_say TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'fast',
                    citations_json TEXT NOT NULL DEFAULT '[]',
                    ttft_ms INTEGER,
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

                CREATE TABLE IF NOT EXISTS chunk_embeddings (
                    chunk_id INTEGER PRIMARY KEY,
                    model TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    vector BLOB NOT NULL,
                    FOREIGN KEY (chunk_id) REFERENCES context_chunks(id) ON DELETE CASCADE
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

                CREATE TABLE IF NOT EXISTS prep_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    context TEXT NOT NULL DEFAULT '',
                    repo_path TEXT NOT NULL DEFAULT '',
                    tone TEXT NOT NULL DEFAULT 'conversational',
                    profile TEXT NOT NULL DEFAULT 'general',
                    provider TEXT NOT NULL DEFAULT 'gemini',
                    ollama_model TEXT NOT NULL DEFAULT 'llama3.2',
                    openai_base_url TEXT NOT NULL DEFAULT 'https://api.groq.com/openai/v1',
                    openai_model TEXT NOT NULL DEFAULT 'llama-3.3-70b-versatile',
                    default_mode TEXT NOT NULL DEFAULT 'context',
                    auto_trigger_mode TEXT NOT NULL DEFAULT 'questions',
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Safe migration for existing DBs created before live_insights
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(meetings)").fetchall()
            }
            if "live_insights" not in cols:
                conn.execute("ALTER TABLE meetings ADD COLUMN live_insights TEXT NOT NULL DEFAULT ''")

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

    # ---------------- Prep Profiles / Workspaces ----------------
    def list_profiles(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM prep_profiles ORDER BY updated_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM prep_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            return dict(row) if row else None

    def save_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name", "")).strip() or "Untitled Profile"
        pid = str(data.get("id", "")).strip() or uuid.uuid4().hex[:12]
        now = _now_iso()
        record = {
            "id": pid,
            "name": name,
            "context": str(data.get("context", "")),
            "repo_path": str(data.get("repo_path", data.get("repoPath", ""))),
            "tone": str(data.get("tone", "conversational")),
            "profile": str(data.get("profile", "general")),
            "provider": str(data.get("provider", "gemini")),
            "ollama_model": str(data.get("ollama_model", data.get("ollamaModel", "llama3.2"))),
            "openai_base_url": str(
                data.get("openai_base_url", data.get("openaiBaseUrl", "https://api.groq.com/openai/v1"))
            ),
            "openai_model": str(
                data.get("openai_model", data.get("openaiModel", "llama-3.3-70b-versatile"))
            ),
            "default_mode": str(data.get("default_mode", data.get("defaultMode", "context"))),
            "auto_trigger_mode": str(
                data.get("auto_trigger_mode", data.get("autoTriggerMode", "questions"))
            ),
            "updated_at": now,
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO prep_profiles(
                    id, name, context, repo_path, tone, profile, provider,
                    ollama_model, openai_base_url, openai_model,
                    default_mode, auto_trigger_mode, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    context = excluded.context,
                    repo_path = excluded.repo_path,
                    tone = excluded.tone,
                    profile = excluded.profile,
                    provider = excluded.provider,
                    ollama_model = excluded.ollama_model,
                    openai_base_url = excluded.openai_base_url,
                    openai_model = excluded.openai_model,
                    default_mode = excluded.default_mode,
                    auto_trigger_mode = excluded.auto_trigger_mode,
                    updated_at = excluded.updated_at
                """,
                tuple(record.values()),
            )
        return record

    def delete_profile(self, profile_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM prep_profiles WHERE id = ?", (profile_id,))

    # ---------------- Meetings, Utterances & Suggestions ----------------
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

    def append_suggestion(
        self,
        meeting_id: str,
        question: str,
        how_to_say: str,
        what_to_say: str,
        source: str = "fast",
        citations: list[str] | None = None,
        ttft_ms: int | None = None,
    ) -> str:
        rec_id = uuid.uuid4().hex[:12]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO suggestions(
                    id, meeting_id, question, how_to_say, what_to_say,
                    source, citations_json, ttft_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec_id,
                    meeting_id,
                    question,
                    how_to_say,
                    what_to_say,
                    source,
                    json.dumps(citations or []),
                    ttft_ms,
                    _now_iso(),
                ),
            )
        return rec_id

    def update_meeting_insights(self, meeting_id: str, insights_md: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE meetings SET live_insights = ? WHERE id = ?",
                (insights_md, meeting_id),
            )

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
                           (SELECT COUNT(*) FROM utterances u WHERE u.meeting_id = m.id) AS turn_count,
                           (SELECT COUNT(*) FROM suggestions s WHERE s.meeting_id = m.id) AS suggestion_count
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
                           (SELECT COUNT(*) FROM utterances u WHERE u.meeting_id = m.id) AS turn_count,
                           (SELECT COUNT(*) FROM suggestions s WHERE s.meeting_id = m.id) AS suggestion_count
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
            suggs = conn.execute(
                "SELECT id, question, how_to_say, what_to_say, source, citations_json, ttft_ms, created_at "
                "FROM suggestions WHERE meeting_id = ? ORDER BY rowid ASC",
                (meeting_id,),
            ).fetchall()
            data = dict(row)
            data["utterances"] = [dict(u) for u in utts]
            parsed_suggs = []
            for s in suggs:
                sd = dict(s)
                try:
                    sd["citations"] = json.loads(sd.pop("citations_json", "[]"))
                except Exception:
                    sd["citations"] = []
                parsed_suggs.append(sd)
            data["suggestions"] = parsed_suggs
            return data

    def delete_meeting(self, meeting_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))

    # ---------------- Windowed Context Index & Hybrid Embeddings ----------------
    def list_sources(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.id, s.name, s.kind, s.origin, s.updated_at,
                       COUNT(c.id) AS chunk_count
                FROM context_sources s
                LEFT JOIN context_chunks c ON c.source_id = s.id
                GROUP BY s.id
                ORDER BY s.updated_at DESC, s.name ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_source(self, source_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM context_sources WHERE id = ?", (source_id,))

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

    def get_chunks_missing_embeddings(
        self, model: str, limit: int = 120
    ) -> list[tuple[int, str]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT c.id, c.content
                FROM context_chunks c
                LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id AND e.model = ?
                WHERE e.chunk_id IS NULL
                ORDER BY c.id DESC
                LIMIT ?
                """,
                (model, limit),
            ).fetchall()
            return [(int(r["id"]), str(r["content"])) for r in rows]

    def save_embeddings(self, model: str, pairs: list[tuple[int, list[float]]]) -> int:
        if not pairs:
            return 0
        rows = []
        for chunk_id, vec in pairs:
            arr = np.asarray(vec, dtype=np.float32)
            norm = float(np.linalg.norm(arr))
            if norm > 0:
                arr = arr / norm
            rows.append((chunk_id, model, int(arr.shape[0]), arr.tobytes()))
        with self._lock, self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO chunk_embeddings(chunk_id, model, dim, vector) VALUES (?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def search_chunks(
        self, query: str, limit: int = 4, max_chars: int = 5000
    ) -> list[dict[str, Any]]:
        fts = _fts_query(query, drop_stopwords=True)
        if not fts:
            return []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT c.id, c.label, c.start_line, c.content, s.name, s.kind,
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
                    "id": int(r["id"]),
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

    def hybrid_search_chunks(
        self,
        query: str,
        query_vec: list[float] | None = None,
        model: str = "",
        limit: int = 4,
        max_chars: int = 5000,
    ) -> list[dict[str, Any]]:
        """Combines FTS5 BM25 and cosine embedding similarity using Reciprocal Rank Fusion (RRF)."""
        fts_hits = self.search_chunks(query, limit=limit * 3, max_chars=max_chars * 4)
        if not query_vec or not model:
            return fts_hits[:limit]

        q = np.asarray(query_vec, dtype=np.float32)
        q_norm = float(np.linalg.norm(q))
        if q_norm == 0:
            return fts_hits[:limit]
        q = q / q_norm
        dim = int(q.shape[0])

        vec_candidates: list[tuple[float, dict[str, Any]]] = []
        with self._lock, self._connect() as conn:
            emb_rows = conn.execute(
                """
                SELECT c.id, c.label, c.start_line, c.content, s.name, s.kind, e.vector
                FROM chunk_embeddings e
                JOIN context_chunks c ON c.id = e.chunk_id
                JOIN context_sources s ON s.id = c.source_id
                WHERE e.model = ? AND e.dim = ?
                """,
                (model, dim),
            ).fetchall()

        if not emb_rows:
            return fts_hits[:limit]

        for r in emb_rows:
            vec = np.frombuffer(r["vector"], dtype=np.float32)
            score = float(np.dot(q, vec))
            if score >= 0.25:
                vec_candidates.append(
                    (
                        score,
                        {
                            "id": int(r["id"]),
                            "source": r["name"],
                            "kind": r["kind"],
                            "label": r["label"],
                            "startLine": r["start_line"],
                            "content": r["content"],
                        },
                    )
                )
        vec_candidates.sort(key=lambda x: x[0], reverse=True)
        vec_hits = [item for _, item in vec_candidates[: limit * 3]]

        rrf_scores: dict[int, float] = {}
        by_id: dict[int, dict[str, Any]] = {}
        for rank, item in enumerate(fts_hits):
            cid = item["id"]
            by_id[cid] = item
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (60.0 + rank + 1.0)
        for rank, item in enumerate(vec_hits):
            cid = item["id"]
            by_id[cid] = item
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (60.0 + rank + 1.0)

        ranked = sorted(rrf_scores.items(), key=lambda kv: kv[1], reverse=True)
        out: list[dict[str, Any]] = []
        total = 0
        for cid, _ in ranked:
            item = by_id[cid]
            if total + len(item["content"]) > max_chars and out:
                break
            out.append(item)
            total += len(item["content"])
            if len(out) >= limit:
                break
        return out
