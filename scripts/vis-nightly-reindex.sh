#!/bin/bash
# vis-nightly-reindex.sh — 야간 자동 증분/전체 재인덱싱 (launchd에서 매일 01:00 실행)
#
# 동작:
#   - 평일: `vis reindex`      (증분, 캐시 기반)
#   - 일요일: `vis reindex --force` (전체 재구축)
#   - `visd stop` → reindex → `visd restart` 로 데몬 인메모리 인덱스 갱신
#   - `visd stop` 실패 시 reindex 건너뜀 (데몬과 모델 이중 로딩 → OOM 방지)
#   - 실행 결과를 로그 + terminal-notifier + Slack으로 보고
#   - 실패 시 exit 1 + Things 알람 todo (09시 전이면 당일 09:00 리마인더)
#
# 옵션(테스트용):
#   VIS_REINDEX_MODE=full|incremental   요일 판별 대신 모드 강제
#   --dry-run (또는 VIS_REINDEX_DRYRUN=1) reindex/restart 생략, 알림·요약만 검증
#   VIS_REINDEX_{VIS,VISD,NOTIFIER,OPEN,HEALTH_URL,HEALTH_WAIT_SEC,LOG_DIR,SLACK_CONF}
#                                       명령·경로 교체 (tests/test_nightly_reindex.py)
#
# launchd는 최소 PATH로 실행되므로 절대경로 + 명시적 PATH 사용.

set -uo pipefail

# --- 실행 파일 경로 (launchd 환경 대비) ---
export PATH="/Users/msbaek/.local/bin:/Users/msbaek/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# VIS_REINDEX_* overrides exist for tests (tests/test_nightly_reindex.py) so they never
# touch the real daemon, reindex, Slack, or Things.
VIS="${VIS_REINDEX_VIS:-/Users/msbaek/.local/bin/vis}"
VISD="${VIS_REINDEX_VISD:-/Users/msbaek/bin/visd}"
NOTIFIER="${VIS_REINDEX_NOTIFIER:-/opt/homebrew/bin/terminal-notifier}"
OPEN="${VIS_REINDEX_OPEN:-/usr/bin/open}"
CAFFEINATE="/usr/bin/caffeinate"
HEALTH_URL="${VIS_REINDEX_HEALTH_URL:-http://localhost:8741/health}"
HEALTH_WAIT_SEC="${VIS_REINDEX_HEALTH_WAIT_SEC:-30}"

LOG_DIR="${VIS_REINDEX_LOG_DIR:-$HOME/.claude/logs/vis-reindex}"
LATEST="$LOG_DIR/latest.txt"
LOCK_DIR="$LOG_DIR/.lock"
mkdir -p "$LOG_DIR"

# Slack 자격증명 (git 미추적, 머신 로컬, chmod 600). 없으면 Slack 알림 skip.
#   SLACK_WEBHOOK_URL="https://hooks.slack.com/services/..."   (권장, 채널 게시)
#   또는 SLACK_BOT_TOKEN="xoxb-..." + SLACK_CHANNEL="U0..또는 #채널"  (DM/채널)
SLACK_CONF="${VIS_REINDEX_SLACK_CONF:-$HOME/.config/vis-reindex/slack.conf}"

ts() { date '+%Y-%m-%d %H:%M:%S'; }
STAMP="$(date '+%Y-%m-%d-%H%M')"
RUN_LOG="$LOG_DIR/$STAMP.log"

# --- dry-run 판별 ---
DRYRUN="${VIS_REINDEX_DRYRUN:-0}"
[[ "${1:-}" == "--dry-run" ]] && DRYRUN=1

# --- 모드 판별: 일요일(u=7) => 전체, 그 외 => 증분 ---
mode="${VIS_REINDEX_MODE:-}"
if [[ -z "$mode" ]]; then
  if [[ "$(date +%u)" == "7" ]]; then mode="full"; else mode="incremental"; fi
fi
if [[ "$mode" == "full" ]]; then FORCE_FLAG="--force"; else FORCE_FLAG=""; fi

