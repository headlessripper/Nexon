import json
import os
from pathlib import Path

USER_PROFILE = Path(os.environ.get("USERPROFILE", str(Path.home())))
NEXON_TORRENT_DIR = USER_PROFILE / "NexonTorrent"

CONFIG_DIR = NEXON_TORRENT_DIR / "config"
CONFIG_PATH = CONFIG_DIR / "Config.json"


def load_config() -> dict:
    """
    Load JSON config from NexonTorrent/config/Config.json.

    Returns a dict; raises a clear error if load fails.
    """
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(
            f"Config not found at {CONFIG_PATH}. Expected NexonTorrent/config/Config.json"
        )

    try:
        text = CONFIG_PATH.read_text(encoding="utf-8")
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in {CONFIG_PATH}: {e}") from e


def save_config(config: dict) -> None:
    """
    Persist the given config dict to NexonTorrent/config/Config.json.
    Creates the directory if needed.
    """
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")


def update_config_field(key: str, value) -> dict:
    """
    Convenience helper: load config, set top-level key, save, return updated dict.
    """
    cfg = load_config()
    cfg[key] = value
    save_config(cfg)
    return cfg
