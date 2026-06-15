from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse

from CONFIG.config import Settings, write_litellm_configuration_multi_key
from DASHBOARD.auth import COOKIE_NAME, create_session_token, validate_session_token, verify_login
from DASHBOARD.key_manager import KeyManager
from DASHBOARD.process_manager import LiteLLMProcessManager
from DASHBOARD.stats import Stats

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"

INTERNAL_LITELLM_PORT = 4001

settings: Settings | None = None
key_manager: KeyManager | None = None
stats: Stats | None = None
process_manager: LiteLLMProcessManager | None = None
_save_task: asyncio.Task | None = None
http_client: httpx.AsyncClient | None = None

PROXY_PATHS = ("/v1/",)

# ─── Gateway Settings (persisted) ──────────────────────────────────
GATEWAY_SETTINGS_PATH = PROJECT_ROOT / "RUNTIME" / "gateway_settings.json"

DEFAULT_GATEWAY_SETTINGS = {
    "request_timeout": 600,
    "max_retries": 2,
    "max_parallel_requests": 0,
    "routing_strategy": "least-busy",
    "drop_params": True,
    "verbose_logging": False,
    "demo_ended_message": "Demo Ended — This API key has been stopped by the administrator.",
    "auto_restart_on_key_change": True,
    "cors_enabled": True,
    "cors_origins": "*",
    "rate_limit_global_rpm": 0,
    "cache_enabled": False,
    "cache_ttl": 300,
    "notification_webhook": "",
    "health_check_interval": 30,
}


def _load_gateway_settings() -> dict:
    if GATEWAY_SETTINGS_PATH.is_file():
        try:
            data = json.loads(GATEWAY_SETTINGS_PATH.read_text(encoding="utf-8"))
            merged = {**DEFAULT_GATEWAY_SETTINGS, **data}
            return merged
        except (json.JSONDecodeError, OSError):
            pass
    return dict(DEFAULT_GATEWAY_SETTINGS)


def _save_gateway_settings(data: dict) -> None:
    GATEWAY_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: data.get(k, DEFAULT_GATEWAY_SETTINGS.get(k)) for k in DEFAULT_GATEWAY_SETTINGS}
    GATEWAY_SETTINGS_PATH.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")


def _require_auth(request: Request) -> bool:
    token = request.cookies.get(COOKIE_NAME, "")
    return validate_session_token(token)


def _is_localhost(request: Request) -> bool:
    client = request.client.host if request.client else ""
    return client in ("127.0.0.1", "::1", "localhost")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global settings, key_manager, stats, process_manager, _save_task, http_client

    settings = Settings.from_environment()
    key_manager = KeyManager()
    key_manager.load()
    key_manager.migrate_from_env()

    stats = Stats()
    stats.load()

    api_keys = key_manager.get_all_key_values()
    if not api_keys:
        raise RuntimeError("No API keys available. Set MISTRAL_API_KEY in .env")

    config_path = write_litellm_configuration_multi_key(settings, api_keys)
    process_manager = LiteLLMProcessManager(
        config_path=config_path,
        host="127.0.0.1",
        port=INTERNAL_LITELLM_PORT,
        workers=settings.workers,
    )
    process_manager.start()

    http_client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{INTERNAL_LITELLM_PORT}", timeout=None)

    async def periodic_save():
        while True:
            await asyncio.sleep(60)
            if stats:
                stats.save()

    _save_task = asyncio.create_task(periodic_save())

    yield

    if _save_task:
        _save_task.cancel()
    if http_client:
        await http_client.aclose()
    if process_manager:
        process_manager.stop()
    if stats:
        stats.save()


app = FastAPI(lifespan=lifespan)

# CORS middleware
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── Reverse Proxy to LiteLLM (with stopped-key check) ────────────

