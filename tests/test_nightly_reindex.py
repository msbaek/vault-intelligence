"""
Tests for scripts/vis-nightly-reindex.sh failure handling.

The script runs against stub visd/vis/notifier/open commands (VIS_REINDEX_* overrides),
so the real daemon, reindex, Slack, and Things are never touched.

Regression context (2026-10-22): `visd stop` could not stop the daemon, the script ignored
that, ran reindex next to the live daemon, and reported success while the daemon kept
serving a two-day-old index.
"""

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "vis-nightly-reindex.sh"


def _write_stub(path: Path, body: str) -> Path:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)
    return path


@pytest.fixture
def run_nightly(tmp_path):
    """Run the nightly script with stubs; visd exit codes are set per subcommand."""
    calls = tmp_path / "calls.log"

    def run(stop_rc: int = 0, restart_rc: int = 0, reindex_rc: int = 0):
        visd = _write_stub(
            tmp_path / "visd",
            f'echo "visd $*" >> "{calls}"\n'
            f'case "$1" in\n'
            f'  stop) exit {stop_rc} ;;\n'
            f'  restart) exit {restart_rc} ;;\n'
            f'  *) exit 0 ;;\n'
            f'esac\n',
        )
        vis = _write_stub(tmp_path / "vis", f'echo "vis $*" >> "{calls}"\nexit {reindex_rc}\n')
        opener = _write_stub(tmp_path / "open", f'echo "open $*" >> "{calls}"\n')
        notifier = _write_stub(tmp_path / "notifier", "exit 0\n")

        env = {
            **os.environ,
            "VIS_REINDEX_MODE": "incremental",
            "VIS_REINDEX_VISD": str(visd),
            "VIS_REINDEX_VIS": str(vis),
            "VIS_REINDEX_OPEN": str(opener),
            "VIS_REINDEX_NOTIFIER": str(notifier),
            "VIS_REINDEX_HEALTH_URL": "http://127.0.0.1:9/health",  # nothing listens here
            "VIS_REINDEX_HEALTH_WAIT_SEC": "1",
            "VIS_REINDEX_LOG_DIR": str(tmp_path / "logs"),
            "VIS_REINDEX_SLACK_CONF": str(tmp_path / "no-slack.conf"),
        }
        result = subprocess.run(
            ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60
        )
        lines = calls.read_text().splitlines() if calls.exists() else []
        return result, lines

    return run


def _things_todos(calls):
    """Parse things:///add URLs passed to the open stub."""
    todos = []
    for line in calls:
        match = re.search(r"things:///add\?\S+", line)
        if match:
            query = parse_qs(urlparse(match.group(0)).query)
            todos.append({key: values[0] for key, values in query.items()})
    return todos


def test_stop_failure_skips_reindex_and_reports_failure(run_nightly):
    result, calls = run_nightly(stop_rc=1)

    assert result.returncode != 0
    assert "실패" in result.stdout
    assert not any(line.startswith("vis reindex") for line in calls)
    assert not any(line.startswith("visd restart") or line == "visd start" for line in calls)


def test_reindex_is_followed_by_restart_so_daemon_loads_new_index(run_nightly):
    result, calls = run_nightly()

    assert result.returncode == 0
    assert "성공" in result.stdout
    visd_calls = [line for line in calls if line.startswith("visd")]
    assert visd_calls == ["visd stop", "visd restart"]
    assert _things_todos(calls) == []


def test_failure_creates_things_todo_with_reminder(run_nightly):
    result, calls = run_nightly(restart_rc=1)

    assert result.returncode != 0
    todos = _things_todos(calls)
    assert len(todos) == 1
    assert "vis" in todos[0]["title"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}@\d{2}:\d{2}", todos[0]["when"])
    assert "로그" in todos[0]["notes"]
