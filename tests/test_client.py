#!/usr/bin/env python3
"""
Tests for VisClient - HTTP client for vis daemon server.
"""

import signal
from unittest.mock import Mock, patch, MagicMock

import pytest
import httpx

from src.client import VisClient, ServerNotRunning


class TestVisClient:
    """Test cases for VisClient"""

    def test_init(self):
        """Test client initialization"""
        client = VisClient()
        assert client.host == "127.0.0.1"
        assert client.port == 8741
        assert client.base_url == "http://127.0.0.1:8741"

    def test_init_custom_port(self):
        """Test client initialization with custom port"""
        client = VisClient(port=9000)
        assert client.port == 9000
        assert client.base_url == "http://127.0.0.1:9000"

    def test_is_server_running_returns_false_when_no_server(self):
        """Test is_server_running returns False when no server is running"""
        # Use an unlikely port to ensure no server is running
        client = VisClient(port=59999)
        assert client.is_server_running() is False

    @patch('httpx.Client')
    def test_is_server_running_returns_true_when_server_responds(self, mock_client_class):
        """Test is_server_running returns True when server responds"""
        # Mock successful response
        mock_response = Mock()
        mock_response.status_code = 200

        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_response
        mock_client_class.return_value = mock_client

        client = VisClient()
        assert client.is_server_running() is True

    @patch('httpx.Client')
    def test_is_server_running_handles_connection_error(self, mock_client_class):
        """Test is_server_running handles connection errors gracefully"""
        # Mock connection error
        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.side_effect = httpx.ConnectError("Connection refused")
        mock_client_class.return_value = mock_client

        client = VisClient()
        assert client.is_server_running() is False

    @patch('httpx.Client')
    def test_is_server_running_handles_timeout(self, mock_client_class):
        """Test is_server_running handles timeout gracefully"""
        # Mock timeout
        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.side_effect = httpx.TimeoutException("Timeout")
        mock_client_class.return_value = mock_client

        client = VisClient()
        assert client.is_server_running() is False

    def test_search_raises_server_not_running_when_auto_start_false(self):
        """Test search raises ServerNotRunning when auto_start=False and no server"""
        client = VisClient(port=59999)  # Use unlikely port

        with pytest.raises(ServerNotRunning) as exc_info:
            client.search("test query", auto_start=False)

        assert "Server is not running" in str(exc_info.value)

    @patch('httpx.Client')
    def test_search_delegates_to_server(self, mock_client_class):
        """Test search delegates to server correctly"""
        # Mock server running check
        client = VisClient()

        # Mock successful search response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "results": [
                {
                    "path": "/vault/note1.md",
                    "score": 0.95,
                    "title": "Test Note",
                    "snippet": "Test content",
                    "rank": 1,
                    "match_type": "semantic"
                }
            ],
            "query": "test query",
            "search_method": "hybrid",
            "total": 1
        }

        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_response
        mock_client_class.return_value = mock_client

        # Mock is_server_running to return True
        with patch.object(client, 'is_server_running', return_value=True):
            results = client.search(
                query="test query",
                top_k=5,
                threshold=0.5,
                search_method="hybrid",
                rerank=True,
                auto_start=False
            )

        # Verify results
        assert len(results) == 1
        assert results[0]["path"] == "/vault/note1.md"
        assert results[0]["score"] == 0.95

        # Verify request was made with correct parameters
        mock_client.__enter__.return_value.get.assert_called_once()
        call_args = mock_client.__enter__.return_value.get.call_args
        assert call_args[0][0].endswith("/search")
        assert call_args[1]["params"]["query"] == "test query"
        assert call_args[1]["params"]["top_k"] == 5
        assert call_args[1]["params"]["threshold"] == 0.5
        assert call_args[1]["params"]["search_method"] == "hybrid"
        assert call_args[1]["params"]["rerank"] is True

    @patch('httpx.Client')
    def test_reindex_delegates_to_server(self, mock_client_class):
        """Test reindex delegates to server correctly"""
        client = VisClient()

        # Mock successful reindex response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "document_count": 100,
            "message": "Successfully reindexed 100 documents"
        }

        mock_client = MagicMock()
        mock_client.__enter__.return_value.post.return_value = mock_response
        mock_client_class.return_value = mock_client

        # Mock is_server_running and _ensure_server
        with patch.object(client, 'is_server_running', return_value=True):
            with patch.object(client, '_ensure_server'):
                result = client.reindex(force=True)

        # Verify result
        assert result["document_count"] == 100
        assert "Successfully reindexed" in result["message"]

        # Verify request was made with correct parameters
        mock_client.__enter__.return_value.post.assert_called_once()
        call_args = mock_client.__enter__.return_value.post.call_args
        assert call_args[0][0].endswith("/reindex")
        assert call_args[1]["params"]["force"] is True

    @patch('httpx.Client')
    def test_health_returns_status(self, mock_client_class):
        """Test health returns server status"""
        client = VisClient()

        # Mock successful health response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "status": "ok",
            "indexed": True,
            "document_count": 100
        }

        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_response
        mock_client_class.return_value = mock_client

        result = client.health()

        # Verify result
        assert result["status"] == "ok"
        assert result["indexed"] is True
        assert result["document_count"] == 100

    @patch('os.kill')
    @patch('pathlib.Path.exists')
    @patch('pathlib.Path.read_text')
    def test_stop_server_reads_pid_and_sends_sigterm(self, mock_read_text, mock_exists, mock_kill):
        """Test stop_server reads PID and sends SIGTERM"""
        # Mock PID file exists with PID 12345
        mock_exists.return_value = True
        mock_read_text.return_value = "12345"

        # Mock process not found after first SIGTERM (immediate success)
        mock_kill.side_effect = [None, ProcessLookupError()]

        VisClient.stop_server()

        # Verify SIGTERM was sent to correct PID
        assert mock_kill.call_count >= 1
        first_call = mock_kill.call_args_list[0]
        assert first_call[0][0] == 12345
        assert first_call[0][1] == signal.SIGTERM

    @patch('pathlib.Path.exists')
    def test_stop_server_raises_when_no_pid_file(self, mock_exists):
        """Test stop_server raises FileNotFoundError when PID file doesn't exist"""
        mock_exists.return_value = False

        with pytest.raises(FileNotFoundError):
            VisClient.stop_server()

    @patch('os.kill')
    @patch('pathlib.Path.unlink')
    @patch('pathlib.Path.exists')
    @patch('pathlib.Path.read_text')
    def test_stop_server_raises_when_process_not_found(self, mock_read_text, mock_exists, mock_unlink, mock_kill):
        """Test stop_server handles process not found"""
        mock_exists.return_value = True
        mock_read_text.return_value = "99999"
        mock_kill.side_effect = ProcessLookupError()

        with pytest.raises(ProcessLookupError):
            VisClient.stop_server()

        # Verify PID file was attempted to be removed
        mock_unlink.assert_called_once()

    @patch('pathlib.Path.exists')
    @patch('pathlib.Path.read_text')
    def test_stop_server_raises_when_invalid_pid(self, mock_read_text, mock_exists):
        """Test stop_server raises ValueError when PID is invalid"""
        mock_exists.return_value = True
        mock_read_text.return_value = "not_a_number"

        with pytest.raises(ValueError):
            VisClient.stop_server()


    @patch('httpx.Client')
    def test_search_passes_include_param(self, mock_client_class):
        """client.search(include='index')는 server에 include=index를 전달한다."""
        client = VisClient()

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "results": [{"path": "x.md", "score": 0.9, "title": "x", "rank": 1}],
            "query": "테스트",
            "search_method": "hybrid",
            "total": 1,
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_response
        mock_client_class.return_value = mock_client

        with patch.object(client, 'is_server_running', return_value=True):
            results = client.search(query="테스트", include="index", auto_start=False)

        call_args = mock_client.__enter__.return_value.get.call_args
        params = call_args[1].get("params", call_args[0][1] if len(call_args[0]) > 1 else {})
        assert params.get("include") == "index"
        assert results[0]["path"] == "x.md"

    @patch('httpx.Client')
    def test_search_default_include_is_full(self, mock_client_class):
        """include 미지정 시 params에 include='full' 전달."""
        client = VisClient()

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "results": [],
            "query": "test",
            "search_method": "hybrid",
            "total": 0,
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_response
        mock_client_class.return_value = mock_client

        with patch.object(client, 'is_server_running', return_value=True):
            client.search(query="test", auto_start=False)

        call_args = mock_client.__enter__.return_value.get.call_args
        params = call_args[1].get("params", call_args[0][1] if len(call_args[0]) > 1 else {})
        assert params.get("include") == "full"


    @patch('httpx.Client')
    def test_get_document_returns_content(self, mock_client_class):
        """get_document(path)는 단일 문서 본문을 반환."""
        client = VisClient()

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "path": "한글-문서.md",
            "title": "한글 문서",
            "content": "본문 내용",
            "frontmatter": {"tags": ["한글"]},
            "tags": ["한글"],
            "word_count": 5,
            "char_count": 20,
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_response
        mock_client_class.return_value = mock_client

        with patch.object(client, 'is_server_running', return_value=True):
            doc = client.get_document("한글-문서.md")

        call_args = mock_client.__enter__.return_value.get.call_args
        assert call_args[0][0].endswith("/document")
        assert call_args[1]["params"]["path"] == "한글-문서.md"
        assert doc["content"] == "본문 내용"
        assert doc["path"] == "한글-문서.md"

    @patch('httpx.Client')
    def test_get_documents_batch(self, mock_client_class):
        """get_documents(paths)는 batch fetch."""
        client = VisClient()

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "documents": [
                {"path": "a.md", "title": "A", "content": "...", "frontmatter": {}, "tags": [], "word_count": 1, "char_count": 3},
                {"path": "b.md", "title": "B", "content": "...", "frontmatter": {}, "tags": [], "word_count": 1, "char_count": 3},
            ],
            "not_found": ["missing.md"],
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value.post.return_value = mock_response
        mock_client_class.return_value = mock_client

        with patch.object(client, 'is_server_running', return_value=True):
            result = client.get_documents(["a.md", "b.md", "missing.md"])

        call_args = mock_client.__enter__.return_value.post.call_args
        assert call_args[0][0].endswith("/document/batch")
        assert result["not_found"] == ["missing.md"]
        assert len(result["documents"]) == 2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestHistoryClient:
    """list_history / similar_history call the /history endpoints."""

    def _mock(self, mock_client_class, payload):
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = payload
        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_response
        mock_client_class.return_value = mock_client
        return mock_client

    @patch('httpx.Client')
    def test_list_history_passes_limit_and_offset(self, mock_client_class):
        mock_client = self._mock(mock_client_class, {"entries": []})
        client = VisClient()
        with patch.object(client, 'is_server_running', return_value=True):
            data = client.list_history(limit=5, offset=10)
        args = mock_client.__enter__.return_value.get.call_args
        assert args[0][0].endswith("/history")
        assert args[1]["params"] == {"limit": 5, "offset": 10}
        assert data == {"entries": []}

    @patch('httpx.Client')
    def test_similar_history_omits_min_overlap_when_none(self, mock_client_class):
        mock_client = self._mock(mock_client_class, {"groups": []})
        client = VisClient()
        with patch.object(client, 'is_server_running', return_value=True):
            client.similar_history("한글 질의", top_k=2)
        args = mock_client.__enter__.return_value.get.call_args
        assert args[0][0].endswith("/history/similar")
        assert args[1]["params"] == {"query": "한글 질의", "top_k": 2}

    @patch('httpx.Client')
    def test_similar_history_passes_min_overlap(self, mock_client_class):
        mock_client = self._mock(mock_client_class, {"groups": []})
        client = VisClient()
        with patch.object(client, 'is_server_running', return_value=True):
            client.similar_history("q", min_overlap=3)
        params = mock_client.__enter__.return_value.get.call_args[1]["params"]
        assert params["min_overlap"] == 3

    def test_list_history_raises_when_server_down_and_no_auto_start(self):
        client = VisClient()
        with patch.object(client, 'is_server_running', return_value=False):
            with pytest.raises(ServerNotRunning):
                client.list_history(auto_start=False)
