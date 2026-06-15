from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATS_PATH = PROJECT_ROOT / "RUNTIME" / "stats.json"
MAX_RECENT = 100


class Stats:
    def __init__(self, path: Path | str = STATS_PATH) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self.total_requests: int = 0
        self.success_count: int = 0
        self.failure_count: int = 0
        self.last_request_time: str | None = None
        self.recent_requests: list[dict] = []

    def load(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if self._path.is_file():
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                with self._lock:
                    self.total_requests = data.get("total_requests", 0)
                    self.success_count = data.get("success_count", 0)
                    self.failure_count = data.get("failure_count", 0)
                    self.last_request_time = data.get("last_request_time")
                    self.recent_requests = data.get("recent_requests", [])
            except (json.JSONDecodeError, OSError):
                pass

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            data = {
                "total_requests": self.total_requests,
                "success_count": self.success_count,
                "failure_count": self.failure_count,
                "last_request_time": self.last_request_time,
                "recent_requests": self.recent_requests[-MAX_RECENT:],
            }
        self._path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def record_success(self, model: str, api_key_prefix: str, latency_ms: float) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self.total_requests += 1
            self.success_count += 1
            self.last_request_time = now
            self.recent_requests.append({
                "time": now, "model": model, "status": "success",
                "latency_ms": round(latency_ms, 1), "key": api_key_prefix,
            })
            self.recent_requests = self.recent_requests[-MAX_RECENT:]

    def record_failure(self, model: str, api_key_prefix: str, error: str = "") -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self.total_requests += 1
            self.failure_count += 1
            self.last_request_time = now
            self.recent_requests.append({
                "time": now, "model": model, "status": "failure",
                "error": error, "key": api_key_prefix,
            })
            self.recent_requests = self.recent_requests[-MAX_RECENT:]

    def get_snapshot(self) -> dict:
        with self._lock:
            total = self.total_requests
            success = self.success_count
            failure = self.failure_count
            rate = round((success / total) * 100, 1) if total > 0 else 0.0
            return {
                "total_requests": total,
                "success_count": success,
                "failure_count": failure,
                "success_rate": rate,
                "last_request_time": self.last_request_time,
                "recent_requests": list(self.recent_requests),
            }

    def reset(self) -> None:
        with self._lock:
            self.total_requests = 0
            self.success_count = 0
            self.failure_count = 0
            self.last_request_time = None
            self.recent_requests = []
