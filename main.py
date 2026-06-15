#!/usr/bin/env python3
"""
Main entry point for the Mistral-Anthropic Gateway.
This script orchestrates the startup process:
1. Loads environment variables from .env
2. Validates the environment
3. Generates LiteLLM configuration
4. Launches the LiteLLM proxy server
"""

from __future__ import annotations

import os
import sys
import shutil
from pathlib import Path

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

def load_dotenv(path: Path = PROJECT_ROOT / ".env") -> None:
    """Load environment variables from .env file."""
    if not path.is_file():
        print(f"Warning: .env file not found at {path}")
        return

    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'").strip('"')
            os.environ[key] = value

def check_dependencies() -> str:
    """Check if litellm is installed and return its path."""
    executable = shutil.which("litellm")
    if executable:
        return executable

    # Check common venv locations
    venv_paths = [
        PROJECT_ROOT / ".venv" / "bin" / "litellm",
        PROJECT_ROOT / "venv" / "bin" / "litellm",
    ]
    for path in venv_paths:
        if path.exists():
            return str(path)

    print("Error: 'litellm' executable not found.")
    print("Please install dependencies using: pip install .")
    sys.exit(1)

def main() -> None:
    """Initialize and start the gateway with dashboard on one port."""
    print("--- Mistral-Anthropic Gateway Startup ---")
    
    # 1. Load environment
    load_dotenv()
    
    # 2. Check for litellm
    check_dependencies()
    
    # 3. Start dashboard (which manages LiteLLM as internal subprocess)
    try:
        import uvicorn
        from CONFIG.config import Settings
        settings = Settings.from_environment()
        print(f"Starting gateway + dashboard on {settings.host}:{settings.port}")
        uvicorn.run(
            "DASHBOARD.app:app",
            host=settings.host,
            port=settings.port,
            log_level="info",
        )
    except ImportError as e:
        print(f"Error: Could not import application components: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"Error during startup: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