# --- 알림 (terminal-notifier 우선, osascript fallback) ---
notify() {  # $1=title $2=message $3=sound(optional)
  local title="$1" msg="$2" sound="${3:-}"
  if [[ -x "$NOTIFIER" ]]; then
    if [[ -n "$sound" ]]; then
      "$NOTIFIER" -title "$title" -message "$msg" -sound "$sound" -group vis-reindex >/dev/null 2>&1
    else
      "$NOTIFIER" -title "$title" -message "$msg" -group vis-reindex >/dev/null 2>&1
    fi
  else
    /usr/bin/osascript -e "display notification \"$msg\" with title \"$title\"" >/dev/null 2>&1
  fi
}

# --- Slack 전송 (webhook 우선, 없으면 bot token) ---
# 결과는 SLACK_RESULT에 남긴다 (ok/fail/skip) — 요약 뒤 "Slack   :" 줄로 기록,
# check-nightly-reindex.sh가 아침에 판정
SLACK_RESULT="skip (slack.conf 없음)"
notify_slack() {  # $1=제목줄 $2=본문(요약)
  [[ -f "$SLACK_CONF" ]] || return 0
  # shellcheck disable=SC1090
  source "$SLACK_CONF"
  local text code resp
  text="$1"$'\n'"\`\`\`"$'\n'"$2"$'\n'"\`\`\`"
  if [[ -n "${SLACK_WEBHOOK_URL:-}" ]]; then
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -X POST \
      -H 'Content-type: application/json' \
      --data "$(jq -n --arg t "$text" '{text:$t}')" \
      "$SLACK_WEBHOOK_URL" 2>/dev/null)
    if [[ "$code" == 200 ]]; then SLACK_RESULT="ok (http=$code)"; else SLACK_RESULT="fail (http=$code)"; fi
  elif [[ -n "${SLACK_BOT_TOKEN:-}" && -n "${SLACK_CHANNEL:-}" ]]; then
    # chat.postMessage returns HTTP 200 with {"ok":false,"error":...} on API errors
    resp=$(curl -s -w $'\n%{http_code}' --max-time 10 -X POST https://slack.com/api/chat.postMessage \
      -H "Authorization: Bearer ${SLACK_BOT_TOKEN}" \
      -H 'Content-type: application/json; charset=utf-8' \
      --data "$(jq -n --arg c "$SLACK_CHANNEL" --arg t "$text" '{channel:$c,text:$t}')" \
      2>/dev/null)
    code="${resp##*$'\n'}"
    if [[ "$code" == 200 ]] && jq -e '.ok' <<<"${resp%$'\n'*}" >/dev/null 2>&1; then
      SLACK_RESULT="ok (http=$code)"
    else
      SLACK_RESULT="fail (http=$code, error=$(jq -r '.error // "?"' <<<"${resp%$'\n'*}" 2>/dev/null))"
    fi
  else
    SLACK_RESULT="skip (slack.conf에 자격증명 없음)"
  fi
}

