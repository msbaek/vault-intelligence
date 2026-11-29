# vis 질의 이력(query history) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/vis` 검색을 visd에 opt-in으로 기록하고, 의미상 유사한 과거 질의와 결론 노트를 검색 전에 표시한다 (spec AC1~AC6 통과).

**Architecture:** 순수 저장소 클래스 `QueryHistoryStore`(SQLite + 주입된 encoder 함수)가 기록·목록·유사도·노트 연결을 담당한다. `server.py`는 이를 `/search?record=true`와 `/history*` endpoint로 노출하고, `VisClient`·`vis history` CLI가 조회한다. 스킬 측(claude-config repo)은 main context 선확인 + runner의 기록 검색으로 연결한다.

**Tech Stack:** Python 3, FastAPI, sqlite3(stdlib), numpy, httpx, pytest

**Spec:** `docs/superpowers/specs/2026-11-29-vis-query-history-design.md`

## Global Constraints

- `/search`의 `record` 기본값은 `false`. `record=false`이면 응답 JSON이 변경 전과 동일하다 (`history_id`는 None → `response_model_exclude_none`로 생략).
- 이력 DB: `<VIS_DATA_DIR>/cache/vis_history.db`. `embeddings.db`와 분리하며 reindex 경로에서 접근하지 않는다.
- 임베딩: 데몬의 BGE-M3 `SentenceTransformerEngine.encode_text(text) -> np.ndarray`(1024-d). 새 모델·의존성 추가 금지.
- CLI `vis search`와 `VisClient.search()`는 변경하지 않는다.
- 작업 트리의 기존 미커밋 변경(`sentence_transformer_engine.py`, `advanced_search.py`, fp16 테스트)을 stage하지 않는다. 각 commit은 해당 task 파일만 `git add`.
- 커밋 메시지는 한글 Conventional Commits, temp 파일 + `git commit -F`.

## Review Focus

1. 데몬이 초기화 중(`engine` None)일 때 `/history`, `/history/similar` 호출 → 목록은 DB만으로 응답, similar는 503. (Task 2 테스트)
2. 이력 0건에서 `similar` 호출 → 빈 배열, 예외 없음. (Task 1 테스트)
3. `request` 없이 기록된 행 → `request_emb` NULL이어도 similar가 query_emb만으로 점수 계산. (Task 1 테스트)
4. 같은 `group_id`로 3회 기록 → similar 결과에 group 1개로 묶여 나온다. (Task 1 테스트)
5. 한글 질의/경로가 DB 왕복 후 깨지지 않는다. (Task 1 테스트에 한글 값 사용)

---

### Task 1: QueryHistoryStore

**Files:**
- Create: `src/features/query_history.py`
- Test: `tests/test_query_history.py`

**Interfaces:**
- Produces:
  - `HistoryEntry` dataclass: `id:int, created_at:str, query:str, request:Optional[str], search_method:str, rerank:bool, results:List[dict], group_id:Optional[str], note_path:Optional[str]`
  - `SimilarGroup` dataclass: `group_id:str, score:float, entries:List[HistoryEntry], note_path:Optional[str]`
  - `class QueryHistoryStore(db_path: Path, encoder: Callable[[str], np.ndarray])`
    - `record(query, results, search_method, rerank, request=None, group_id=None) -> int` (`results`: `[{path,title,score,rank}]`; group_id None이면 `f"single-{id}"` 부여)
    - `list(limit=20, offset=0) -> List[HistoryEntry]` (최신순)
    - `similar(text, top_k=3, min_score=DEFAULT_MIN_SCORE) -> List[SimilarGroup]`
    - `link_note(group_id, note_path) -> int` (갱신 행 수; 0이면 호출 측이 404)
  - `DEFAULT_MIN_SCORE = 0.75` (Task 4에서 실측 보정)

- [ ] **Step 1: 실패 테스트 작성** — fake encoder: 텍스트 → 고정 dict 매핑 벡터(정규화된 3-d 벡터를 1024 대신 사용 가능).

