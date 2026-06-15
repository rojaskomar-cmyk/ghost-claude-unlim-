from __future__ import annotations

import os
import shutil

from CONFIG.config import ConfigurationError, Settings, write_litellm_configuration


def main() -> None:
    try:
        settings = Settings.from_environment()
    except ConfigurationError as error:
        raise SystemExit(str(error)) from error
    executable = shutil.which("litellm")
    if executable is None:
        raise SystemExit("litellm executable is not installed")
    config_path = write_litellm_configuration(settings)
    arguments = [
        executable,
        "--config",
        str(config_path),
        "--host",
        settings.host,
        "--port",
        str(settings.port),
        "--num_workers",
        str(settings.workers),
    ]
    os.execv(executable, arguments)


if __name__ == "__main__":
    main()

