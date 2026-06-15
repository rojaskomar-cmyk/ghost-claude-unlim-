import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from CONFIG.config import ConfigurationError, Settings, build_litellm_configuration, write_litellm_configuration


class SettingsTests(unittest.TestCase):
    def environment(self) -> dict[str, str]:
        return {
            "MISTRAL_API_KEY": "mistral-secret",
            "LITELLM_MASTER_KEY": "gateway-secret",
            "MISTRAL_DEFAULT_MODEL": "mistral-medium-3-5",
            "MISTRAL_MODELS": "mistral-medium-3-5,devstral-2",
            "CLAUDE_MODEL_ALIASES": "claude-sonnet-4-6,claude-opus-4-7",
            "GATEWAY_MAX_PARALLEL_REQUESTS": "32",
        }

    def test_builds_claude_routes_and_mistral_routes_without_secrets(self) -> None:
        with patch.dict(os.environ, self.environment(), clear=True):
            settings = Settings.from_environment()
            configuration = build_litellm_configuration(settings)
        model_names = [route["model_name"] for route in configuration["model_list"]]
        self.assertEqual(
            model_names,
            ["claude-sonnet-4-6", "claude-opus-4-7", "mistral-medium-3-5", "devstral-2"],
        )
        self.assertEqual(
            configuration["model_list"][0]["litellm_params"]["model"],
            "mistral/mistral-medium-3-5",
        )
        self.assertEqual(configuration["general_settings"]["global_max_parallel_requests"], 32)
        text = json.dumps(configuration)
        self.assertNotIn("mistral-secret", text)
        self.assertNotIn("gateway-secret", text)

    def test_requires_distinct_keys(self) -> None:
        environment = self.environment()
        environment["LITELLM_MASTER_KEY"] = environment["MISTRAL_API_KEY"]
        with patch.dict(os.environ, environment, clear=True):
            with self.assertRaises(ConfigurationError):
                Settings.from_environment()

    def test_defaults_to_official_medium_3_5_api_identifier(self) -> None:
        with patch.dict(
            os.environ,
            {"MISTRAL_API_KEY": "mistral-secret", "LITELLM_MASTER_KEY": "gateway-secret"},
            clear=True,
        ):
            settings = Settings.from_environment()
        self.assertEqual(settings.mistral_default_model, "mistral-medium-3-5")
        self.assertEqual(settings.mistral_models, ("mistral-medium-3-5",))

    def test_writes_litellm_configuration_as_yaml_compatible_json(self) -> None:
        with patch.dict(os.environ, self.environment(), clear=True):
            settings = Settings.from_environment()
            with tempfile.TemporaryDirectory() as directory:
                output = write_litellm_configuration(settings, Path(directory) / "config.yaml")
                configuration = json.loads(output.read_text(encoding="ascii"))
        self.assertEqual(configuration["general_settings"]["master_key"], "os.environ/LITELLM_MASTER_KEY")


if __name__ == "__main__":
    unittest.main()