@app.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
async def proxy_to_litellm(path: str, request: Request):
    api_key = request.headers.get("x-api-key", "") or request.headers.get("authorization", "").replace("Bearer ", "").strip()
    master_key = os.environ.get("LITELLM_MASTER_KEY", "")

    # No API key provided
    if not api_key:
        return JSONResponse(
            {"error": {"type": "authentication_error", "message": "API key is required. Provide x-api-key header.", "code": "no_key"}},
            status_code=401,
        )

    if key_manager:
        # Admin/master key always allowed
        if api_key == master_key:
            pass
        else:
            # Look up the key — must be a public key (sk-ghost-...) for API access
            key_entry = key_manager.get_key_by_value(api_key)
            if not key_entry:
                return JSONResponse(
                    {"error": {"type": "authentication_error", "message": "Invalid API key", "code": "invalid_key"}},
                    status_code=401,
                )
            if key_entry.get("status", "active") == "stopped":
                gw_settings = _load_gateway_settings()
                demo_message = gw_settings.get("demo_ended_message", DEFAULT_GATEWAY_SETTINGS["demo_ended_message"])
                return JSONResponse(
                    {"error": {"type": "permission_denied", "message": demo_message, "code": "demo_ended"}},
                    status_code=403,
                )
            # Track usage for public keys
            if key_entry.get("type", "mistral") == "public":
                key_manager.record_key_usage(api_key)

    url = f"/v1/{path}"
    headers = dict(request.headers)
    headers.pop("host", None)
    # Replace user API key with master key for LiteLLM auth
    # (user keys are already embedded in model routes)
    if master_key:
        headers["x-api-key"] = master_key
        headers["authorization"] = f"Bearer {master_key}"
    body = await request.body()

    # Track request timing
    import time
    start_time = time.time()
    resp = await http_client.request(
        method=request.method,
        url=url,
        headers=headers,
        content=body,
        params=dict(request.query_params),
    )
    latency_ms = (time.time() - start_time) * 1000

    # Record stats
    model = json.loads(body).get("model", "unknown") if body else "unknown"
    key_prefix = api_key[:6] if api_key else "??????"
    if resp.status_code < 400:
        stats.record_success(model, key_prefix, latency_ms)
    else:
        error_msg = ""
        try:
            rd = json.loads(resp.content)
            if isinstance(rd.get("error"), dict):
                error_msg = rd["error"].get("message", "")
            else:
                error_msg = str(rd.get("error", ""))
        except:
            error_msg = f"HTTP {resp.status_code}"
        stats.record_failure(model, key_prefix, error_msg)

    # If upstream auth error from Mistral, return clean error
    if resp.status_code in (401, 403):
        try:
            resp_data = json.loads(resp.content)
            err_msg = resp_data.get("error", {})
            if isinstance(err_msg, dict):
                err_msg = err_msg.get("message", "")
            is_upstream_auth = "Unauthorized" in str(err_msg) or "AuthenticationError" in str(err_msg)
        except (json.JSONDecodeError, AttributeError):
            is_upstream_auth = False

        if is_upstream_auth:
            return JSONResponse(
                {
                    "error": {
                        "type": "upstream_error",
                        "message": "Upstream API key was rejected. The system will automatically retry with another key on your next request.",
                        "code": "upstream_auth_failed",
                    }
                },
                status_code=502,
            )

    # If LiteLLM says no deployments available (all keys in cooldown), return upstream error
    if resp.status_code == 429:
        try:
            resp_data = json.loads(resp.content)
            err_msg = str(resp_data.get("error", {}).get("message", "")) if isinstance(resp_data.get("error"), dict) else str(resp_data)
            if "cooldown" in err_msg.lower() or "no deployments" in err_msg.lower():
                return JSONResponse(
                    {
                        "error": {
                            "type": "upstream_error",
                            "message": "All upstream API keys are temporarily in cooldown. Please retry in a few seconds.",
                            "code": "all_keys_cooldown",
                        }
                    },
                    status_code=503,
                )
        except (json.JSONDecodeError, AttributeError):
            pass

    return StreamingResponse(
        _stream_proxy(resp),
        status_code=resp.status_code,
        headers=dict(resp.headers),
    )


async def _stream_proxy(resp: httpx.Response):
    yield resp.content


# ─── Auth Routes ───────────────────────────────────────────────────

