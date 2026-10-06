"""build_index must not re-encode documents whose embeddings are already cached.

Regression for the nightly incremental reindex taking 4-10 hours (2026-10-06):
build_index called engine.fit_documents(), which encodes every document without
consulting the SQLite cache, and then discarded the result outside sampling mode.
"""
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from src.features.advanced_search import AdvancedSearchEngine

DIM = 4
BODY = "word " * 30  # above VaultProcessor min_word_count


@pytest.fixture
def vault(tmp_path):
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    for name in ("a.md", "b.md", "c.md"):
        (vault_dir / name).write_text(f"# {name}\n\n{BODY}{name}\n", encoding="utf-8")
    return vault_dir


@pytest.fixture
def fake_engine():
    engine = MagicMock()
    engine.model_name = "fake-model"
    engine.embedding_dimension = DIM
    engine.encode_text.side_effect = lambda text: np.full(DIM, 0.5, dtype=np.float32)
    engine.encode_texts.side_effect = lambda texts: np.full((len(texts), DIM), 0.5, dtype=np.float32)
    engine.dense_embeddings = np.full((3, DIM), 0.5, dtype=np.float32)
    return engine


@pytest.fixture
def search_engine(vault, tmp_path, fake_engine):
    with patch("src.features.advanced_search.SentenceTransformerEngine", return_value=fake_engine):
        return AdvancedSearchEngine(str(vault), str(tmp_path / "cache"), {})


def test_first_build_encodes_each_document_once(search_engine, fake_engine):
    assert search_engine.build_index() is True

    fake_engine.fit_documents.assert_not_called()
    assert fake_engine.encode_text.call_count == 3
    assert search_engine.embeddings.shape == (3, DIM)


def test_rebuild_with_warm_cache_encodes_nothing(search_engine, fake_engine):
    search_engine.build_index()
    fake_engine.reset_mock()

    assert search_engine.build_index() is True

    fake_engine.fit_documents.assert_not_called()
    fake_engine.encode_text.assert_not_called()
    fake_engine.encode_texts.assert_not_called()
    assert search_engine.embeddings.shape == (3, DIM)


def test_rebuild_encodes_only_the_changed_document(search_engine, fake_engine, vault):
    search_engine.build_index()
    fake_engine.reset_mock()
    (vault / "b.md").write_text(f"# b.md\n\n{BODY}changed\n", encoding="utf-8")

    assert search_engine.build_index() is True

    fake_engine.fit_documents.assert_not_called()
    assert fake_engine.encode_text.call_count == 1


def test_force_rebuild_encodes_each_document_exactly_once(search_engine, fake_engine):
    search_engine.build_index()
    fake_engine.reset_mock()

    assert search_engine.build_index(force_rebuild=True) is True

    fake_engine.fit_documents.assert_not_called()
    assert fake_engine.encode_text.call_count == 3


def test_sampling_mode_still_fits_the_engine(search_engine, fake_engine):
    assert search_engine.build_index(sample_size=1) is True

    fake_engine.fit_documents.assert_called_once()
    assert search_engine.is_sampled is True
