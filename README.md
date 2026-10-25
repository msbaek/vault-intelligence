# Vault Intelligence - Semantic Search for Obsidian

Obsidian vault를 위한 로컬 시맨틱 검색 엔진. BGE-M3 임베딩 기반으로 Dense, Sparse, Cross-encoder Reranking을 결합한 다층 하이브리드 검색을 제공합니다. 한국어 최적화 포함.

변경 이력은 [CHANGELOG](CHANGELOG.md)에서 확인할 수 있습니다.

## Quick Start

```bash
# 설치 (pipx 권장)
pipx install -e ~/git/vault-intelligence

# 그래프 시각화(vis graph / graphify)까지 쓰려면 graph extra 포함
pipx install -e '~/git/vault-intelligence[graph]'

# Python 버전을 고정하려면 (검증된 조합: 3.11)
pipx install -e '~/git/vault-intelligence[graph]' --python "$(pyenv prefix 3.11.7)/bin/python3.11"

# Vault 초기화 및 인덱싱
vis init --vault-path ~/my-vault
vis reindex

# 검색
vis search "TDD"                              # 하이브리드 검색 (기본)
vis search "TDD" --search-method semantic     # 의미적 검색
vis search "TDD" --search-method keyword      # 키워드 검색
vis search "TDD" --rerank                     # Cross-encoder 재순위화 (최고 품질)
vis search "TDD" --rerank --expand            # 재순위화 + 쿼리 확장 (최대 포괄)

# 문서 본문 fetch (progressive disclosure)
vis search "TDD" --titles-only --top-k 30  # 인덱스만, ~64% 토큰 절감
vis get "<path>"                            # 단일 문서 본문
vis get "path1.md" "path2.md"              # 다중 batch fetch

# 관련 문서 찾기
vis related "문서명.md" --top-k 10

# 자동 태깅
vis tag "문서명.md"
vis tag "폴더명/" --recursive

# MOC(Map of Content) 생성
vis generate-moc "TDD" --top-k 50

# 주제별 문서 수집
vis collect "TDD" --output collection.md

# 주제별 문서 연결 (MOC + 관련 문서 링크 삽입)
vis connect-topic "TDD" --dry-run    # 미리보기
vis connect-topic "TDD"              # 실행

# 데몬 관리 (visd) — vis search는 데몬 필수
visd start                            # 데몬 시작 (백그라운드)
visd status                           # 상태 확인
visd stop                             # 데몬 중지

# 문서 관계 그래프 시각화
vis graph "문서명.md" --top-k 10     # 인터랙티브 HTML 그래프 생성
vis graph "문서명.md" --depth 2      # 2단계 깊이 탐색 (브라우저 depth 슬라이더 포함)
vis graph "문서명.md" --depth 3 --expand-threshold 0.4  # 3단계, 확장 기준 완화
```

### 검색 옵션

```bash
# 결과 수 및 임계값 조정
vis search "TDD" --top-k 20 --threshold 0.5

# 쿼리 확장 (동의어 + HyDE)
vis search "TDD" --expand                    # 동의어 + HyDE
vis search "TDD" --expand --no-hyde          # 동의어만
vis search "TDD" --expand --no-synonyms      # HyDE만

# 중심성 점수 반영
vis search "TDD" --with-centrality

# 결과 파일로 저장
vis search "TDD" --output results.md
```

### Progressive Disclosure 검색 워크플로우 (token 절감)

대량 결과를 빠르게 훑은 뒤 관심 있는 문서만 본문을 가져오는 3-layer 패턴:

```bash
# Layer 1: 인덱스만 (path/score/title) — 토큰 ~64% 절감
vis search "TDD 리팩토링" --titles-only --top-k 30

# Layer 2: 의미적 이웃 탐색 (기존 명령)
vis related "<관심 path>" --top-k 5

# Layer 3: 본문 fetch (단일 또는 batch)
vis get "<관심 path>"
vis get "path1.md" "path2.md" "path3.md"
vis get "<path>" --format json   # 파이프라인 입력용
```

기본 `vis search` 호출은 변경 없음 — 옵션 미지정 시 snippet까지 출력된다.

### 문서 관계 그래프

![Knowledge Graph Preview](docs/graph-preview.png)

> 인터랙티브 데모: [docs/graph-demo.html](docs/graph-demo.html)을 다운로드하여 브라우저에서 열면 노드 드래그, 줌, depth 슬라이더를 직접 사용할 수 있습니다.

```bash
# 기준 문서의 관계를 인터랙티브 HTML 그래프로 시각화
vis graph "문서명.md"                              # 기본 (top-k 10, depth 1)
vis graph "문서명.md" --top-k 20                   # 관련 문서 20개
vis graph "문서명.md" --threshold 0.5              # 유사도 0.5 이상만
vis graph "문서명.md" --no-open -o /tmp/graph.html # 브라우저 안 열고 경로 지정

# Multi-depth 탐색 (2-3단계 관계 시각화)
vis graph "문서명.md" --depth 2                    # 2단계 깊이 탐색
vis graph "문서명.md" --depth 3                    # 3단계 깊이 탐색
vis graph "문서명.md" --depth 2 --expand-threshold 0.4  # 확장 기준 완화 (더 많은 노드)
vis graph "문서명.md" --depth 3 --expand-threshold 0.6  # 확장 기준 강화 (핵심 노드만)
```

