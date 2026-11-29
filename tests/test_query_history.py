"""Tests for QueryHistoryStore (uses a fake encoder; never loads BGE-M3)."""
import numpy as np
import pytest

from src.features.query_history import QueryHistoryStore


VECS = {
    "TDD 사이클": [1.0, 0.0, 0.0],
    "TDD 사이클 찾아줘": [1.0, 0.1, 0.0],
    "far query": [0.0, 1.0, 0.0],
    "near request": [0.0, 0.0, 1.0],
    "probe": [0.0, 0.1, 1.0],
    "orthogonal": [0.0, 1.0, 0.0],
}


def fake_encoder(text: str) -> np.ndarray:
    return np.array(VECS.get(text, [0.3, 0.3, 0.3]), dtype=np.float32)


@pytest.fixture
def store(tmp_path):
    return QueryHistoryStore(tmp_path / "sub" / "vis_history.db", fake_encoder)


RES = [{"path": "003-RESOURCES/tdd.md", "title": "TDD", "score": 0.9, "rank": 1}]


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


def test_similar_on_empty_store_returns_empty(store):
    assert store.similar("TDD 사이클") == []


def test_similar_uses_max_of_query_and_request_embedding(store):
    store.record("far query", RES, "hybrid", False, request="near request")
    groups = store.similar("probe", min_score=0.9)
    assert len(groups) == 1 and groups[0].score > 0.9


def test_similar_without_request_uses_query_only(store):
    store.record("TDD 사이클", RES, "hybrid", False)
    groups = store.similar("TDD 사이클")
    assert len(groups) == 1 and groups[0].score == pytest.approx(1.0, abs=1e-5)


def test_similar_excludes_below_min_score(store):
    store.record("orthogonal", RES, "hybrid", False)
    assert store.similar("TDD 사이클", min_score=0.5) == []


def test_similar_groups_entries_by_group_id(store):
    for q in ["TDD 사이클", "TDD 사이클 찾아줘", "far query"]:
        store.record(q, RES, "hybrid", False, group_id="g1")
    groups = store.similar("TDD 사이클", min_score=0.0)
    assert len(groups) == 1
    assert groups[0].group_id == "g1" and len(groups[0].entries) == 3


def test_similar_prefers_group_with_note_on_tie(store):
    store.record("TDD 사이클", RES, "hybrid", False, group_id="plain")
    store.record("TDD 사이클", RES, "hybrid", False, group_id="noted")
    store.link_note("noted", "001-INBOX/n.md")
    groups = store.similar("TDD 사이클")
    assert [g.group_id for g in groups] == ["noted", "plain"]
    assert groups[0].note_path == "001-INBOX/n.md"


def test_link_note_updates_all_rows_in_group(store):
    for q in ["a", "b", "c"]:
        store.record(q, [], "hybrid", False, group_id="g")
    assert store.link_note("g", "x.md") == 3
    assert {e.note_path for e in store.list()} == {"x.md"}


def test_link_note_unknown_group_returns_zero(store):
    assert store.link_note("nope", "x.md") == 0


def test_store_persists_across_instances(tmp_path):
    p = tmp_path / "h.db"
    QueryHistoryStore(p, fake_encoder).record("TDD 사이클", RES, "hybrid", False)
    assert QueryHistoryStore(p, fake_encoder).list()[0].query == "TDD 사이클"
