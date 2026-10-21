"""
Tests for daemon process lifecycle: PID file ownership and duplicate-start protection.

Regression context (2026-10-22): a duplicate `vis serve` overwrote the PID file,
failed to bind the port, and deleted the PID file on exit. The running daemon was
left without a PID file, so `visd stop` could not stop it and nightly reindex never
reloaded the in-memory index.
"""

import os
import socket
from unittest.mock import Mock

import pytest

from src import server


@pytest.fixture
def pid_file(tmp_path, monkeypatch):
    path = tmp_path / "vis-server.pid"
    monkeypatch.setattr(server, "PID_FILE", path)
    return path


@pytest.fixture
def no_signal_handlers(monkeypatch):
    # run_server installs process-wide handlers; keep pytest's own handlers intact
    monkeypatch.setattr(server.signal, "signal", Mock())


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_duplicate_start_exits_before_loading_and_keeps_existing_pid_file(
    pid_file, no_signal_handlers, monkeypatch
):
    pid_file.write_text("12345")
    create_app = Mock()
    uvicorn_run = Mock(side_effect=SystemExit(1))  # uvicorn exits like this on bind failure
    monkeypatch.setattr(server, "create_app", create_app)
    monkeypatch.setattr(server.uvicorn, "run", uvicorn_run)

    with socket.socket() as running_daemon:
        running_daemon.bind(("127.0.0.1", 0))
        running_daemon.listen()
        port = running_daemon.getsockname()[1]

        with pytest.raises(SystemExit) as exit_info:
            server.run_server(port=port)

    assert exit_info.value.code == 1
    assert pid_file.read_text() == "12345"
    create_app.assert_not_called()


def test_server_records_own_pid_while_running_and_removes_it_on_exit(
    pid_file, no_signal_handlers, monkeypatch
):
    seen_during_run = {}
    monkeypatch.setattr(server, "create_app", Mock())
    monkeypatch.setattr(
        server.uvicorn, "run",
        lambda *args, **kwargs: seen_during_run.update(pid=pid_file.read_text()),
    )

    server.run_server(port=_free_port())

    assert seen_during_run["pid"] == str(os.getpid())
    assert not pid_file.exists()


def test_remove_pid_file_keeps_file_owned_by_another_process(pid_file):
    pid_file.write_text("12345")

    server._remove_pid_file()

    assert pid_file.read_text() == "12345"
