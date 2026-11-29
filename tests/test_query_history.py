"""Tests for QueryHistoryStore (no embeddings; overlap-based similarity)."""
import pytest

from src.features.query_history import QueryHistoryStore


@pytest.fixture
def store(tmp_path):
    return QueryHistoryStore(tmp_path / "sub" / "vis_history.db")


def res(*paths):
    return [{"path": p, "title": p, "score": 0.9, "rank": i + 1}
            for i, p in enumerate(paths)]


RES = res("003-RESOURCES/tdd.md")


def test_record_then_list_returns_entry_with_korean_roundtrip(store):
    store.record("TDD 사이클", RES, "hybrid", False, request="TDD 사이클 찾아줘")
    e = store.list()[0]
    assert e.query == "TDD 사이클"
    assert e.request == "TDD 사이클 찾아줘"
    assert e.results[0]["path"] == "003-RESOURCES/tdd.md"
    assert e.search_method == "hybrid" and e.rerank is False
    assert e.group_id == f"single-{e.id}"


def test_list_is_newest_first(store):
    store.record("a", [], "hybrid", False)
    store.record("b", [], "hybrid", True)
    assert [e.query for e in store.list()] == ["b", "a"]
    assert [e.query for e in store.list(limit=1, offset=1)] == ["a"]


def test_similar_by_results_on_empty_store_returns_empty(store):
    assert store.similar_by_results(["a.md", "b.md"]) == []


def test_similar_by_results_includes_group_with_overlap_at_least_two(store):
    store.record("q", res("a.md", "b.md", "c.md"), "hybrid", False)
    groups = store.similar_by_results(["a.md", "b.md", "x.md"])
    assert len(groups) == 1 and groups[0].score == 2


def test_similar_by_results_excludes_below_min_overlap(store):
    store.record("q", res("a.md", "b.md"), "hybrid", False)
    assert store.similar_by_results(["a.md", "x.md"]) == []  # overlap 1
    assert store.similar_by_results(["x.md", "y.md"]) == []  # overlap 0


def test_similar_by_results_min_overlap_is_configurable(store):
    store.record("q", res("a.md", "b.md"), "hybrid", False)
    assert len(store.similar_by_results(["a.md"], min_overlap=1)) == 1


def test_similar_by_results_unions_paths_across_group_entries(store):
    store.record("q1", res("a.md"), "hybrid", False, group_id="g1")
    store.record("q2", res("b.md"), "hybrid", False, group_id="g1")
    groups = store.similar_by_results(["a.md", "b.md"])
    assert len(groups) == 1
    assert groups[0].group_id == "g1" and groups[0].score == 2
    assert len(groups[0].entries) == 2


def test_similar_by_results_does_not_double_count_repeated_paths(store):
    store.record("q1", res("a.md"), "hybrid", False, group_id="g1")
    store.record("q2", res("a.md"), "hybrid", False, group_id="g1")
    assert store.similar_by_results(["a.md", "x.md"]) == []  # overlap is 1


def test_similar_by_results_sorts_by_overlap_desc(store):
    store.record("low", res("a.md", "b.md"), "hybrid", False, group_id="low")
    store.record("high", res("a.md", "b.md", "c.md"), "hybrid", False, group_id="high")
    groups = store.similar_by_results(["a.md", "b.md", "c.md"])
    assert [g.group_id for g in groups] == ["high", "low"]


def test_similar_by_results_prefers_group_with_note_on_tie(store):
    store.record("q", res("a.md", "b.md"), "hybrid", False, group_id="plain")
    store.record("q", res("a.md", "b.md"), "hybrid", False, group_id="noted")
    store.link_note("noted", "001-INBOX/n.md")
    groups = store.similar_by_results(["a.md", "b.md"])
    assert [g.group_id for g in groups] == ["noted", "plain"]
    assert groups[0].note_path == "001-INBOX/n.md"


def test_similar_by_results_respects_top_k(store):
    for i in range(4):
        store.record("q", res("a.md", "b.md"), "hybrid", False, group_id=f"g{i}")
    assert len(store.similar_by_results(["a.md", "b.md"], top_k=2)) == 2


