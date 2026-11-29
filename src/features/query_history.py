"""Persistent history of /vis search queries with semantic similarity lookup."""
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np

# Calibrated with BGE-M3: paraphrase 0.444, unrelated 0.262 (midpoint ~0.35)
DEFAULT_MIN_SCORE = 0.35

_SCHEMA = """
CREATE TABLE IF NOT EXISTS query_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT NOT NULL,
    query         TEXT NOT NULL,
    request       TEXT,
    search_method TEXT NOT NULL,
    rerank        INTEGER NOT NULL,
    results_json  TEXT NOT NULL,
    group_id      TEXT NOT NULL,
    note_path     TEXT,
    query_emb     BLOB NOT NULL,
    request_emb   BLOB
)
"""
_COLUMNS = (
    "id, created_at, query, request, search_method, rerank, "
    "results_json, group_id, note_path"
)


@dataclass
class HistoryEntry:
    id: int
    created_at: str
    query: str
    request: Optional[str]
    search_method: str
    rerank: bool
    results: List[dict]
    group_id: Optional[str]
    note_path: Optional[str]


@dataclass
class SimilarGroup:
    group_id: str
    score: float
    entries: List[HistoryEntry] = field(default_factory=list)
    note_path: Optional[str] = None


def _row_to_entry(row) -> HistoryEntry:
    return HistoryEntry(
        id=row[0], created_at=row[1], query=row[2], request=row[3],
        search_method=row[4], rerank=bool(row[5]),
        results=json.loads(row[6]), group_id=row[7], note_path=row[8],
    )


class QueryHistoryStore:
    def __init__(self, db_path: Path, encoder: Callable[[str], np.ndarray]):
        self.db_path = Path(db_path)
        self._encoder = encoder
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(_SCHEMA)

    @contextmanager
    def _connect(self):
        """Yield a connection that commits/rolls back and is always closed."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _embed(self, text: str) -> bytes:
        """Encode text and L2-normalize so that dot product equals cosine."""
        vec = np.asarray(self._encoder(text), dtype=np.float32).ravel()
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec = vec / norm
        return vec.astype(np.float32).tobytes()

    def record(self, query: str, results: List[dict], search_method: str,
               rerank: bool, request: Optional[str] = None,
               group_id: Optional[str] = None) -> int:
        query_emb = self._embed(query)
        request_emb = self._embed(request) if request else None
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO query_history (created_at, query, request, "
                "search_method, rerank, results_json, group_id, query_emb, "
                "request_emb) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (datetime.now().isoformat(timespec="seconds"), query, request,
                 search_method, int(rerank),
                 json.dumps(results, ensure_ascii=False),
                 group_id or "", query_emb, request_emb),
            )
            row_id = cur.lastrowid
            if not group_id:
                conn.execute("UPDATE query_history SET group_id = ? WHERE id = ?",
                             (f"single-{row_id}", row_id))
        return row_id

    def list(self, limit: int = 20, offset: int = 0) -> List[HistoryEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM query_history "
                "ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return [_row_to_entry(r) for r in rows]

    def similar(self, text: str, top_k: int = 3,
                min_score: float = DEFAULT_MIN_SCORE) -> List[SimilarGroup]:
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS}, query_emb, request_emb FROM query_history "
                "ORDER BY id DESC").fetchall()
        if not rows:
            return []
        probe = np.frombuffer(self._embed(text), dtype=np.float32)
        groups: Dict[str, SimilarGroup] = {}
        for row in rows:
            score = float(probe @ np.frombuffer(row[9], dtype=np.float32))
            if row[10] is not None:
                score = max(score, float(probe @ np.frombuffer(row[10], dtype=np.float32)))
            entry = _row_to_entry(row[:9])
            g = groups.setdefault(entry.group_id, SimilarGroup(entry.group_id, score))
            g.score = max(g.score, score)
            g.entries.append(entry)
            if entry.note_path:
                g.note_path = entry.note_path
        ranked = sorted(groups.values(),
                        key=lambda g: (round(g.score, 6), g.note_path is not None),
                        reverse=True)
        return [g for g in ranked if g.score >= min_score][:top_k]

    def link_note(self, group_id: str, note_path: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE query_history SET note_path = ? WHERE group_id = ?",
                (note_path, group_id))
            return cur.rowcount