- **노드**: 중심 문서(gold) + 관련 문서(폴더별 색상), depth가 깊을수록 작게 표시
- **엣지**: wikilink(녹색 실선), semantic(주황 점선), both(보라 실선)
- **depth 슬라이더**: multi-depth 그래프에서 브라우저 내 슬라이더로 depth별 노드 필터링
- **score 기반 확장**: parent score에 비례한 top-k 자동 조절, `--expand-threshold`로 확장 기준 설정
- Obsidian 다크 테마 스타일, 물리 시뮬레이션 레이아웃

### 개념 그래프 (graphify) 시각화

`vis graph`(위)가 **문서 사이의 관계**(임베딩 유사도·wikilink)를 보여준다면, 이쪽은
graphify 가 LLM 으로 추출한 **개념 노드와 개념 사이의 관계**(graph.json)를 Obsidian
graph view 처럼 보여준다. 두 그래프는 서로 다르다(문서 단위 vs 개념 단위).

**전제**: graphify 로 corpus 를 분석해 `graph.json` 이 있어야 한다
(예: `cache/graph/ddd/graph.json`). 이 파일은 networkx node_link 포맷이며 개념
노드 + EXTRACTED/INFERRED 관계 엣지를 담는다.

```bash
# graph.json → 인터랙티브 HTML (외부 의존성 0, 완전 self-contained·오프라인)
python3 scripts/graphify_view.py cache/graph/ddd/graph.json

# 생성과 동시에 브라우저로 열기
python3 scripts/graphify_view.py cache/graph/ddd/graph.json --open

# 출력 경로·제목 지정
python3 scripts/graphify_view.py cache/graph/ddd/graph.json \
    -o /tmp/ddd-concepts.html -t "DDD 개념 그래프"
```

- 출력은 기본적으로 graph.json 과 같은 폴더의 `graph-view.html`
- **노드**: 개념(색=graphify 클러스터, 크기=연결 수), **엣지**: 실선=EXTRACTED(명시
  추출) / 점선=INFERRED(추론, confidence≥0.8)
- **조작**: 노드 드래그=이동·고정, 배경 드래그=패닝, 휠=줌, 노드 호버=이웃 강조,
  우상단 검색=개념 필터, 노드 클릭=상세(source_file·클러스터·이웃 목록)
- 외부 CDN·라이브러리 없이 단일 HTML 에 데이터까지 임베드 → 오프라인에서 그대로 열림
- 어떤 graphify `graph.json` 에도 동작 — corpus 를 확장하면 그 graph.json 만 넘기면 된다

### 데몬 (visd)

`vis search`는 visd 데몬이 필요합니다. BGE-M3 모델과 인덱스를 메모리에 상주시켜 **0.1-0.5초** 응답.

```bash
# 데몬 관리
visd start                            # 백그라운드 시작
visd status                           # 상태 확인 (PID, 문서 수, 인덱스)
visd stop                             # 중지
visd restart                          # 재시작
visd logs 30                          # 최근 로그 30줄

# 데몬 실행 후 검색
vis search "TDD" --rerank             # HTTP API로 즉시 응답

# HTTP API 직접 호출
curl -s "http://localhost:8741/search?query=TDD&rerank=true"
curl -s "http://localhost:8741/search?query=TDD&include=index&top_k=30"   # titles-only
curl "http://localhost:8741/document?path=문서경로.md"                     # 단일 문서 fetch
curl http://localhost:8741/health
```

### 분석 도구

```bash
# 지식 공백 분석
vis analyze-gaps --top-k 20

# 태그 분석
vis list-tags

# 연결 상태 확인
vis connect-status

# 고립 태그 정리
vis clean-tags --dry-run
vis clean-tags

# 인덱스 관리
vis reindex                    # 증분 재인덱싱
vis reindex --force            # 강제 전체 재인덱싱
```

## 자동 재색인 (launchd)

`scripts/vis-nightly-reindex.sh`를 launchd에 등록하면 매일 자동으로 재색인합니다.
**요일에 따라 모드가 갈립니다** — 평일은 증분, 일요일은 `--force` 전체 재구축입니다.

| 요일 | 실행 명령 | 실측 소요 |
|---|---|---|
| 월~토 | `vis reindex` (증분, 캐시 기반) | 수 분 |
| 일 | `vis reindex --force` (전체 재구축) | 최장 5시간 |

스크립트가 자동으로 처리하는 것:

- **데몬 정지 후 재색인** — visd와 동시 실행 시 BGE-M3 모델이 이중 로딩돼 OOM이 발생한 이력이 있어, `visd stop` → reindex → `visd restart` 순으로 돕니다. `visd stop`이 실패하면(데몬이 15초 안에 종료되지 않음) reindex를 건너뛰고 실패로 보고합니다. 재색인 뒤 `start`가 아니라 `restart`를 호출하므로, 재색인 도중 스킬이 데몬을 자동 기동했더라도 새 인덱스를 다시 읽습니다.
- **중복 실행 방지** — `mkdir` 기반 원자적 lock. 이전 실행이 비정상 종료돼 lock이 남으면 6시간(`VIS_REINDEX_LOCK_STALE_SEC`) 경과 시 stale로 간주하고 정리합니다.
- **결과 알림** — terminal-notifier(없으면 osascript) + Slack.
- **실패 알림** — exit 1을 반환하고 Things에 리마인더가 설정된 todo("vis 야간 재색인 실패 확인")를 추가합니다. 리마인더는 09시 전이면 당일 09:00, 이후면 10분 뒤입니다.

### 등록

```bash
mkdir -p ~/.claude/logs/vis-reindex
cat > ~/Library/LaunchAgents/com.msbaek.vis-reindex.plist <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.msbaek.vis-reindex</string>
    <key>ProgramArguments</key>
    <array><string>$HOME/git/vault-intelligence/scripts/vis-nightly-reindex.sh</string></array>
    <key>StartCalendarInterval</key>
    <dict><key>Hour</key><integer>1</integer><key>Minute</key><integer>0</integer></dict>
    <key>RunAtLoad</key><false/>
    <key>StandardOutPath</key><string>$HOME/.claude/logs/vis-reindex/launchd.out.log</string>
    <key>StandardErrorPath</key><string>$HOME/.claude/logs/vis-reindex/launchd.err.log</string>
</dict>
</plist>
PLIST

launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.msbaek.vis-reindex.plist
```

`bootstrap`은 GUI 로그인 세션에서 실행해야 합니다. SSH 접속만으로는 실패합니다.

01:00에 맥이 잠들어 있으면 launchd가 깨어난 뒤 실행합니다(cron과의 차이). 정시 실행을 보장하려면
`sudo pmset repeat wakeorpoweron MTWRFSU 00:55:00`으로 웨이크를 예약하세요.

### 검증과 로그

```bash
# 스케줄을 기다리지 않고 즉시 실행
launchctl kickstart -p gui/$(id -u)/com.msbaek.vis-reindex

# 모드를 강제해서 테스트 (요일 판별 무시)
VIS_REINDEX_MODE=incremental scripts/vis-nightly-reindex.sh --dry-run
```

| 경로 | 내용 |
|---|---|
| `~/.claude/logs/vis-reindex/latest.txt` | 마지막 실행 요약 (모드·소요·문서수·종료코드) |
| `~/.claude/logs/vis-reindex/<타임스탬프>.log` | 실행별 상세 로그 |
| `~/.claude/logs/vis-reindex/launchd.err.log` | launchd 레벨 오류 (스크립트가 아예 못 뜬 경우) |

### Slack 알림 (선택)

`~/.config/vis-reindex/slack.conf`가 있으면 실행 결과를 Slack에 보냅니다. **git에 커밋하지 마세요** (`chmod 600` 권장).

전송 결과는 실행 로그와 `latest.txt`의 `Slack   :` 줄에 남습니다 — `ok (http=200)`, `fail (http=…)`,
`skip (…)`. `scripts/check-nightly-reindex.sh`는 `fail`을 ❌, `skip`을 ⚠️로 판정하므로 Slack을 직접 열어 볼 필요가 없습니다.

```bash
# webhook 방식 (권장)
SLACK_WEBHOOK_URL="https://hooks.slack.com/services/..."

# 또는 bot token 방식
SLACK_BOT_TOKEN="xoxb-..."
SLACK_CHANNEL="#channel-or-UID"
```

## Architecture

![img.png](attachments/search-pipeline.png)

### Module Structure

![img.png](attachments/module-diagram.png)

## 시스템 요구사항

- Python 3.11+
- 8GB+ RAM (대용량 vault의 경우)
- Apple Silicon (M1/M2) 권장 또는 CUDA GPU
- 1GB+ 디스크 (모델 캐시)

## 문서

- [5분 빠른 시작](docs/QUICK_START.md) — 설치부터 첫 검색까지
- [사용자 가이드](docs/USER_GUIDE.md) — 전체 기능 매뉴얼
- [실전 예제](docs/EXAMPLES.md) — 상황별 활용 사례
- [문제 해결](docs/TROUBLESHOOTING.md) — FAQ 및 디버깅
- [개발자 가이드](CLAUDE.md) — CLI 참조, API, 아키텍처 상세
- [기여 가이드](CONTRIBUTING.md) — PR 프로세스, 코딩 표준
- [변경 이력](CHANGELOG.md) — 버전별 변경사항

## License

[PolyForm Noncommercial License 1.0.0](LICENSE) — 비영리 목적 자유 사용, 영리 목적 별도 문의.