def test_record_stores_null_embeddings(store):
    import sqlite3
    store.record("q", RES, "hybrid", False, request="r")
    with sqlite3.connect(str(store.db_path)) as conn:
        row = conn.execute("SELECT query_emb, request_emb FROM query_history").fetchone()
    assert row == (None, None)


def test_link_note_updates_all_rows_in_group(store):
    for q in ["a", "b", "c"]:
        store.record(q, [], "hybrid", False, group_id="g")
    assert store.link_note("g", "x.md") == 3
    assert {e.note_path for e in store.list()} == {"x.md"}


def test_link_note_unknown_group_returns_zero(store):
    assert store.link_note("nope", "x.md") == 0


def test_store_persists_across_instances(tmp_path):
    p = tmp_path / "h.db"
    QueryHistoryStore(p).record("TDD 사이클", RES, "hybrid", False)
    assert QueryHistoryStore(p).list()[0].query == "TDD 사이클"


def test_legacy_not_null_schema_is_migrated_and_keeps_rows(tmp_path):
    import sqlite3
    p = tmp_path / "legacy.db"
    with sqlite3.connect(str(p)) as conn:
        conn.execute(
            "CREATE TABLE query_history (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "created_at TEXT NOT NULL, query TEXT NOT NULL, request TEXT, "
            "search_method TEXT NOT NULL, rerank INTEGER NOT NULL, "
            "results_json TEXT NOT NULL, group_id TEXT NOT NULL, note_path TEXT, "
            "query_emb BLOB NOT NULL, request_emb BLOB)")
        conn.execute(
            "INSERT INTO query_history (created_at, query, search_method, rerank, "
            "results_json, group_id, query_emb) VALUES ('t', 'old', 'hybrid', 0, '[]', 'g', x'00')")
    store = QueryHistoryStore(p)
    store.record("new", RES, "hybrid", False)
    assert [e.query for e in store.list()] == ["new", "old"]


_LEGACY_DDL = (
    "CREATE TABLE query_history (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "created_at TEXT NOT NULL, query TEXT NOT NULL, request TEXT, "
    "search_method TEXT NOT NULL, rerank INTEGER NOT NULL, "
    "results_json TEXT NOT NULL, group_id TEXT NOT NULL, note_path TEXT, "
    "query_emb BLOB NOT NULL, request_emb BLOB)")
_LEGACY_ROW = (
    "INSERT INTO query_history (created_at, query, search_method, rerank, "
    "results_json, group_id, query_emb) VALUES ('t', 'old', 'hybrid', 0, '[]', 'g', x'00')")


def _tables(path):
    import sqlite3
    with sqlite3.connect(str(path)) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_failed_migration_rolls_back_and_leaves_legacy_table_intact(tmp_path, monkeypatch):
    import sqlite3
    import src.features.query_history as qh
    p = tmp_path / "legacy.db"
    with sqlite3.connect(str(p)) as conn:
        conn.execute(_LEGACY_DDL)
        conn.execute(_LEGACY_ROW)
    monkeypatch.setattr(qh, "_COLUMNS", qh._COLUMNS + ", no_such_column")
    with pytest.raises(sqlite3.OperationalError):
        QueryHistoryStore(p)
    monkeypatch.undo()
    assert _tables(p) == {"query_history", "sqlite_sequence"} or _tables(p) == {"query_history"}
    with sqlite3.connect(str(p)) as conn:
        assert conn.execute("SELECT query FROM query_history").fetchall() == [("old",)]
    # a later start migrates successfully
    assert [e.query for e in QueryHistoryStore(p).list()] == ["old"]


def test_startup_recovers_rows_left_in_query_history_old(tmp_path):
    import sqlite3
    p = tmp_path / "half.db"
    with sqlite3.connect(str(p)) as conn:
        conn.execute(_LEGACY_DDL.replace("query_history", "query_history_old"))
        conn.execute(_LEGACY_ROW.replace("query_history", "query_history_old"))
        conn.execute(_LEGACY_DDL.replace("NOT NULL, request_emb", ", request_emb"))
    store = QueryHistoryStore(p)
    assert [e.query for e in store.list()] == ["old"]
    assert "query_history_old" not in _tables(p)
