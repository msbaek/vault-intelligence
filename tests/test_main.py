#!/usr/bin/env python3
"""Tests for CLI argument parsing."""
import pytest
import sys
from unittest.mock import patch


def test_search_titles_only_flag():
    """--titles-only 플래그 파싱."""
    from src.__main__ import _build_parser
    parser = _build_parser()
    args = parser.parse_args(["search", "한글 쿼리", "--titles-only"])
    assert args.titles_only is True
    assert args.full_content is False


def test_search_full_content_flag():
    """--full-content 플래그 파싱."""
    from src.__main__ import _build_parser
    parser = _build_parser()
    args = parser.parse_args(["search", "x", "--full-content"])
    assert args.full_content is True
    assert args.titles_only is False


def test_search_default_no_flags():
    """기본값: 두 플래그 모두 False."""
    from src.__main__ import _build_parser
    parser = _build_parser()
    args = parser.parse_args(["search", "x"])
    assert args.titles_only is False
    assert args.full_content is False


def test_search_titles_and_full_mutually_exclusive():
    """--titles-only와 --full-content는 동시 사용 불가."""
    from src.__main__ import _build_parser
    parser = _build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["search", "x", "--titles-only", "--full-content"])


def test_get_subcommand_single_path():
    """vis get 단일 path 파싱."""
    from src.__main__ import _build_parser
    parser = _build_parser()
    args = parser.parse_args(["get", "한글-문서.md"])
    assert args.command == "get"
    assert args.paths == ["한글-문서.md"]
    assert args.format == "markdown"


def test_get_subcommand_multiple_paths():
    """vis get 다중 path + --format json 파싱."""
    from src.__main__ import _build_parser
    parser = _build_parser()
    args = parser.parse_args(["get", "a.md", "b.md", "한글.md", "--format", "json"])
    assert args.paths == ["a.md", "b.md", "한글.md"]
    assert args.format == "json"


def test_get_subcommand_default_format():
    """기본 format은 markdown."""
    from src.__main__ import _build_parser
    parser = _build_parser()
    args = parser.parse_args(["get", "x.md"])
    assert args.format == "markdown"


# --- vis stop 핸들러: 서버 미실행 상태를 stack trace 없이 처리 ---

def test_handle_stop_when_no_pid_file_prints_friendly_message(capsys):
    """vis stop: PID 파일이 없으면(서버 미실행) stack trace 없이 친절히 안내."""
    from src.__main__ import _handle_stop
    with patch("src.client.VisClient.stop_server",
               side_effect=FileNotFoundError("PID file not found")):
        _handle_stop()  # 예외가 전파되면 안 됨
    out = capsys.readouterr().out
    assert "실행 중이 아닙니다" in out


def test_handle_stop_when_process_already_gone(capsys):
    """vis stop: stale PID(ProcessLookupError)도 친절히 처리."""
    from src.__main__ import _handle_stop
    with patch("src.client.VisClient.stop_server",
               side_effect=ProcessLookupError()):
        _handle_stop()
    out = capsys.readouterr().out
    assert "stale PID" in out


def test_handle_stop_when_pid_corrupt(capsys):
    """vis stop: 손상된 PID 파일(ValueError)도 친절히 처리."""
    from src.__main__ import _handle_stop
    with patch("src.client.VisClient.stop_server",
               side_effect=ValueError("Invalid PID in file")):
        _handle_stop()
    out = capsys.readouterr().out
    assert "손상" in out


def test_handle_stop_success_calls_stop_server():
    """vis stop: 정상 종료 시 stop_server를 호출하고 예외가 없어야 함."""
    from src.__main__ import _handle_stop
    with patch("src.client.VisClient.stop_server") as mock_stop:
        _handle_stop()
        mock_stop.assert_called_once()


# --- vis history ---

_ENTRY = {
    "id": 1, "created_at": "2026-11-29T10:05:33", "query": "TDD 질의",
    "request": {}, "search_method": "hybrid", "rerank": False,
    "results": [{"path": "a.md", "title": "A", "score": 0.9, "rank": 1}] * 2,
    "group_id": "g1", "note_path": "notes/tdd.md",
}
_GROUP = {
    "group_id": "g1", "score": 2.0, "note_path": "notes/tdd.md",
    "entries": [dict(_ENTRY, results=[
        {"path": f"r{i}.md", "title": "t", "score": 0.5, "rank": i} for i in range(1, 6)
    ])],
}


def _run_cli(argv, capsys, fake_client):
    from src.__main__ import main
    with patch.object(sys, "argv", ["vis"] + argv), \
            patch("src.client.VisClient", return_value=fake_client):
        main()
    return capsys.readouterr().out


def test_history_parser_defaults():
    from src.__main__ import _build_parser
    args = _build_parser().parse_args(["history"])
    assert (args.command, args.limit, args.similar, args.top_k, args.format) == ("history", 20, None, 3, "text")
    assert args.min_overlap is None


def test_history_text_line_has_query_count_and_note(capsys):
    from unittest.mock import MagicMock
    fake = MagicMock()
    fake.list_history.return_value = {"entries": [_ENTRY]}
    out = _run_cli(["history", "--limit", "5"], capsys, fake)
    fake.list_history.assert_called_once_with(limit=5)
    assert "2026-11-29 10:05 | TDD 질의 | 2건 | notes/tdd.md" in out


def test_history_text_dash_when_no_note(capsys):
    from unittest.mock import MagicMock
    fake = MagicMock()
    fake.list_history.return_value = {"entries": [dict(_ENTRY, note_path=None)]}
    out = _run_cli(["history"], capsys, fake)
    assert out.strip().endswith("| 2건 | -")


def test_history_similar_text_shows_score_query_top3_and_note(capsys):
    from unittest.mock import MagicMock
    fake = MagicMock()
    fake.similar_history.return_value = {"groups": [_GROUP]}
    out = _run_cli(["history", "--similar", "TDD", "--top-k", "2"], capsys, fake)
    fake.similar_history.assert_called_once_with("TDD", top_k=2, min_overlap=None)
    assert out.startswith("[2] ") and "2.0" not in out and "TDD 질의" in out and "notes/tdd.md" in out
    assert "r1.md" in out and "r3.md" in out and "r4.md" not in out


def test_history_json_format_is_parseable(capsys):
    import json
    from unittest.mock import MagicMock
    fake = MagicMock()
    fake.list_history.return_value = {"entries": [_ENTRY]}
    out = _run_cli(["history", "--format", "json"], capsys, fake)
    assert json.loads(out)["entries"][0]["query"] == "TDD 질의"
