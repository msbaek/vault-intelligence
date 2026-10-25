"""
Tests for scripts/check-nightly-reindex.sh — the morning check of the 01:00 reindex run.

The checker must catch the 2026-10-20~22 false positive: the summary said "✅ 성공 /
restart=ok" while `visd start` only printed "already running" and the daemon kept
serving a stale index.
"""

import json
import os
import socket
import subprocess
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check-nightly-reindex.sh"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def fake_daemon():
    """Health endpoint served by this test process, so the port owner PID is os.getpid()."""

    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"status": "ok", "indexed": True, "document_count": 4731}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()


@pytest.fixture
def run_check(tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()

    def run(log_text, port=None):
        if log_text is not None:
            (log_dir / f"{date.today():%Y-%m-%d}-0100.log").write_text(log_text)
        port = port or _free_port()
        env = {
            **os.environ,
            "VIS_REINDEX_LOG_DIR": str(log_dir),
            "VIS_REINDEX_PORT": str(port),
            "VIS_REINDEX_HEALTH_URL": f"http://127.0.0.1:{port}/health",
        }
        return subprocess.run(
            ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30
        )

    return run


def _log(stop_line, restart_lines, summary_status, daemon_line):
    return f"""[2026-10-23 01:00:04] vis-nightly-reindex 시작 (mode=incremental, dry_run=0)
[2026-10-23 01:00:04] visd stop (reindex 중 메모리 이중 사용 방지)...
{stop_line}
  - 인덱싱된 문서: 4,731개
[2026-10-23 01:01:30] reindex 종료코드: 0
{restart_lines}
[{summary_status}] vis-nightly-reindex
문서수  : 4731 (indexed=true)
{daemon_line}
reindex exit: 0
"""


def test_restarted_daemon_still_serving_passes(run_check, fake_daemon):
    log = _log(
        "visd stopped (PID: 14760)",
        f"[2026-10-23 01:01:30] visd restart...\nvisd started (PID: {os.getpid()}, docs: 0)",
        "✅ 성공",
        "데몬    : stop=ok restart=ok",
    )

    result = run_check(log, port=fake_daemon)

    assert result.returncode == 0, result.stdout
    assert "❌" not in result.stdout


def test_already_running_false_positive_fails(run_check):
    # Exact shape of the 2026-10-22 01:00 log before the fix
    log = _log(
        "No running server found",
        "[2026-10-22 01:01:34] visd start...\nvisd already running (PID: ?)",
        "✅ 성공",
        "데몬    : restart=ok",
    )

    result = run_check(log)

    assert result.returncode == 1
    assert "already running" in result.stdout


def test_stop_failure_fails(run_check):
    log = _log(
        "ERROR: port 8741 still in use 15s after stopping PID 14760",
        "[2026-10-23 01:00:20] ❌ visd stop 실패 — 데몬이 실행 중이므로 reindex 건너뜀",
        "⚠️ 실패",
        "데몬    : stop=fail restart=skip",
    )

    result = run_check(log)

    assert result.returncode == 1
    assert "stop=fail" in result.stdout


def test_missing_log_for_today_fails(run_check):
    result = run_check(None)

    assert result.returncode == 1
    assert "로그" in result.stdout


def _ok_log(slack_line):
    log = _log(
        "visd stopped (PID: 14760)",
        f"[2026-10-23 01:01:30] visd restart...\nvisd started (PID: {os.getpid()}, docs: 0)",
        "✅ 성공",
        "데몬    : stop=ok restart=ok",
    )
    return log + (slack_line + "\n" if slack_line else "")


def test_slack_delivered_passes(run_check, fake_daemon):
    result = run_check(_ok_log("Slack   : ok (http=200)"), port=fake_daemon)

    assert result.returncode == 0, result.stdout
    assert "✅ Slack 전송: ok (http=200)" in result.stdout


def test_slack_delivery_failure_fails(run_check, fake_daemon):
    result = run_check(_ok_log("Slack   : fail (http=404)"), port=fake_daemon)

    assert result.returncode == 1
    assert "http=404" in result.stdout


def test_slack_skip_or_missing_line_only_warns(run_check, fake_daemon):
    for slack_line in ("Slack   : skip (slack.conf 없음)", None):
        result = run_check(_ok_log(slack_line), port=fake_daemon)

        assert result.returncode == 0, result.stdout
        assert "⚠️  Slack" in result.stdout