```python
def test_record_then_list_returns_entry_with_korean_roundtrip(store): ...
    # record("TDD 사이클", [{"path":"003-RESOURCES/tdd.md","title":"TDD","score":0.9,"rank":1}], "hybrid", False, request="TDD 사이클 찾아줘")
    # list()[0].query == "TDD 사이클" and results[0]["path"] == "003-RESOURCES/tdd.md"
def test_list_is_newest_first(store): ...
def test_similar_on_empty_store_returns_empty(store): ...       # == []
def test_similar_uses_max_of_query_and_request_embedding(store): ...
    # query 벡터는 멀고 request 벡터가 가까운 행 → 반환됨
def test_similar_without_request_uses_query_only(store): ...    # request=None 행도 점수 계산
def test_similar_excludes_below_min_score(store): ...
def test_similar_groups_entries_by_group_id(store): ...         # 같은 group 3행 → SimilarGroup 1개, entries 3
def test_similar_prefers_group_with_note_on_tie(store): ...
def test_link_note_updates_all_rows_in_group(store): ...        # 반환 3, list() 모든 행 note_path 동일
def test_link_note_unknown_group_returns_zero(store): ...
def test_store_persists_across_instances(tmp_path): ...         # 새 인스턴스로 열어도 list() 유지 (AC5 근거)
```

- [ ] **Step 2: 실행해 실패 확인** — `pytest tests/test_query_history.py -v` → FAIL (ModuleNotFoundError)
- [ ] **Step 3: 구현** — 스키마는 spec §5.1 그대로(`query_emb`/`request_emb` BLOB = `np.float32.tobytes()`). similar: 전 행 로드 → 각 행 점수 = max(cos(q), cos(r)) → group별 최대 점수 → `(score, note 존재)` 내림차순 → min_score 필터 → top_k. 벡터는 저장 시 L2 정규화.
- [ ] **Step 4: 통과 확인** — `pytest tests/test_query_history.py -v` → 전부 PASS
- [ ] **Step 5: Commit** — `feat(history): vis 질의 이력 저장소 QueryHistoryStore 추가`

### Task 2: 서버 endpoint

**Files:**
- Modify: `src/server.py` (`_state`에 `"history"` 추가, init에서 생성, `/search` 파라미터, 신규 endpoint, Pydantic 모델)
- Test: `tests/test_server_history.py`

**Interfaces:**
- Consumes: Task 1 `QueryHistoryStore`, `HistoryEntry`, `SimilarGroup`
- Produces (HTTP):
  - `GET /search` 추가 파라미터 `record: bool=False, request: Optional[str]=None, group_id: Optional[str]=None`; `SearchResponse.history_id: Optional[int]=None`
  - `GET /history?limit=20&offset=0` → `{"entries":[HistoryEntryResponse]}` (임베딩 제외)
  - `GET /history/similar?query=&top_k=3&min_score=` → `{"groups":[{group_id, score, note_path, entries:[...]}]}`
  - `POST /history/groups/{group_id}/note` body `{"note_path": str}` → `{"updated": int}`; 0이면 404
- 저장소 생성: 엔진 초기화 직후 `QueryHistoryStore(Path(cache_dir)/"vis_history.db", engine.engine.encode_text)`. `/history` 목록은 엔진 없이도 동작하도록 store 생성은 엔진 성공 여부와 독립(encoder는 호출 시점에 `_state["engine"]` 조회하는 lambda).

- [ ] **Step 1: 실패 테스트 작성** — `_state["engine"]`은 Mock(`indexed=True`, `hybrid_search` 고정 결과), `_state["history"]`는 fake encoder store. `TestClient(create_app())` 사용, lifespan 초기화는 기존 `tests/test_server.py` 방식대로 patch.

```python
def test_search_with_record_true_saves_and_returns_history_id(): ...   # AC1
def test_search_without_record_response_unchanged_and_not_saved(): ... # AC2: "history_id" not in json, list 0건
def test_history_lists_recorded_query(): ...
def test_history_similar_returns_groups(): ...
def test_history_similar_503_when_engine_not_ready(): ...
def test_history_list_works_when_engine_not_ready(): ...
def test_link_note_then_history_shows_note_path(): ...                 # AC4 (API)
def test_link_note_unknown_group_404(): ...
```

- [ ] **Step 2: 실패 확인** — `pytest tests/test_server_history.py -v` → FAIL
- [ ] **Step 3: 구현** — 위 Interfaces 그대로. 기록 실패(예외)는 로그만 남기고 검색 응답은 정상 반환.
- [ ] **Step 4: 통과 + 회귀 확인** — `pytest tests/test_server_history.py tests/test_server.py -v` → PASS
- [ ] **Step 5: Commit** — `feat(server): /search 기록 옵션과 /history endpoint 추가`

### Task 3: VisClient + `vis history` CLI

**Files:**
- Modify: `src/client.py` (메서드 추가), `src/__main__.py` (subparser `history` + 분기)
- Test: `tests/test_client.py`, `tests/test_main.py` (기존 파일에 추가)

