from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
GENERATED_CONFIG_PATH = PROJECT_ROOT / "RUNTIME" / "litellm_config.yaml"


class ConfigurationError(ValueError):
    pass


def _required_environment(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigurationError(f"{name} is required")
    return value


def _integer_environment(name: str, default: int, minimum: int) -> int:
    raw_value = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as error:
        raise ConfigurationError(f"{name} must be an integer") from error
    if value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}")
    return value


def _csv_environment(name: str, default: str) -> tuple[str, ...]:
    values = tuple(value.strip() for value in os.environ.get(name, default).split(",") if value.strip())
    if not values:
        raise ConfigurationError(f"{name} must define at least one value")
    return tuple(dict.fromkeys(values))


@dataclass(frozen=True)
class Settings:
    mistral_api_key: str
    litellm_master_key: str
    mistral_api_base: str
    mistral_default_model: str
    mistral_models: tuple[str, ...]
    claude_model_aliases: tuple[str, ...]
    host: str
    port: int
    workers: int
    request_timeout: int
    retries: int
    max_parallel_requests: int

    @classmethod
    def from_environment(cls) -> "Settings":
        mistral_api_key = _required_environment("MISTRAL_API_KEY")
        litellm_master_key = _required_environment("LITELLM_MASTER_KEY")
        if mistral_api_key == litellm_master_key:
            raise ConfigurationError("LITELLM_MASTER_KEY must differ from MISTRAL_API_KEY")
        mistral_default_model = os.environ.get("MISTRAL_DEFAULT_MODEL", "mistral-medium-3-5").strip()
        if not mistral_default_model:
            raise ConfigurationError("MISTRAL_DEFAULT_MODEL is required")
        mistral_models = _csv_environment("MISTRAL_MODELS", mistral_default_model)
        if mistral_default_model not in mistral_models:
            mistral_models = (mistral_default_model, *mistral_models)
        return cls(
            mistral_api_key=mistral_api_key,
            litellm_master_key=litellm_master_key,
            mistral_api_base=os.environ.get("MISTRAL_API_BASE", "https://api.mistral.ai/v1").rstrip("/"),
            mistral_default_model=mistral_default_model,
            mistral_models=mistral_models,
            claude_model_aliases=_csv_environment(
                "CLAUDE_MODEL_ALIASES",
                "claude-sonnet-4-6,claude-opus-4-7,claude-haiku-4-5-20251001",
            ),
            host=os.environ.get("GATEWAY_HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=_integer_environment("GATEWAY_PORT", 4000, 1),
            workers=_integer_environment("GATEWAY_WORKERS", 1, 1),
            request_timeout=_integer_environment("GATEWAY_REQUEST_TIMEOUT", 600, 1),
            retries=_integer_environment("GATEWAY_RETRIES", 2, 0),
            max_parallel_requests=_integer_environment("GATEWAY_MAX_PARALLEL_REQUESTS", 0, 0),
        )


def _route(model_name: str, mistral_model: str, settings: Settings) -> dict[str, object]:
    return {
        "model_name": model_name,
        "litellm_params": {
            "model": f"mistral/{mistral_model}",
            "api_base": settings.mistral_api_base,
            "api_key": "os.environ/MISTRAL_API_KEY",
        },
    }


def build_litellm_configuration(settings: Settings) -> dict[str, object]:
    routes = [_route(alias, settings.mistral_default_model, settings) for alias in settings.claude_model_aliases]
    routes.extend(_route(model, model, settings) for model in settings.mistral_models)
    general_settings: dict[str, object] = {
        "master_key": "os.environ/LITELLM_MASTER_KEY",
        "completion_model": settings.claude_model_aliases[0],
    }
    if settings.max_parallel_requests:
        general_settings["global_max_parallel_requests"] = settings.max_parallel_requests
    return {
        "model_list": routes,
        "general_settings": general_settings,
        "litellm_settings": {
            "drop_params": True,
            "request_timeout": settings.request_timeout,
            "num_retries": settings.retries,
            "set_verbose": False,
        },
        "router_settings": {
            "routing_strategy": "least-busy",
        },
    }


def write_litellm_configuration(settings: Settings, path: Path = GENERATED_CONFIG_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(build_litellm_configuration(settings), indent=2) + "\n", encoding="ascii")
    return path


def build_litellm_configuration_multi_key(
    settings: Settings, api_keys: list[str]
) -> dict[str, object]:
    routes: list[dict] = []
    for api_key in api_keys:
        for alias in settings.claude_model_aliases:
            routes.append({
                "model_name": alias,
                "litellm_params": {
                    "model": f"mistral/{settings.mistral_default_model}",
                    "api_base": settings.mistral_api_base,
                    "api_key": api_key,
                },
            })
        for model in settings.mistral_models:
            routes.append({
                "model_name": model,
                "litellm_params": {
                    "model": f"mistral/{model}",
                    "api_base": settings.mistral_api_base,
                    "api_key": api_key,
                },
            })
    general_settings: dict[str, object] = {
        "master_key": "os.environ/LITELLM_MASTER_KEY",
        "completion_model": settings.claude_model_aliases[0],
    }
    if settings.max_parallel_requests:
        general_settings["global_max_parallel_requests"] = settings.max_parallel_requests
    strategy = "simple-shuffle" if len(api_keys) > 1 else "least-busy"
    return {
        "model_list": routes,
        "general_settings": general_settings,
        "litellm_settings": {
            "drop_params": True,
            "request_timeout": settings.request_timeout,
            "num_retries": settings.retries,
            "set_verbose": False,
            "success_callback": ["litellm_callbacks"],
            "failure_callback": ["litellm_callbacks"],
        },
        "router_settings": {
            "routing_strategy": strategy,
        },
    }


def write_litellm_configuration_multi_key(
    settings: Settings, api_keys: list[str], path: Path = GENERATED_CONFIG_PATH
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(build_litellm_configuration_multi_key(settings, api_keys), indent=2) + "\n",
        encoding="ascii",
    )
    return path
