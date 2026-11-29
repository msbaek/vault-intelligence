# vis 질의 이력(query history) 설계

- 작성일: 2026-11-29
- 상태: 승인됨 (2026-11-29)

## 1. 의도(why)

사용자는 `/vis`로 조사한 내용을 기억하지 못해 같은 조사를 반복 요청한다.
`/vis` 질의·결과·결론을 축적하고, 새 요청 전에 과거 결과를 먼저 보여 주어 반복 조사를 줄인다.

## 2. 목표 / 비목표 / 반목표

**목표**
- G1. `/vis`에서 실행한 모든 검색 질의와 결과 문서 목록을 자동으로 기록한다.
- G2. 세션에서 결론을 종합해 노트로 저장하면(`capture-research`), 그 노트 경로를 해당 질의 기록에 연결한다.
- G3. `/vis` 실행 전에 의미상 비슷한 과거 질의를 탐지해 먼저 표시하고, 사용자가 계속 진행할지 선택한다.
- G4. `vis history` CLI로 과거 질의를 시간순으로 훑어보거나 유사 질의를 검색한다.

**비목표**
- 이력 삭제·보존 기간 관리(retention). 1인 사용 규모에서는 불필요하다.
- 자동 호출(Related Notes 주입, 요약 에이전트, backlink, vis-orchestra scout)의 기록.
- CLI `vis search` 직접 실행의 기록(사용자 결정). `VisClient`·`__main__.py`의 search 경로는 변경하지 않는다.
- 결론 자동 생성. 결론 노트는 사용자가 `capture-research`로 저장할 때만 존재한다.

**반목표(anti-goal)**
- 자동 호출 기록이 섞여 사용자 질의를 찾기 어려워지는 것.
- 선확인 단계 때문에 `/vis`가 체감상 느려지는 것. 유사 이력이 없으면 아무것도 표시하지 않는다.
- 이력이 vault 문서가 되어 검색 인덱스를 오염시키는 것.

## 3. 제약

- 기존 `/search` 호출자 15곳(`/vis` 포함)의 동작과 응답 스키마를 변경하지 않는다.
- 기록은 opt-in이다. `/search`의 `record` 파라미터 기본값은 `false`이다.
- 질의 임베딩은 데몬에 이미 로드된 BGE-M3(`encode_text`)를 사용한다. 새 모델·의존성을 추가하지 않는다.
- 이력 저장소는 `embeddings.db`와 분리한다(`cache/vis_history.db`). 재색인(`reindex --force`)이 이력을 지우지 않아야 한다.
- TDD: 각 동작은 실패하는 테스트(`tests/test_history_*.py`, `tests/test_server.py`)부터 작성한다.

## 4. 접근 방식(Approaches)

| 방식 | 내용 | 판정 |
|---|---|---|
| **A. visd 서버 SQLite + 임베딩 유사도** | 서버가 이력을 저장하고, BGE-M3 질의 임베딩의 cosine 유사도로 유사 질의를 탐지한다 | **채택(사용자 선택)** |
| B. 스킬 측 JSONL | 서버를 변경하지 않고 키워드로 매칭한다 | 기각: 표현이 다른 재질의("TDD 사이클" ↔ "테스트 주도 개발 리듬")를 찾지 못한다 |
| C. 이력을 vault 노트로 저장 | vis search 자체로 탐지한다 | 기각: 반목표(검색 인덱스 오염)에 해당한다 |

## 5. 설계(사용자 결정 사항)

- 저장 대상: 질의 + 결과 목록(자동 기록) + 결론 노트 링크(있을 때). — 사용자 결정
- 조회: `/vis` 자동 선확인 + 직접 조회 명령, 두 가지 모두 제공한다. — 사용자 결정
- 구현 위치: visd 서버(방식 A). — 사용자 결정

### 5.1 데이터 모델 (`cache/vis_history.db`)

```
query_history
  id            INTEGER PK
  created_at    TEXT (ISO-8601, local time)
  query         TEXT        -- vis에 전달한 검색어
  request       TEXT NULL   -- 사용자의 원래 자연어 요청 (스킬이 전달)
  search_method TEXT
  rerank        INTEGER
  results_json  TEXT        -- [{path, title, score, rank}] 상위 top_k
  group_id      TEXT        -- /vis 요청 1건 단위 (한 요청의 여러 검색을 묶음)
  note_path     TEXT NULL   -- 결론 노트 (vault 상대경로, group 단위로 동일 값)
  query_emb     BLOB        -- float32 1024-d, query 임베딩
  request_emb   BLOB NULL   -- float32 1024-d, request 임베딩
```

### 5.2 HTTP API

| 엔드포인트 | 동작 |
|---|---|
| `GET /search?...&record=true&request=...&group_id=...` | 기존 검색 + 이력 1건 저장. 응답에 `history_id`(Optional) 필드를 추가한다. `record=false`이면 응답이 기존과 동일하다 |
| `GET /history?limit=20&offset=0` | 최근순 목록 (임베딩 제외) |
| `GET /history/similar?query=...&top_k=3&min_score=<기본값>` | 입력 텍스트 임베딩과 각 행의 max(cos(query_emb), cos(request_emb))로 점수를 계산하고, group 단위로 묶어 상위 group을 반환한다. 결론 노트가 있는 group을 동점에서 우선한다 |
| `POST /history/groups/{group_id}/note` body `{note_path}` | 결론 노트를 group의 모든 행에 연결한다. 없는 group은 404를 반환한다 |