**Interfaces:**
- Consumes: Task 2 HTTP
- Produces:
  - `VisClient.list_history(limit=20, offset=0, auto_start=True) -> Dict`
  - `VisClient.similar_history(query, top_k=3, min_score=None, auto_start=True) -> Dict`
  - CLI: `vis history [--limit N] [--similar TEXT] [--top-k N] [--format text|json]`
  - text 포맷 한 줄: `YYYY-MM-DD HH:MM | <query> | <결과 수>건 | <note_path 또는 ->`; `--similar`는 group마다 점수·질의·상위 결과 3개 path·note_path.

- [ ] **Step 1: 실패 테스트** — client는 기존 `test_client.py`의 httpx mock 방식으로 URL·파라미터 검증. CLI는 `VisClient` patch 후 stdout에 질의·note_path 포함 확인(AC4 CLI), `--format json`이 `json.loads` 가능.
- [ ] **Step 2: 실패 확인** — `pytest tests/test_client.py tests/test_main.py -k history -v` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 이어서 `pytest -q` 전체 회귀
- [ ] **Step 5: Commit** — `feat(cli): vis history 명령 추가`

### Task 4: 실모델 임계값 보정 (AC3, AC5)

**Files:**
- Create: `tests/test_query_history_real_model.py` (`@pytest.mark.slow`, 모델 미존재 시 skip)
- Modify: `src/features/query_history.py` (`DEFAULT_MIN_SCORE` 값만)

- [ ] **Step 1: 테스트 작성** — 실제 `SentenceTransformerEngine.encode_text`로 store 구성.

```python
def test_paraphrase_is_found():        # record("TDD 사이클") → similar("테스트 주도 개발 리듬") 1건 이상
def test_unrelated_is_not_found():     # similar("벤츠 점화플러그") == []
```

- [ ] **Step 2: 실행 + 점수 측정** — `pytest tests/test_query_history_real_model.py -v -s -m slow`, 두 질의의 실제 점수 출력.
- [ ] **Step 3: `DEFAULT_MIN_SCORE`를 두 점수 사이 값으로 조정** (근거 점수를 commit 메시지에 기록)
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS
- [ ] **Step 5: AC5 수동 확인** — `visd restart` → `curl -X POST "http://localhost:8741/reindex?force=true"` 후 `vis history`에 기존 기록 유지. (실제 데몬 사용이므로 기록 1건을 `curl ".../search?query=AC5확인&record=true"`로 먼저 생성)
- [ ] **Step 6: Commit** — `test(history): 실모델 유사도 임계값 보정`

### Task 5: 스킬·에이전트 연결 (claude-config repo) + E2E

**Files (모두 `~/claude-config/.claude/` 아래, 커밋은 claude-config repo):**
- Modify: `skills/vis/SKILL.md` — "실행 모델"에 선확인 예외 절 추가
- Modify: `agents/vis-search-runner.md` — 입력에 `group_id`, `request` 추가; 검색은 HTTP `/search?record=true&request=&group_id=`만 사용(CLI `vis search` 금지); 보고 마지막 줄 `group_id: <id>`
- Modify: `skills/capture-research/SKILL.md` — 세션에 `group_id`가 있으면 sub-agent prompt에 전달, 노트 저장 후 `POST /history/groups/{group_id}/note` (마지막 group)

**Interfaces:**
- Consumes: Task 2 HTTP. 선확인 명령:
  `curl -s --get --data-urlencode "query=<원 요청>" "http://localhost:8741/history/similar?top_k=3"`

- [ ] **Step 1: SKILL.md 수정** — 검색 요청 절차: ① main context가 similar 1회 호출 → groups 비어 있으면 무표시, 있으면 "이전 조사: 날짜 · 질의 · 상위 문서 3개 · 결론 노트" 표시 후 AskUserQuestion(계속 검색 / 이전 결과로 충분) ② 계속이면 `uuidgen`으로 group_id 생성 후 runner 위임. voice-rules(전문 용어, 구어 동사 금지) 준수.
- [ ] **Step 2: runner·capture-research 수정**
- [ ] **Step 3: E2E (AC6)** — 새 세션에서 `/vis TDD 사이클 관련 문서 찾아줘` → 기록 확인(`vis history`) → `capture-research`로 결론 저장 → `vis history`에 note_path 표시 → `/vis 테스트 주도 개발 리듬 정리된 거 있어?` → 검색 전에 이전 조사 표시 확인.
- [ ] **Step 4: Commit (claude-config)** — `feat(vis): 검색 전 질의 이력 선확인과 결론 노트 연결`
- [ ] **Step 5: 문서** — vault-intelligence `CLAUDE.md` CLI 빠른 참조·HTTP API 표에 `vis history`, `/history*` 추가 후 commit `docs: vis history 사용법 추가`
