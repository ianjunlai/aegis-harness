# Public configuration exports for core engines and backend adapters
from config.settings import (
    CONFIG_DIR,
    PROJECT_ROOT,
    PROMPTS_DIR,
    Settings,
    get_settings,
    load_prompt,
    load_routing_config,
)

settings = get_settings()

__all__ = [
    "CONFIG_DIR",
    "PROJECT_ROOT",
    "PROMPTS_DIR",
    "Settings",
    "get_settings",
    "load_prompt",
    "load_routing_config",
    "settings",
]