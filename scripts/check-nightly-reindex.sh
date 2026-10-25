#!/bin/bash
# check-nightly-reindex.sh — 01:00 야간 재색인 결과 점검 (아침 확인용)
#
# 사용법: scripts/check-nightly-reindex.sh [LOG_FILE]
#   LOG_FILE 생략 시 오늘 날짜의 가장 최근 실행 로그를 점검한다.
#
# 판정: ❌가 하나라도 있으면 exit 1. ⚠️는 참고 정보(exit 0).
#   2026-10-20~22 오보 패턴(✅ 성공인데 visd가 "already running"으로 재기동하지 않음)을
#   ❌로 판정한다.
#
# 테스트용: VIS_REINDEX_{LOG_DIR,PORT,HEALTH_URL} 로 경로·포트 교체
#   (tests/test_check_nightly_reindex.py)

set -uo pipefail
export PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

LOG_DIR="${VIS_REINDEX_LOG_DIR:-$HOME/.claude/logs/vis-reindex}"
PORT="${VIS_REINDEX_PORT:-8741}"
HEALTH_URL="${VIS_REINDEX_HEALTH_URL:-http://localhost:$PORT/health}"

fails=0
ok()   { echo "✅ $1"; }
warn() { echo "⚠️  $1"; }
bad()  { echo "❌ $1"; fails=$((fails + 1)); }

verdict() {
  echo "---"
  if (( fails > 0 )); then
    echo "판정: 실패 (❌ ${fails}건)${1:+ — 로그: $1}"
    exit 1
  fi
  echo "판정: 정상"
  exit 0
}

log="${1:-}"
if [[ -z "$log" ]]; then
  log=$(ls -1 "$LOG_DIR/$(date +%Y-%m-%d)"-*.log 2>/dev/null | sort | tail -1)
fi
if [[ -z "$log" || ! -f "$log" ]]; then
  bad "오늘($(date +%Y-%m-%d)) 실행 로그 없음: $LOG_DIR — launchd 실행 여부 확인 (launchd.err.log)"
  verdict
fi
echo "로그: $log"

# 1. 요약 상태
# "[시각] vis-nightly-reindex 시작 ..." 줄과 구분하려고 줄 끝까지 일치시킨다
summary=$(grep -m1 '^\[[^]]*\] vis-nightly-reindex$' "$log")
if [[ "$summary" == "[✅ 성공]"* ]]; then
  ok "요약: 성공"
else
  bad "요약: ${summary:-없음 (실행 중이거나 비정상 종료)}"
fi

# 2. 데몬 정지 (stop 결과가 없으면 수정 전 스크립트로 실행된 것)
daemon_line=$(grep -m1 '^데몬 *:' "$log")
daemon_state="${daemon_line#*: }"
if [[ "$daemon_line" == *"stop=ok"* ]]; then
  ok "데몬 정지: stop=ok"
elif [[ "$daemon_line" == *"stop="* ]]; then
  bad "데몬 정지 실패: $daemon_state"
else
  bad "데몬 줄에 stop 결과 없음 (수정 전 스크립트로 실행됨): ${daemon_state:-없음}"
fi

# 3. 데몬 재기동 — "already running"이면 이전 인덱스를 든 데몬이 그대로 남은 것
started_pid=$(sed -n 's/^visd started (PID: \([0-9]*\).*/\1/p' "$log" | tail -1)
if grep -q 'already running' "$log"; then
  bad "데몬 재기동 안 됨: 'visd ... already running' — 이전 데몬이 이전 인덱스로 계속 실행됨"
elif [[ -n "$started_pid" ]]; then
  ok "데몬 재기동: 새 PID $started_pid"
else
  bad "데몬 재기동 기록 없음 ('visd started' 줄 없음)"
fi

# 4. 현재 데몬
live_pid=$(lsof -nP -t -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -1)
if [[ -z "$live_pid" ]]; then
  bad "현재 데몬 미실행 (port $PORT) — visd start 필요"
elif [[ "$live_pid" == "$started_pid" ]]; then
  ok "현재 데몬: PID $live_pid (야간 기동 그대로)"
else
  warn "현재 데몬 PID $live_pid ≠ 야간 기동 PID ${started_pid:-?} — 01시 이후 재시작됨"
fi

# 5. 문서 수 (데몬은 기동 시점의 vault를 읽으므로 이후 노트 변경이 있으면 다를 수 있음)
indexed=$(sed -n 's/.*인덱싱된 문서: \([0-9,]*\)개.*/\1/p' "$log" | tail -1 | tr -d ,)
served=$(curl -sf --max-time 5 "$HEALTH_URL" 2>/dev/null | jq -r '.document_count // empty' 2>/dev/null)
if [[ -z "$indexed" || -z "$served" ]]; then
  warn "문서 수 비교 생략 (재색인=${indexed:-?}, 데몬=${served:-?})"
elif [[ "$indexed" == "$served" ]]; then
  ok "문서 수: 재색인 $indexed = 데몬 $served"
else
  warn "문서 수 차이: 재색인 $indexed, 데몬 $served — 01시 이후 노트 변경 또는 재시작"
fi

# 6. Slack 전송 (줄이 없으면 전송 결과 기록 전 스크립트로 실행된 것)
slack_line=$(grep -m1 '^Slack *:' "$log")
slack_state="${slack_line#*: }"
if [[ "$slack_state" == ok* ]]; then
  ok "Slack 전송: $slack_state"
elif [[ "$slack_state" == fail* ]]; then
  bad "Slack 전송 실패: $slack_state — slack.conf의 webhook 확인"
elif [[ "$slack_state" == skip* ]]; then
  warn "Slack 전송 안 함: $slack_state"
else
  warn "Slack 결과 줄 없음 (전송 결과 기록 전 스크립트로 실행됨)"
fi

verdict "$log"
