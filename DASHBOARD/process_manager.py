from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_PATH = PROJECT_ROOT / "RUNTIME" / "litellm.log"


class LiteLLMProcessManager:
    def __init__(self, config_path: Path, host: str, port: int, workers: int) -> None:
        self._config_path = config_path
        self._host = host
        self._port = port
        self._workers = workers
        self._process: subprocess.Popen | None = None

    def start(self) -> None:
        executable = shutil.which("litellm")
        if executable is None:
            raise RuntimeError("litellm executable is not installed")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PROJECT_ROOT) + os.pathsep + str(PROJECT_ROOT / "RUNTIME")
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = open(LOG_PATH, "a", encoding="utf-8")
        self._process = subprocess.Popen(
            [
                executable,
                "--config", str(self._config_path),
                "--host", self._host,
                "--port", str(self._port),
                "--num_workers", str(self._workers),
            ],
            env=env,
            stdout=log_file,
            stderr=log_file,
        )
        # Wait briefly for LiteLLM to start accepting connections
        self._wait_ready()

    def _wait_ready(self, timeout: int = 30) -> None:
        import urllib.request
        import urllib.error
        master_key = os.environ.get("LITELLM_MASTER_KEY", "")
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._process and self._process.poll() is not None:
                raise RuntimeError(f"LiteLLM process exited with code {self._process.returncode}")
            try:
                req = urllib.request.Request(f"http://{self._host}:{self._port}/health")
                if master_key:
                    req.add_header("x-api-key", master_key)
                urllib.request.urlopen(req, timeout=2)
                return
            except urllib.error.HTTPError as e:
                # 401 means server is up but requires auth — that's "ready"
                if e.code in (401, 403):
                    return
            except (urllib.error.URLError, ConnectionError, OSError):
                pass
            time.sleep(0.5)
        raise TimeoutError(f"LiteLLM did not become ready within {timeout}s")

    def stop(self) -> None:
        if self._process and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=5)

    def restart(self) -> None:
        self.stop()
        self.start()

    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None