# --- Things 알람 todo (실패를 아침에 놓치지 않도록) ---
# 리마인더: 09시 전이면 오늘 09:00, 이후면 10분 뒤. things:///add는 auth-token 불필요.
notify_things() {  # $1=제목 $2=메모
  local when
  if (( 10#$(date +%H) < 9 )); then
    when="$(date +%Y-%m-%d)@09:00"
  else
    when="$(date -v+10M +%Y-%m-%d@%H:%M)"
  fi
  local url
  url="things:///add?title=$(jq -rn --arg v "$1" '$v|@uri')&notes=$(jq -rn --arg v "$2" '$v|@uri')&when=$(jq -rn --arg v "$when" '$v|@uri')"
  "$OPEN" -g "$url" >/dev/null 2>&1
}

# --- 중복 실행 방지 lock (mkdir는 원자적) ---
# stale lock 대비: 이전 실행이 SIGKILL 등으로 죽으면 EXIT trap이 못 돌아 lock이 안 지워짐.
# → lock 안의 시작 시각이 STALE_SEC(기본 6시간, 실측 최장 full 실행 5.1h + 여유)보다 오래되면 stale로 간주하고 정리 후 진행.
STALE_SEC="${VIS_REINDEX_LOCK_STALE_SEC:-21600}"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  lock_started=$(cat "$LOCK_DIR/started_at" 2>/dev/null || echo 0)
  lock_age=$(( $(date +%s) - lock_started ))
  if [[ "$lock_started" -gt 0 && "$lock_age" -gt "$STALE_SEC" ]]; then
    echo "[$(ts)] stale lock 감지 (${lock_age}s 경과, 임계값 ${STALE_SEC}s) — 정리 후 진행." | tee -a "$RUN_LOG"
    notify_slack "*vis reindex ⚠️ stale lock 정리*" "이전 실행이 비정상 종료된 것으로 보여 lock을 정리하고 진행합니다. (경과 ${lock_age}s)"
    rm -rf "$LOCK_DIR"
    if ! mkdir "$LOCK_DIR" 2>/dev/null; then
      echo "[$(ts)] stale lock 정리 후에도 획득 실패 — 이번 실행 건너뜀." | tee -a "$RUN_LOG"
      notify "vis reindex ⏭️ 건너뜀" "stale lock 정리 후에도 다른 인덱싱이 실행 중이라 건너뜁니다."
      notify_slack "*vis reindex ⏭️ 건너뜀*" "stale lock 정리 후에도 다른 인덱싱이 실행 중이라 건너뜁니다."
      exit 0
    fi
  else
    echo "[$(ts)] 다른 인덱싱이 실행 중 (lock: $LOCK_DIR, 경과 ${lock_age}s) — 이번 실행 건너뜀." | tee -a "$RUN_LOG"
    notify "vis reindex ⏭️ 건너뜀" "다른 인덱싱이 실행 중이라 건너뜁니다."
    notify_slack "*vis reindex ⏭️ 건너뜀*" "다른 인덱싱이 실행 중이라 건너뜁니다. (경과 ${lock_age}s)"
    exit 0
  fi
fi
date +%s > "$LOCK_DIR/started_at"
trap 'rmdir "$LOCK_DIR" 2>/dev/null || rm -rf "$LOCK_DIR" 2>/dev/null' EXIT

# --- 작업 디렉토리 고정 (launchd는 cwd=/ 로 실행 → vis의 상대경로 models/·cache/ 대비) ---
REPO_DIR="/Users/msbaek/git/vault-intelligence"
if ! cd "$REPO_DIR"; then
  echo "[$(ts)] ❌ repo 디렉토리 접근 불가: $REPO_DIR" | tee -a "$RUN_LOG"
  notify "vis reindex ⚠️ 실패" "repo 디렉토리 접근 불가: $REPO_DIR" "Basso"
  notify_slack "*vis reindex ⚠️ 실패*" "repo 디렉토리 접근 불가: $REPO_DIR"
  exit 1
fi

START=$(date +%s)
{
  echo "=================================================="
  echo "[$(ts)] vis-nightly-reindex 시작 (mode=$mode, dry_run=$DRYRUN)"
  echo "=================================================="
} | tee -a "$RUN_LOG"

# --- 1. 데몬 정지 (reindex와 동시 실행 시 BGE-M3 모델/인덱스 이중 로딩으로 OOM 발생 이력 있음) ---
stop_ok="skip"
if [[ "$DRYRUN" != "1" ]]; then
  echo "[$(ts)] visd stop (reindex 중 메모리 이중 사용 방지)..." >> "$RUN_LOG"
  if "$VISD" stop >> "$RUN_LOG" 2>&1; then stop_ok="ok"; else stop_ok="fail"; fi
fi

# --- 2. reindex (데몬이 정지되지 않았으면 OOM 방지를 위해 건너뜀) ---
rc=0
if [[ "$DRYRUN" == "1" ]]; then
  echo "[$(ts)] (dry-run) vis reindex $FORCE_FLAG 생략" | tee -a "$RUN_LOG"
elif [[ "$stop_ok" == "fail" ]]; then
  echo "[$(ts)] ❌ visd stop 실패 — 데몬이 실행 중이므로 reindex 건너뜀" | tee -a "$RUN_LOG"
  rc=1
else
  echo "[$(ts)] vis reindex $FORCE_FLAG 실행..." >> "$RUN_LOG"
  # Hold a sleep assertion for the lifetime of reindex. launchd starts this job during a
  # DarkWake; without the assertion the Mac returns to sleep within seconds and reindex only
  # advances in short DarkWake windows (2026-10-06: 6h21m wall clock for ~15min of CPU time).
  # -i: prevent idle sleep, -s: prevent system sleep while on AC power.
  "$CAFFEINATE" -i -s "$VIS" reindex $FORCE_FLAG >> "$RUN_LOG" 2>&1
  rc=$?
  echo "[$(ts)] reindex 종료코드: $rc" >> "$RUN_LOG"
fi

# --- 3. 데몬 재시작 (reindex 성공/실패 무관 — 1단계에서 정지시켰으므로 항상 복구) ---
# start가 아니라 restart: reindex 도중 스킬이 데몬을 자동 기동했으면 그 데몬은
# 갱신 전 인덱스를 들고 있으므로 다시 띄운다. 데몬이 없으면 restart = start.
restart_ok="skip"
if [[ "$DRYRUN" != "1" && "$stop_ok" == "ok" ]]; then
  echo "[$(ts)] visd restart..." >> "$RUN_LOG"
  if "$VISD" restart >> "$RUN_LOG" 2>&1; then restart_ok="ok"; else restart_ok="fail"; fi
  # 인덱싱 완료(indexed=true) 대기 (기본 최대 30s)
  for _ in $(seq 1 "$HEALTH_WAIT_SEC"); do
    h=$(curl -sf "$HEALTH_URL" 2>/dev/null)
    [[ -n "$h" && "$(echo "$h" | jq -r '.indexed // false' 2>/dev/null)" == "true" ]] && break
    sleep 1
  done
fi

# --- 3. 통계 수집 ---
docs="?"; indexed="?"
health=$(curl -sf "$HEALTH_URL" 2>/dev/null)
if [[ -n "$health" ]]; then
  docs=$(echo "$health" | jq -r '.document_count // "?"' 2>/dev/null)
  indexed=$(echo "$health" | jq -r '.indexed // "?"' 2>/dev/null)
fi

END=$(date +%s); DUR=$((END - START))

# --- 4. 요약 + 알림 ---
failed=0
if [[ $rc -ne 0 || "$stop_ok" == "fail" || "$restart_ok" == "fail" ]]; then failed=1; fi
if [[ $failed -eq 0 ]]; then
  status="✅ 성공"; sound=""
else
  status="⚠️ 실패"; sound="Basso"
fi
mode_ko=$([ "$mode" = full ] && echo "전체(--force)" || echo "증분")

summary=$(cat <<EOF
[$status] vis-nightly-reindex
시각    : $(ts)
모드    : $mode ($mode_ko)$([ "$DRYRUN" = 1 ] && echo "  [dry-run]")
소요    : ${DUR}s
문서수  : $docs (indexed=$indexed)
데몬    : stop=$stop_ok restart=$restart_ok
reindex exit: $rc
로그    : $RUN_LOG
EOF
)
echo "$summary" | tee "$LATEST" >> "$RUN_LOG"
echo "$summary"

msg="모드=$mode_ko · 문서=$docs · ${DUR}s · 데몬 stop=$stop_ok restart=$restart_ok"
notify "vis reindex $status" "$msg" "$sound"
notify_slack "*vis reindex $status* ($mode_ko)" "$summary"
slack_line="Slack   : $SLACK_RESULT"
echo "$slack_line" | tee -a "$LATEST" >> "$RUN_LOG"
echo "$slack_line"
if [[ $failed -eq 1 ]]; then
  notify_things "vis 야간 재색인 실패 확인 ($(date +%Y-%m-%d))" "$summary"
  exit 1
fi

exit 0
