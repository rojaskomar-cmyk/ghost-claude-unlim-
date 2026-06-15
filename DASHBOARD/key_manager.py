from __future__ import annotations

import json
import os
import secrets
import string
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KEYS_PATH = PROJECT_ROOT / "RUNTIME" / "api_keys.json"


def _mask(value: str) -> str:
    if len(value) <= 8:
        return value[:2] + "..." + value[-2:]
    return value[:4] + "..." + value[-4:]


def _generate_sk_ghost() -> str:
    """Generate a key in sk-ghost-{random} format."""
    alphabet = string.ascii_letters + string.digits
    random_part = ''.join(secrets.choice(alphabet) for _ in range(32))
    return f"sk-ghost-{random_part}"


class KeyManager:
    def __init__(self, path: Path | str = KEYS_PATH) -> None:
        self._path = Path(path)
        self._keys: list[dict] = []
        self._pending_changes = 0

    def load(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if self._path.is_file():
            data = json.loads(self._path.read_text(encoding="utf-8"))
            self._keys = data.get("keys", [])
            # Migrate old keys without type field
            for k in self._keys:
                if "type" not in k:
                    # Infer type from value format
                    if k["value"].startswith("sk-ghost-"):
                        k["type"] = "public"
                    else:
                        k["type"] = "mistral"
        else:
            self._keys = []

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps({"keys": self._keys}, indent=2) + "\n",
            encoding="utf-8",
        )

    def migrate_from_env(self) -> None:
        if self._keys:
            return
        env_key = os.environ.get("MISTRAL_API_KEY", "").strip()
        if env_key:
            self._keys.append({
                "id": f"k_{uuid.uuid4().hex[:8]}",
                "value": env_key,
                "label": "Migrated from .env",
                "added_at": datetime.now(timezone.utc).isoformat(),
                "status": "active",
                "type": "mistral",
                "rate_limit_rpm": 0,
                "rate_limit_rpd": 0,
                "allowed_models": [],
                "metadata": {},
                "request_count": 0,
                "last_used": None,
            })
            self.save()

    def list_keys(self) -> list[dict]:
        return [
            {
                "id": k["id"],
                "value_masked": _mask(k["value"]),
                "label": k["label"],
                "added_at": k["added_at"],
                "status": k.get("status", "active"),
                "type": k.get("type", "mistral"),
                "rate_limit_rpm": k.get("rate_limit_rpm", 0),
                "rate_limit_rpd": k.get("rate_limit_rpd", 0),
                "allowed_models": k.get("allowed_models", []),
                "metadata": k.get("metadata", {}),
                "request_count": k.get("request_count", 0),
                "last_used": k.get("last_used", None),
            }
            for k in self._keys
        ]

    def add_key(self, value: str, label: str = "", key_type: str = "public",
                rate_limit_rpm: int = 0, rate_limit_rpd: int = 0,
                allowed_models: list | None = None, metadata: dict | None = None) -> dict:
        entry = {
            "id": f"k_{uuid.uuid4().hex[:8]}",
            "value": value.strip(),
            "label": label.strip() or ("Public API Key" if key_type == "public" else "Mistral Key"),
            "added_at": datetime.now(timezone.utc).isoformat(),
            "status": "active",
            "type": key_type,
            "rate_limit_rpm": rate_limit_rpm,
            "rate_limit_rpd": rate_limit_rpd,
            "allowed_models": allowed_models or [],
            "metadata": metadata or {},
            "request_count": 0,
            "last_used": None,
        }
        self._keys.append(entry)
        self._pending_changes += 1
        self.save()
        return {
            "id": entry["id"],
            "value_masked": _mask(entry["value"]),
            "label": entry["label"],
            "added_at": entry["added_at"],
            "status": entry["status"],
            "type": entry["type"],
            "rate_limit_rpm": entry["rate_limit_rpm"],
            "rate_limit_rpd": entry["rate_limit_rpd"],
            "allowed_models": entry["allowed_models"],
            "metadata": entry["metadata"],
        }

    def generate_public_key(self, label: str = "", rate_limit_rpm: int = 0,
                            rate_limit_rpd: int = 0, allowed_models: list | None = None) -> dict:
        """Generate a new public API key in sk-ghost-{random} format."""
        value = _generate_sk_ghost()
        return self.add_key(
            value=value,
            label=label.strip() or "Public API Key",
            key_type="public",
            rate_limit_rpm=rate_limit_rpm,
            rate_limit_rpd=rate_limit_rpd,
            allowed_models=allowed_models,
            metadata={"source": "generated"},
        ), value

    def delete_key(self, key_id: str) -> bool:
        before = len(self._keys)
        self._keys = [k for k in self._keys if k["id"] != key_id]
        if len(self._keys) < before:
            self._pending_changes += 1
            self.save()
            return True
        return False

    def stop_key(self, key_id: str) -> bool:
        """Stop a key — when stopped, any API call using this key returns 'Demo Ended' response."""
        for k in self._keys:
            if k["id"] == key_id:
                k["status"] = "stopped"
                self._pending_changes += 1
                self.save()
                return True
        return False

    def activate_key(self, key_id: str) -> bool:
        """Re-activate a stopped key."""
        for k in self._keys:
            if k["id"] == key_id:
                k["status"] = "active"
                self._pending_changes += 1
                self.save()
                return True
        return False

    def toggle_key(self, key_id: str) -> str | None:
        """Toggle key between active and stopped. Returns new status or None if not found."""
        for k in self._keys:
            if k["id"] == key_id:
                if k.get("status", "active") == "active":
                    k["status"] = "stopped"
                else:
                    k["status"] = "active"
                self._pending_changes += 1
                self.save()
                return k["status"]
        return None

    def update_key(self, key_id: str, label: str | None = None, rate_limit_rpm: int | None = None,
                   rate_limit_rpd: int | None = None, allowed_models: list | None = None,
                   metadata: dict | None = None) -> bool:
        """Update key settings."""
        for k in self._keys:
            if k["id"] == key_id:
                if label is not None:
                    k["label"] = label.strip()
                if rate_limit_rpm is not None:
                    k["rate_limit_rpm"] = rate_limit_rpm
                if rate_limit_rpd is not None:
                    k["rate_limit_rpd"] = rate_limit_rpd
                if allowed_models is not None:
                    k["allowed_models"] = allowed_models
                if metadata is not None:
                    k["metadata"] = metadata
                self._pending_changes += 1
                self.save()
                return True
        return False

    def record_key_usage(self, key_value: str) -> None:
        """Track usage of a key by its full value."""
        for k in self._keys:
            if k["value"] == key_value:
                k["request_count"] = k.get("request_count", 0) + 1
                k["last_used"] = datetime.now(timezone.utc).isoformat()
                return

    def is_key_stopped(self, key_value: str) -> bool:
        """Check if a key is stopped by its full value."""
        for k in self._keys:
            if k["value"] == key_value:
                return k.get("status", "active") == "stopped"
        return False

    def get_key_by_value(self, key_value: str) -> dict | None:
        """Get a key entry by its full value."""
        for k in self._keys:
            if k["value"] == key_value:
                return k
        return None

    def get_key_by_id(self, key_id: str) -> dict | None:
        """Get a key entry by its ID."""
        for k in self._keys:
            if k["id"] == key_id:
                return k
        return None

    def get_mistral_keys(self, only_active: bool = False) -> list[str]:
        """Get all Mistral (upstream) key values."""
        if only_active:
            return [k["value"] for k in self._keys
                    if k["value"].strip() and k.get("type", "mistral") == "mistral"
                    and k.get("status", "active") == "active"]
        return [k["value"] for k in self._keys
                if k["value"].strip() and k.get("type", "mistral") == "mistral"]

    def get_all_key_values(self, only_active: bool = False) -> list[str]:
        """Get all key values (for backward compat — returns mistral keys for LiteLLM config)."""
        return self.get_mistral_keys(only_active=only_active)

    def get_public_key_by_value(self, key_value: str) -> dict | None:
        """Get a public key entry by its full value."""
        for k in self._keys:
            if k["value"] == key_value and k.get("type", "mistral") == "public":
                return k
        return None

    def pending_changes_count(self) -> int:
        return self._pending_changes

    def reset_pending_changes(self) -> None:
        self._pending_changes = 0

    def get_summary(self) -> dict:
        """Get a summary of all keys for dashboard overview."""
        total = len(self._keys)
        active = sum(1 for k in self._keys if k.get("status", "active") == "active")
        stopped = total - active
        mistral_count = sum(1 for k in self._keys if k.get("type", "mistral") == "mistral")
        public_count = sum(1 for k in self._keys if k.get("type", "mistral") == "public")
        total_requests = sum(k.get("request_count", 0) for k in self._keys)
        return {
            "total_keys": total,
            "active_keys": active,
            "stopped_keys": stopped,
            "mistral_keys": mistral_count,
            "public_keys": public_count,
            "total_key_requests": total_requests,
        }
