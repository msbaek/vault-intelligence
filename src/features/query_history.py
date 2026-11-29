"""Persistent history of /vis search queries with result-overlap similarity lookup."""
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set

# Minimum number of shared result paths for two searches to count as similar
DEFAULT_MIN_OVERLAP = 2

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
    query_emb     BLOB,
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
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(_SCHEMA)
            self._relax_legacy_embedding_columns(conn)

    @staticmethod
    def _relax_legacy_embedding_columns(conn) -> None:
        """Rebuild tables created with query_emb NOT NULL so NULL can be stored."""
        info = {r[1]: r[3] for r in conn.execute("PRAGMA table_info(query_history)")}
        if not info.get("query_emb"):
            return
        conn.execute("ALTER TABLE query_history RENAME TO query_history_old")
        conn.execute(_SCHEMA)
        conn.execute(
            f"INSERT INTO query_history ({_COLUMNS}, query_emb, request_emb) "
            f"SELECT {_COLUMNS}, query_emb, request_emb FROM query_history_old")
        conn.execute("DROP TABLE query_history_old")

    @contextmanager
    def _connect(self):
        """Yield a connection that commits/rolls back and is always closed."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def record(self, query: str, results: List[dict], search_method: str,
               rerank: bool, request: Optional[str] = None,
               group_id: Optional[str] = None) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO query_history (created_at, query, request, "
                "search_method, rerank, results_json, group_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (datetime.now().isoformat(timespec="seconds"), query, request,
                 search_method, int(rerank),
                 json.dumps(results, ensure_ascii=False),
                 group_id or ""),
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

    def similar_by_results(self, paths: List[str], top_k: int = 3,
                           min_overlap: int = DEFAULT_MIN_OVERLAP) -> List[SimilarGroup]:
        """Groups whose recorded result paths share >= min_overlap paths with the given paths."""
        probe = set(paths)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM query_history ORDER BY id DESC").fetchall()
        groups: Dict[str, SimilarGroup] = {}
        group_paths: Dict[str, Set[str]] = {}
        for row in rows:
            entry = _row_to_entry(row)
            g = groups.setdefault(entry.group_id, SimilarGroup(entry.group_id, 0.0))
            g.entries.append(entry)
            group_paths.setdefault(entry.group_id, set()).update(
                r["path"] for r in entry.results if "path" in r)
            if entry.note_path:
                g.note_path = entry.note_path
        for gid, g in groups.items():
            g.score = float(len(probe & group_paths[gid]))
        ranked = sorted((g for g in groups.values() if g.score >= min_overlap),
                        key=lambda g: (g.score, g.note_path is not None),
                        reverse=True)
        return ranked[:top_k]

    def link_note(self, group_id: str, note_path: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE query_history SET note_path = ? WHERE group_id = ?",
                (note_path, group_id))
            return cur.rowcount
