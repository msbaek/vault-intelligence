"""Tests for the /search record option and /history endpoints."""
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from src.features.advanced_search import SearchResult
from src.features.query_history import QueryHistoryStore


@pytest.fixture
def env(tmp_path):
    from datetime import datetime
    from src.core.vault_processor import Document
    from src.server import create_app, _state

    doc = Document(path="/vault/a.md", title="A", content="c", tags=[],
                   frontmatter={}, word_count=1, char_count=1, file_size=1,
                   modified_at=datetime.now(), file_hash="h")
    engine = Mock()
    engine.indexed = True
    engine.documents = [doc]
    engine.hybrid_search = Mock(return_value=[
        SearchResult(document=doc, similarity_score=0.9, match_type="hybrid",
                     snippet="s", rank=1)])
    store = QueryHistoryStore(tmp_path / "h.db")

    saved = dict(_state)
    _state["engine"] = engine
    _state["history"] = store
    yield TestClient(create_app()), store, _state
    _state.clear()
    _state.update(saved)


def test_search_with_record_true_saves_and_returns_history_id(env):
    client, store, _ = env
    body = client.get("/search", params={"query": "tdd", "record": True,
                                         "request": "learn tdd"}).json()
    assert isinstance(body["history_id"], int)
    entries = store.list()
    assert len(entries) == 1
    assert entries[0].query == "tdd" and entries[0].request == "learn tdd"
    assert entries[0].results[0]["path"] == "/vault/a.md"


def test_search_without_record_response_unchanged_and_not_saved(env):
    client, store, _ = env
    body = client.get("/search", params={"query": "tdd"}).json()
    assert "history_id" not in body
    assert store.list() == []


def test_search_record_failure_does_not_break_search(env):
    client, store, state = env
    state["history"] = Mock(record=Mock(side_effect=RuntimeError("boom")))
    resp = client.get("/search", params={"query": "tdd", "record": True})
    assert resp.status_code == 200
    assert "history_id" not in resp.json()


def test_history_lists_recorded_query(env):
    client, _, _ = env
    client.get("/search", params={"query": "tdd", "record": True})
    entries = client.get("/history").json()["entries"]
    assert len(entries) == 1
    assert entries[0]["query"] == "tdd"
    assert "query_emb" not in entries[0]


def _hits(doc_paths, env_doc):
    from dataclasses import replace
    return [SearchResult(document=replace(env_doc, path=p), similarity_score=0.9,
                         match_type="hybrid", snippet="s", rank=i + 1)
            for i, p in enumerate(doc_paths)]


def _set_hits(env, paths):
    client, store, state = env
    engine = state["engine"]
    doc = engine.documents[0]
    engine.hybrid_search = Mock(return_value=_hits(paths, doc))
    return engine


def test_history_similar_returns_group_with_overlap_score(env):
    client, store, _ = env
    _set_hits(env, ["/vault/a.md", "/vault/b.md", "/vault/c.md"])
    client.get("/search", params={"query": "tdd", "record": True})
    engine = _set_hits(env, ["/vault/a.md", "/vault/b.md", "/vault/z.md"])
    engine.hybrid_search.reset_mock()
    groups = client.get("/history/similar", params={"query": "tdd 리듬"}).json()["groups"]
    assert len(groups) == 1
    assert groups[0]["entries"][0]["query"] == "tdd"
    assert groups[0]["score"] == 2
    engine.hybrid_search.assert_called_once()
    assert engine.hybrid_search.call_args.kwargs.get("top_k") == 10
    assert len(store.list()) == 1  # similar lookup does not record


def test_history_similar_excludes_below_min_overlap_and_honors_param(env):
    client, _, _ = env
    _set_hits(env, ["/vault/a.md", "/vault/b.md"])
    client.get("/search", params={"query": "tdd", "record": True})
    _set_hits(env, ["/vault/a.md", "/vault/z.md"])
    assert client.get("/history/similar", params={"query": "q"}).json()["groups"] == []
    got = client.get("/history/similar", params={"query": "q", "min_overlap": 1}).json()["groups"]
    assert len(got) == 1


def test_history_similar_503_when_engine_not_ready(env):
    client, _, state = env
    state["engine"] = None
    assert client.get("/history/similar", params={"query": "tdd"}).status_code == 503


def test_history_list_works_when_engine_not_ready(env):
    client, store, state = env
    store.record("q", [], "hybrid", False)
    state["engine"] = None
    assert len(client.get("/history").json()["entries"]) == 1


def test_link_note_then_history_shows_note_path(env):
    client, _, _ = env
    client.get("/search", params={"query": "tdd", "record": True})
    gid = client.get("/history").json()["entries"][0]["group_id"]
    resp = client.post(f"/history/groups/{gid}/note", json={"note_path": "n/x.md"})
    assert resp.json() == {"updated": 1}
    assert client.get("/history").json()["entries"][0]["note_path"] == "n/x.md"


def test_link_note_unknown_group_404(env):
    client, _, _ = env
    resp = client.post("/history/groups/nope/note", json={"note_path": "n/x.md"})
    assert resp.status_code == 404
