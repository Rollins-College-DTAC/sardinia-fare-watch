"""Settings from config.toml, keys from the environment (.env locally)."""

import os
import tomllib
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("CONFIG_PATH", "config.toml"))


def load_dotenv(path: Path = Path(".env")) -> None:
    """Put KEY=value lines from .env into the environment. Never prints values."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config(path: Path = CONFIG_PATH) -> dict:
    with path.open("rb") as f:
        cfg = tomllib.load(f)
    if os.environ.get("KILL_SWITCH", "").lower() in ("1", "true", "yes"):
        cfg["switches"]["kill_switch"] = True
    return cfg
