from __future__ import annotations

import hmac
import os
import time

USERNAME = os.environ.get("DASHBOARD_USERNAME", "Kyrus")
PASSWORD = os.environ.get("DASHBOARD_PASSWORD", "God@111983")
SESSION_DURATION = 86400  # 24 hours
COOKIE_NAME = "gateway_session"


def _get_secret() -> str:
    return os.environ.get("LITELLM_MASTER_KEY", "fallback-session-secret")


def verify_login(username: str, password: str) -> bool:
    return (
        hmac.compare_digest(username, USERNAME)
        and hmac.compare_digest(password, PASSWORD)
    )


def create_session_token() -> str:
    expiry = str(int(time.time()) + SESSION_DURATION)
    sig = hmac.new(_get_secret().encode(), expiry.encode(), "sha256").hexdigest()
    return f"{expiry}:{sig}"


def validate_session_token(token: str) -> bool:
    try:
        expiry_str, sig = token.split(":", 1)
        expected = hmac.new(_get_secret().encode(), expiry_str.encode(), "sha256").hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        return int(expiry_str) > int(time.time())
    except (ValueError, AttributeError):
        return False