### 5.3 CLI

```
vis history                      # 최근 20건: 날짜 | 질의 | 결과 수 | 결론 노트
vis history --limit 50
vis history --similar "TDD 사이클" # 유사 과거 질의 + 상위 결과 문서 + 결론 노트
vis history --format json
```

### 5.4 스킬·에이전트 변경 (claude-config repo)

1. `vis` SKILL.md: 검색 요청이면 다음 순서로 실행한다.
   1. **main context**가 `GET /history/similar?query=<원 요청>`을 1회 호출한다(sub-agent는 사용자에게 질문할 수 없으므로 "main context 직접 실행 금지" 규칙의 예외로 명시한다). 결과가 있으면 "이전 조사: 날짜 · 질의 · 상위 문서 3개 · 결론 노트"를 표시하고 계속할지 묻는다. 결과가 없으면 아무것도 표시하지 않는다.
   2. 진행하면 main context가 `group_id`(uuid4)를 생성해 `vis-search-runner`에 전달한다. runner는 모든 검색을 CLI가 아니라 HTTP `/search?record=true&request=<원 요청>&group_id=<id>`로 실행하고, 보고 끝에 `group_id`를 출력한다.
2. `capture-research`: main context가 같은 세션의 `group_id`를 sub-agent prompt에 명시적으로 전달한다. 노트 저장 후 `POST /history/groups/{group_id}/note`를 호출한다. group이 여러 개면 마지막 group에 연결한다.
3. 직접 훑어보기용 스킬 진입점은 `/vis history` 하위 명령으로 둔다(별도 스킬을 만들지 않는다).

## 6. 승인 조건(acceptance criteria)

- AC1. `/search?record=true` 호출 후 `/history`에 해당 질의·결과 목록이 나타난다.
- AC2. `record`를 생략한 `/search` 응답은 변경 전과 동일하고 이력이 저장되지 않는다.
- AC3. "TDD 사이클"을 기록한 뒤 `/history/similar?query=테스트 주도 개발 리듬`이 그 기록을 반환한다(의미 유사도). 무관한 질의("벤츠 점화플러그")는 반환하지 않는다.
- AC4. `POST /history/groups/{group_id}/note` 후 `/history`와 `vis history` 출력에 결론 노트 경로가 표시된다.
- AC5. `reindex --force` 후에도 이력이 유지된다.
- AC6. `/vis`로 이미 조사한 주제를 다르게 표현해 다시 요청하면, 검색 전에 이전 결과가 표시된다(수동 E2E).

## 7. 설계자 결정 (builder check 후, 사용자 확인 대상)

- 선확인은 main context에서 실행한다(위 5.4-1-1).
- 유사도는 query·request 임베딩 중 큰 값을 사용한다(AC3은 query 간, AC6은 자연어 요청 간 비교를 검증).
- 결론 노트는 `group_id` 단위로 연결한다.
- 기록은 `/vis` 경로만 대상으로 한다. `/search`에는 expand 파라미터가 없으므로, 기록 대상 검색에서 `--expand`는 지원하지 않는다(기존 동작과 동일).

## 8. 빌더 재량

- 유사도 기본 임계값(`min_score`). AC3를 만족하는 값을 실측으로 정한다.
- 유사도 계산 방식(전 레코드 메모리 로드 후 numpy cosine). 수천 건 규모라 인덱스 구조가 필요하지 않다.
- `results_json`에 저장할 개수(요청한 top_k 그대로).
- 모듈 위치(`src/features/query_history.py` 제안).


## 9. 변경 이력

### 2026-11-29: 유사 판정 기준을 임베딩 유사도에서 검색 결과 겹침으로 교체 (사용자 결정)

- 근거(실측, BGE-M3): 짧은 질의 간 cosine 유사도가 주제를 구분하지 못한다. 관련 "테스트 주도 개발 리듬" 0.444, 무관 "Spring 트랜잭션 전파" 0.434. 자연어 요청 문장끼리는 무관 요청도 0.641이다.
- 검색 결과 상위 10개 겹침: 관련 2~3/10, 무관 0/10.
- 새 판정: `/history/similar?query=`는 서버 내부에서 hybrid 검색(top_k=10, 기록 안 함)을 실행하고, 각 group의 결과 path 합집합과의 겹침 개수를 계산한다. 겹침 ≥ `min_overlap`(기본 2)인 group을 겹침 내림차순(동점이면 결론 노트 보유 우선)으로 top_k 반환한다. 응답 group의 `score`는 겹침 개수다.
- 임베딩 계산·저장을 제거한다(`encoder` 의존 제거). 기존 `query_emb`/`request_emb` 컬럼은 남기되 NULL로 저장한다. `query_emb`가 NOT NULL로 생성된 기존 DB는 시작 시 테이블을 재생성한다(NOT NULL → nullable, 기존 행 보존). 재생성은 `BEGIN IMMEDIATE` 단일 트랜잭션이며 실패하면 ROLLBACK으로 원본 테이블을 유지한다. 이전 비원자적 재생성으로 `query_history_old`에 남은 행은 시작 시 `query_history`로 병합하고 삭제한다.
- AC3 대체: "TDD 사이클"(top_k=10 기록) 후 "테스트 주도 개발 리듬"은 반환, "Spring 트랜잭션 전파"와 "벤츠 점화플러그"는 반환하지 않는다.