@app.get("/dashboard/login")
async def login_page():
    return FileResponse(STATIC_DIR / "login.html")


@app.post("/api/login")
async def api_login(request: Request):
    body = await request.json()
    username = body.get("username", "")
    password = body.get("password", "")
    if not verify_login(username, password):
        return JSONResponse({"error": "Invalid credentials"}, status_code=401)
    token = create_session_token()
    response = JSONResponse({"ok": True})
    response.set_cookie(
        COOKIE_NAME, token, max_age=86400, httponly=True, samesite="lax"
    )
    return response


@app.post("/api/logout")
async def api_logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME)
    return response


# ─── Dashboard ─────────────────────────────────────────────────────

@app.get("/dashboard")
@app.get("/dash")
async def dashboard_page(request: Request):
    if not _require_auth(request):
        return RedirectResponse("/dashboard/login", status_code=302)
    return FileResponse(STATIC_DIR / "dashboard.html")


@app.get("/")
async def root():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/models")
async def api_list_models(request: Request):
    """List available models (Claude aliases only)."""
    return {"models": list(settings.claude_model_aliases) if settings else []}


@app.post("/api/key-status")
async def api_key_status(request: Request):
    """Check status and usage of an API key by its value. No auth needed — public endpoint."""
    body = await request.json()
    key_value = body.get("key", "").strip()
    if not key_value:
        return JSONResponse({"error": "Key is required"}, status_code=400)

    master_key = os.environ.get("LITELLM_MASTER_KEY", "")
    is_admin = key_value == master_key

    key_entry = key_manager.get_key_by_value(key_value)
    if not key_entry:
        if is_admin:
            return {
                "status": "active",
                "label": "Admin Key",
                "is_admin": True,
                "type": "admin",
                "limit": "Unlimited",
                "rate_limit_rpm": 0,
                "rate_limit_rpd": 0,
                "total_requests": 0,
                "last_used": None,
                "added_at": None,
                "allowed_models": list(settings.claude_model_aliases) if settings else [],
            }
        return JSONResponse({"error": "Invalid API key"}, status_code=404)

    return {
        "status": key_entry.get("status", "active"),
        "label": key_entry.get("label", "API Key"),
        "is_admin": is_admin,
        "type": key_entry.get("type", "mistral"),
        "limit": "Unlimited",
        "rate_limit_rpm": key_entry.get("rate_limit_rpm", 0),
        "rate_limit_rpd": key_entry.get("rate_limit_rpd", 0),
        "total_requests": key_entry.get("request_count", 0),
        "last_used": key_entry.get("last_used", None),
        "added_at": key_entry.get("added_at", None),
        "allowed_models": key_entry.get("allowed_models", []),
    }


# ─── Stats API ─────────────────────────────────────────────────────

