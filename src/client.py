#!/usr/bin/env python3
"""
HTTP thin client for Vault Intelligence System V2 daemon server.

This client communicates with the vis server running as a separate process,
automatically starting it if needed.
"""

import sys
import time
import logging
import subprocess
from typing import List, Dict, Optional

import httpx

from .constants import DEFAULT_PORT, PID_FILE

logger = logging.getLogger(__name__)


class ServerNotRunning(Exception):
    """Exception raised when server is not running and auto_start=False"""
    pass


class VisClient:
    """HTTP client for vis daemon server"""

    def __init__(self, host: str = "127.0.0.1", port: int = DEFAULT_PORT):
        """
        Initialize VisClient.

        Args:
            host: Server host
            port: Server port
        """
        self.host = host
        self.port = port
        self.base_url = f"http://{host}:{port}"

    def is_server_running(self) -> bool:
        """
        Check if server is running by calling /health endpoint.

        Returns:
            True if server is running and responsive, False otherwise
        """
        try:
            with httpx.Client(timeout=2.0) as client:
                response = client.get(f"{self.base_url}/health")
                return response.status_code == 200
        except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError):
            return False

    def _start_server(self) -> None:
        """
        Start server via visd shell script (handles logging and PID management).

        Raises:
            RuntimeError: If visd fails to start within 60 seconds
        """
        import shutil
        print("🚀 visd가 실행 중이 아닙니다. 자동으로 시작합니다...")

        visd = shutil.which("visd")
        if visd:
            try:
                result = subprocess.run([visd, "start"], capture_output=True, text=True, timeout=70)
                if result.returncode == 0:
                    print(f"✅ {result.stdout.strip()}")
                    return
                else:
                    raise RuntimeError(f"visd start failed: {result.stderr.strip() or result.stdout.strip()}")
            except subprocess.TimeoutExpired:
                raise RuntimeError("visd start timed out after 70 seconds")

        # Fallback: direct server_runner (no visd available)
        logger.info(f"visd not found, starting server directly on {self.host}:{self.port}...")
        cmd = [sys.executable, "-m", "src.server_runner", "--host", self.host, "--port", str(self.port)]
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception as e:
            raise RuntimeError(f"Failed to start server process: {e}")

        max_wait = 60
        start_time = time.time()
        while time.time() - start_time < max_wait:
            if self.is_server_running():
                return
            time.sleep(1)

        raise RuntimeError(f"Server failed to start within {max_wait} seconds")

    def _ensure_server(self) -> None:
        """
        Ensure server is running, start if needed.

        Raises:
            RuntimeError: If server fails to start
        """
        if not self.is_server_running():
            self._start_server()

    def search(
        self,
        query: str,
        top_k: int = 10,
        threshold: float = 0.0,
        search_method: str = "hybrid",
        rerank: bool = False,
        include: str = "full",
        auto_start: bool = True
    ) -> List[Dict]:
        """
        Execute search query.

        Args:
            query: Search query
            top_k: Number of results to return
            threshold: Similarity threshold
            search_method: Search method (semantic, keyword, hybrid)
            rerank: Enable reranking
            include: Response depth — 'full'(default, snippet 포함) or 'index'(path/score/title/rank만)
            auto_start: Auto-start server if not running

        Returns:
            List of search result dictionaries

        Raises:
            ServerNotRunning: If server is not running and auto_start=False
            httpx.HTTPError: If request fails
        """
        if not self.is_server_running():
            if not auto_start:
                raise ServerNotRunning("Server is not running. Start with auto_start=True or manually start the server.")
            self._ensure_server()

        # Build query parameters
        params = {
            "query": query,
            "top_k": top_k,
            "threshold": threshold,
            "search_method": search_method,
            "rerank": rerank,
            "include": include,
        }

        # Execute request
        with httpx.Client(timeout=30.0) as client:
            response = client.get(f"{self.base_url}/search", params=params)
            response.raise_for_status()
            data = response.json()
            return data.get("results", [])

    def get_document(self, path: str, auto_start: bool = True) -> Dict:
        """단일 문서 본문 fetch.

        Args:
            path: Document path (vault-relative)
            auto_start: Auto-start server if not running

        Returns:
            Document dict (path, title, content, frontmatter, tags, word_count, char_count)
        """
        if not self.is_server_running():
            if not auto_start:
                raise ServerNotRunning("Server is not running.")
            self._ensure_server()

        with httpx.Client(timeout=30.0) as client:
            response = client.get(f"{self.base_url}/document", params={"path": path})
            response.raise_for_status()
            return response.json()

    def _get_json(self, path: str, params: Dict, auto_start: bool) -> Dict:
        if not self.is_server_running():
            if not auto_start:
                raise ServerNotRunning("Server is not running.")
            self._ensure_server()

        with httpx.Client(timeout=30.0) as client:
            response = client.get(f"{self.base_url}{path}", params=params)
            response.raise_for_status()
            return response.json()

    def list_history(self, limit: int = 20, offset: int = 0, auto_start: bool = True) -> Dict:
        """Recent search history. Returns {"entries": [...]}."""
        return self._get_json("/history", {"limit": limit, "offset": offset}, auto_start)

    def similar_history(
        self,
        query: str,
        top_k: int = 3,
        min_overlap: Optional[int] = None,
        auto_start: bool = True,
    ) -> Dict:
        """Past queries similar to `query`, grouped. Returns {"groups": [...]}."""
        params: Dict = {"query": query, "top_k": top_k}
        if min_overlap is not None:
            params["min_overlap"] = min_overlap
        return self._get_json("/history/similar", params, auto_start)

    def get_documents(self, paths: List[str], auto_start: bool = True) -> Dict:
        """다중 문서 batch fetch.

        Args:
            paths: List of document paths (vault-relative)
            auto_start: Auto-start server if not running

        Returns:
            Dict with 'documents' list and 'not_found' list
        """
        if not self.is_server_running():
            if not auto_start:
                raise ServerNotRunning("Server is not running.")
            self._ensure_server()

        with httpx.Client(timeout=30.0) as client:
            response = client.post(
                f"{self.base_url}/document/batch",
                json={"paths": paths},
            )
            response.raise_for_status()
            return response.json()

    def reindex(self, force: bool = False) -> Dict:
        """
        Trigger reindexing.

        Args:
            force: Force rebuild index

        Returns:
            Reindex response dictionary

        Raises:
            httpx.HTTPError: If request fails
        """
        # Ensure server is running
        self._ensure_server()

        # Execute request
        params = {"force": force}
        with httpx.Client(timeout=300.0) as client:  # Long timeout for reindexing
            response = client.post(f"{self.base_url}/reindex", params=params)
            response.raise_for_status()
            return response.json()

    def health(self) -> Dict:
        """
        Get server health status.

        Returns:
            Health status dictionary

        Raises:
            httpx.HTTPError: If request fails
        """
        with httpx.Client(timeout=5.0) as client:
            response = client.get(f"{self.base_url}/health")
            response.raise_for_status()
            return response.json()

    @staticmethod
    def stop_server() -> None:
        """
        Stop running server by sending SIGTERM to PID from file.

        Raises:
            FileNotFoundError: If PID file doesn't exist
            ProcessLookupError: If process doesn't exist
        """
        import os
        import signal

        if not PID_FILE.exists():
            raise FileNotFoundError(f"PID file not found: {PID_FILE}")

        try:
            pid = int(PID_FILE.read_text().strip())
            logger.info(f"Stopping server process (PID: {pid})...")

            # Send SIGTERM
            os.kill(pid, signal.SIGTERM)

            # Wait for process to exit (up to 10 seconds)
            max_wait = 10
            start_time = time.time()

            while time.time() - start_time < max_wait:
                try:
                    # Check if process still exists
                    os.kill(pid, 0)
                    time.sleep(0.2)
                except ProcessLookupError:
                    logger.info("✅ Server stopped successfully")
                    return

            logger.warning("⚠️  Server did not stop gracefully, may still be running")

        except ValueError as e:
            raise ValueError(f"Invalid PID in file: {e}")
        except ProcessLookupError:
            logger.warning("Process not found, removing stale PID file")
            PID_FILE.unlink()
            raise
