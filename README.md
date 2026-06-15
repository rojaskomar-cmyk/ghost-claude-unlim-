# Mistral Anthropic Gateway

This project exposes Mistral models through LiteLLM's Anthropic Messages API for use with Claude Code. It routes Claude-style model identifiers to Mistral's official API and keeps the provider API key on the gateway side.

## Compatibility

The gateway provides the Anthropic-compatible surface required by Claude Code through LiteLLM:

- `POST /v1/messages`
- `POST /v1/messages/count_tokens`
- Streaming message responses
- System prompts, multi-turn messages and tool-use translation supported by LiteLLM and the selected Mistral model
- Concurrent calls through the LiteLLM proxy, with optional global request limiting

`mistral-medium-3-5` is the default API route for Mistral Medium 3.5. Mistral documents it as an agentic and coding model with chat completions and function calling support. The gateway does not turn Mistral into a Claude model: Anthropic-specific betas, Claude extended-thinking behavior, prompt-cache behavior and any model-only capabilities are not guaranteed. `SCRIPTS/claude-code-env.sh` disables experimental betas for this non-Anthropic upstream.

## Security

Do not place a Mistral API key in `CONFIG/config.py`, the repository, or Claude Code settings. Mistral's documentation states that keys should not be shared or committed. A key pasted into a conversation should be treated as exposed and replaced before use.

Claude Code authenticates to this gateway with `LITELLM_MASTER_KEY`. The gateway alone reads `MISTRAL_API_KEY` and sends it to `https://api.mistral.ai/v1`.

Anthropic's Claude Code documentation warns that LiteLLM PyPI versions `1.82.7` and `1.82.8` were compromised. This project pins `litellm[proxy]==1.85.1` rather than allowing either affected release.

## Structure

| Path | Purpose |
| --- | --- |
| `CONFIG/config.py` | Validates environment values and generates the LiteLLM routing configuration |
| `CONVERTER/launcher.py` | Starts LiteLLM with the generated gateway configuration |
| `DEPLOY/` | Docker image and Compose deployment |
| `SCRIPTS/` | Local startup and Claude Code environment setup |
| `TESTS/` | Local configuration tests |
| `RUNTIME/` | Generated LiteLLM configuration output |

## Setup

Create an environment file and place a newly issued Mistral key in it:

```sh
cp .env.example .env
chmod 600 .env
```

Required values in `.env`:

```dotenv
MISTRAL_API_KEY=your-new-mistral-api-key
LITELLM_MASTER_KEY=your-separate-long-gateway-token
MISTRAL_DEFAULT_MODEL=mistral-medium-3-5
MISTRAL_MODELS=mistral-medium-3-5
```

To expose additional models available to the same Mistral API key, add their official model IDs to `MISTRAL_MODELS`, separated by commas. The Claude Code aliases continue to route to `MISTRAL_DEFAULT_MODEL`.

Mistral Vibe documentation states that Vibe uses `MISTRAL_API_KEY` and that key issuance and included budget depend on the user's plan. It currently describes Devstral 2 as Vibe's normal default. Access to `mistral-medium-3-5` or any other model must be enabled for the key being used; this gateway cannot expand its entitlements.

## Run Locally

```sh
python -m venv .venv
. .venv/bin/activate
pip install .
set -a
. ./.env
set +a
./SCRIPTS/start.sh
```

The gateway listens at `http://127.0.0.1:4000` by default.

In another shell, configure Claude Code to use it:

```sh
set -a
. ./.env
set +a
. ./SCRIPTS/claude-code-env.sh
claude --model claude-sonnet-4-6
```

The aliases `claude-sonnet-4-6`, `claude-opus-4-7` and `claude-haiku-4-5-20251001` all route to `mistral-medium-3-5` by default so that foreground and lightweight Claude Code requests stay on the configured Mistral upstream.

## Run With Docker

```sh
docker compose --env-file .env -f DEPLOY/compose.yaml up --build
```

## Test The Endpoint

After the gateway starts:

```sh
curl http://127.0.0.1:4000/v1/messages \
  -H "content-type: application/json" \
  -H "anthropic-version: 2023-06-01" \
  -H "x-api-key: $LITELLM_MASTER_KEY" \
  -d '{"model":"claude-sonnet-4-6","max_tokens":128,"messages":[{"role":"user","content":"Reply with OK."}]}'
```

This request consumes Mistral API usage. Local configuration verification does not:

```sh
python -m unittest discover -s TESTS -v
```

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `MISTRAL_API_KEY` | Required | Provider API key held by the gateway |
| `LITELLM_MASTER_KEY` | Required | Separate client token for Claude Code to call the gateway |
| `MISTRAL_DEFAULT_MODEL` | `mistral-medium-3-5` | Upstream model for Claude aliases |
| `MISTRAL_MODELS` | `mistral-medium-3-5` | Comma-separated direct Mistral model routes |
| `MISTRAL_API_BASE` | `https://api.mistral.ai/v1` | Official Mistral API base |
| `CLAUDE_MODEL_ALIASES` | Three current Claude aliases | Model IDs presented to Claude Code |
| `GATEWAY_PORT` | `4000` | Listening port |
| `GATEWAY_WORKERS` | `1` | LiteLLM server workers |
| `GATEWAY_REQUEST_TIMEOUT` | `600` | Upstream timeout in seconds |
| `GATEWAY_RETRIES` | `2` | Upstream retries |
| `GATEWAY_MAX_PARALLEL_REQUESTS` | `0` | Optional global request cap, `0` leaves it unset |

## Sources

- Claude Code LLM gateway requirements: https://code.claude.com/docs/en/llm-gateway
- Claude Code model configuration: https://code.claude.com/docs/en/model-config
- LiteLLM Anthropic Messages endpoint: https://docs.litellm.ai/docs/anthropic_unified
- LiteLLM Mistral provider: https://docs.litellm.ai/docs/providers/mistral
- Mistral API reference: https://docs.mistral.ai/api/
- Mistral Medium 3.5 model card: https://docs.mistral.ai/models/model-cards/mistral-medium-3-5-26-04
- Mistral Vibe configuration: https://docs.mistral.ai/mistral-vibe/terminal/configuration
- Mistral API key security: https://docs.mistral.ai/admin/security-access/api-keys
