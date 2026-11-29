"""Calibration of DEFAULT_MIN_SCORE against the real BGE-M3 encoder."""
import pytest

from src.features.query_history import DEFAULT_MIN_SCORE, QueryHistoryStore

pytestmark = pytest.mark.slow

RECORDED = "TDD 사이클"
PARAPHRASE = "테스트 주도 개발 리듬"
UNRELATED = "벤츠 점화플러그"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    try:
        from src.core.sentence_transformer_engine import AdvancedEmbeddingEngine
        engine = AdvancedEmbeddingEngine(cache_dir=str(tmp_path_factory.mktemp("cache")))
    except Exception as e:  # model missing / offline / import failure
        pytest.skip(f"BGE-M3 model unavailable: {e}")
    db = tmp_path_factory.mktemp("hist") / "history.db"
    s = QueryHistoryStore(db, engine.encode_text)
    s.record(RECORDED, results=[], search_method="hybrid", rerank=False)
    return s


def _score(store, text):
    groups = store.similar(text, min_score=-1.0)
    return groups[0].score if groups else None


def test_paraphrase_is_found(store):
    print(f"\n[calibration] paraphrase score={_score(store, PARAPHRASE):.4f} "
          f"threshold={DEFAULT_MIN_SCORE}")
    assert len(store.similar(PARAPHRASE)) >= 1


def test_unrelated_is_not_found(store):
    print(f"\n[calibration] unrelated score={_score(store, UNRELATED):.4f} "
          f"threshold={DEFAULT_MIN_SCORE}")
    assert store.similar(UNRELATED) == []
