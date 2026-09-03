from pathlib import Path
from typing import Any

import yaml

from utils.logger import get_logger

logger = get_logger(__name__)

_config_cache: dict[str, Any] | None = None


def load_config(config_path: str = "config.yaml") -> dict[str, Any]:
    global _config_cache
    if _config_cache is not None:
        return _config_cache

    path = Path(config_path)
    try:
        with open(path) as f:
            _config_cache = yaml.safe_load(f)
            logger.info("Configuration loaded from %s", path)
            return _config_cache
    except FileNotFoundError:
        logger.error("Config file not found: %s", path)
        raise
    except yaml.YAMLError as e:
        logger.error("Invalid YAML in config: %s", e)
        raise