@app.get("/api/stats")
async def api_stats(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    snapshot = stats.get_snapshot()
    if key_manager:
        snapshot["key_summary"] = key_manager.get_summary()
    return snapshot


@app.get("/api/stats/stream")
async def api_stats_stream(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)

    async def event_generator():
        last_snapshot = ""
        while True:
            if await request.is_disconnected():
                break
            snapshot = stats.get_snapshot()
            if key_manager:
                snapshot["key_summary"] = key_manager.get_summary()
            snap_json = json.dumps(snapshot, sort_keys=True)
            if snap_json != last_snapshot:
                yield f"data: {snap_json}\n\n"
                last_snapshot = snap_json
            await asyncio.sleep(0.5)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/api/stats/record")
async def api_stats_record(request: Request):
    if not _is_localhost(request):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    body = await request.json()
    event_type = body.get("type", "")
    model = body.get("model", "unknown")
    key_prefix = body.get("api_key_prefix", "??????")
    if event_type == "success":
        latency = body.get("latency_ms", 0)
        stats.record_success(model, key_prefix, latency)
    elif event_type == "failure":
        error = body.get("error", "")
        stats.record_failure(model, key_prefix, error)
    return JSONResponse({"ok": True})


@app.post("/api/stats/reset")
async def api_stats_reset(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    stats.reset()
    stats.save()
    return JSONResponse({"ok": True})


# ─── API Keys ──────────────────────────────────────────────────────

@app.get("/api/keys")
async def api_list_keys(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return {"keys": key_manager.list_keys(), "pending_changes": key_manager.pending_changes_count(), "admin_key": os.environ.get("LITELLM_MASTER_KEY", "")}


@app.get("/api/keys/{key_id}/value")
async def api_get_key_value(key_id: str, request: Request):
    """Get the full key value for copy functionality."""
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    key_entry = key_manager.get_key_by_id(key_id)
    if key_entry:
        return {"id": key_id, "value": key_entry["value"]}
    return JSONResponse({"error": "Key not found"}, status_code=404)


@app.get("/api/keys/stream")
async def api_keys_stream(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)

    async def event_generator():
        last_snapshot = ""
        while True:
            if await request.is_disconnected():
                break
            keys_data = {"keys": key_manager.list_keys(), "summary": key_manager.get_summary(), "admin_key": os.environ.get("LITELLM_MASTER_KEY", ""), "pending_changes": key_manager.pending_changes_count()}
            snapshot = json.dumps(keys_data, sort_keys=True)
            if snapshot != last_snapshot:
                yield f"data: {snapshot}\n\n"
                last_snapshot = snapshot
            await asyncio.sleep(1)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/api/keys")
async def api_add_key(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    body = await request.json()
    value = body.get("value", "").strip()
    label = body.get("label", "").strip()
    key_type = body.get("type", "public")  # "mistral" or "public"
    rate_limit_rpm = body.get("rate_limit_rpm", 0)
    rate_limit_rpd = body.get("rate_limit_rpd", 0)
    allowed_models = body.get("allowed_models", [])
    metadata = body.get("metadata", {})
    if not value:
        return JSONResponse({"error": "Key value is required"}, status_code=400)
    entry = key_manager.add_key(value, label, key_type=key_type, rate_limit_rpm=rate_limit_rpm,
                                rate_limit_rpd=rate_limit_rpd, allowed_models=allowed_models, metadata=metadata)
    return JSONResponse(entry, status_code=201)


@app.delete("/api/keys/{key_id}")
async def api_delete_key(key_id: str, request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    if key_manager.delete_key(key_id):
        return JSONResponse({"ok": True})
    return JSONResponse({"error": "Key not found"}, status_code=404)


@app.post("/api/keys/{key_id}/stop")
async def api_stop_key(key_id: str, request: Request):
    """Stop an API key — users will get 'Demo Ended' response."""
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    if key_manager.stop_key(key_id):
        return JSONResponse({"ok": True, "status": "stopped"})
    return JSONResponse({"error": "Key not found"}, status_code=404)


@app.post("/api/keys/{key_id}/activate")
async def api_activate_key(key_id: str, request: Request):
    """Re-activate a stopped API key."""
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    if key_manager.activate_key(key_id):
        return JSONResponse({"ok": True, "status": "active"})
    return JSONResponse({"error": "Key not found"}, status_code=404)


@app.post("/api/keys/{key_id}/toggle")
async def api_toggle_key(key_id: str, request: Request):
    """Toggle key between active and stopped."""
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    new_status = key_manager.toggle_key(key_id)
    if new_status is not None:
        return JSONResponse({"ok": True, "status": new_status})
    return JSONResponse({"error": "Key not found"}, status_code=404)


@app.put("/api/keys/{key_id}")
async def api_update_key(key_id: str, request: Request):
    """Update key settings (label, rate limits, allowed models, metadata)."""
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    body = await request.json()
    if key_manager.update_key(
        key_id,
        label=body.get("label"),
        rate_limit_rpm=body.get("rate_limit_rpm"),
        rate_limit_rpd=body.get("rate_limit_rpd"),
        allowed_models=body.get("allowed_models"),
        metadata=body.get("metadata"),
    ):
        return JSONResponse({"ok": True})
    return JSONResponse({"error": "Key not found"}, status_code=404)


# ─── Config / Restart ──────────────────────────────────────────────

@app.get("/api/config/status")
async def api_config_status(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return {
        "pending_changes": key_manager.pending_changes_count(),
        "litellm_running": process_manager.is_running() if process_manager else False,
        "key_count": len(key_manager.get_all_key_values()),
        "master_key": os.environ.get("LITELLM_MASTER_KEY", ""),
    }


@app.put("/api/admin-key")
async def api_change_admin_key(request: Request):
    """Change the admin/master key."""
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    body = await request.json()
    new_key = body.get("key", "").strip()
    if not new_key:
        return JSONResponse({"error": "Key is required"}, status_code=400)
    if len(new_key) < 4:
        return JSONResponse({"error": "Key must be at least 4 characters"}, status_code=400)
    # Update env var and .env file
    os.environ["LITELLM_MASTER_KEY"] = new_key
    env_path = PROJECT_ROOT / ".env"
    if env_path.is_file():
        lines = env_path.read_text(encoding="utf-8").splitlines()
        updated = False
        for i, line in enumerate(lines):
            if line.strip().startswith("LITELLM_MASTER_KEY="):
                lines[i] = f"LITELLM_MASTER_KEY={new_key}"
                updated = True
                break
        if not updated:
            lines.append(f"LITELLM_MASTER_KEY={new_key}")
        env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return JSONResponse({"ok": True, "admin_key": new_key})


@app.post("/api/config/restart")
async def api_config_restart(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    pending = key_manager.pending_changes_count()
    if pending == 0:
        return JSONResponse({"message": "No pending changes", "applied": 0})
    api_keys = key_manager.get_all_key_values()
    if not api_keys:
        return JSONResponse({"error": "Cannot restart with no API keys"}, status_code=400)
    write_litellm_configuration_multi_key(settings, api_keys)
    process_manager.restart()
    key_manager.reset_pending_changes()
    return JSONResponse({"message": f"Applied {pending} changes", "applied": pending})


# ─── Gateway Settings ──────────────────────────────────────────────

@app.get("/api/settings")
async def api_get_settings(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return _load_gateway_settings()


@app.get("/api/settings/stream")
async def api_settings_stream(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)

    async def event_generator():
        last_snapshot = ""
        while True:
            if await request.is_disconnected():
                break
            settings = _load_gateway_settings()
            snapshot = json.dumps(settings, sort_keys=True)
            if snapshot != last_snapshot:
                yield f"data: {snapshot}\n\n"
                last_snapshot = snapshot
            await asyncio.sleep(2)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.put("/api/settings")
async def api_update_settings(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    body = await request.json()
    current = _load_gateway_settings()
    for key, value in body.items():
        if key in DEFAULT_GATEWAY_SETTINGS:
            current[key] = value
    _save_gateway_settings(current)
    return JSONResponse({"ok": True, "settings": current})


@app.post("/api/settings/reset")
async def api_reset_settings(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    _save_gateway_settings(dict(DEFAULT_GATEWAY_SETTINGS))
    return JSONResponse({"ok": True, "settings": DEFAULT_GATEWAY_SETTINGS})


# ─── System Info ────────────────────────────────────────────────────

@app.get("/api/system")
async def api_system_info(request: Request):
    if not _require_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    import platform
    uptime = 0
    try:
        with open("/proc/uptime", "r") as f:
            uptime = float(f.read().split()[0])
    except Exception:
        pass
    return {
        "platform": platform.system(),
        "python_version": platform.python_version(),
        "uptime_seconds": round(uptime),
        "process_running": process_manager.is_running() if process_manager else False,
        "pid": process_manager._process.pid if process_manager and process_manager._process else None,
        "key_summary": key_manager.get_summary() if key_manager else {},
        "stats_summary": {
            "total_requests": stats.total_requests,
            "success_count": stats.success_count,
            "failure_count": stats.failure_count,
        } if stats else {},
    }


# ─── Public Info (for landing page) ────────────────────────────────

@app.get("/api/public/models")
async def api_public_models():
    """Return Claude model names available on this gateway (public, no auth)."""
    if settings:
        return {"models": list(settings.claude_model_aliases)}
    return {"models": []}
