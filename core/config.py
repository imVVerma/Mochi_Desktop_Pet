import json
import logging
import os
import sys
from typing import Any, Dict

logger = logging.getLogger("DesktopPet.Config")


def get_default_user_config_path() -> str:
    """Returns canonical OS-specific user configuration path (%APPDATA%/Mochi/config.json)."""
    if sys.platform == "win32":
        base_dir = os.environ.get("APPDATA") or os.path.expanduser("~")
        config_dir = os.path.join(base_dir, "Mochi")
    elif sys.platform == "darwin":
        config_dir = os.path.expanduser("~/Library/Application Support/Mochi")
    else:
        config_dir = os.path.expanduser("~/.config/mochi")
    return os.path.join(config_dir, "config.json")


def resolve_config_path(preferred_path: str = "config.json") -> str:
    """Safely resolves the path to config.json across standalone EXE and script environments.

    If preferred_path is an absolute path or custom relative path, it is respected.
    Otherwise, defaults to the canonical user profile directory (%APPDATA%/Mochi/config.json)
    to ensure persistence and write permissions in all deployment environments.
    """
    if os.path.isabs(preferred_path):
        return preferred_path

    # If an explicit relative path other than default "config.json" was provided
    if preferred_path != "config.json":
        return os.path.abspath(preferred_path)

    canonical_path = get_default_user_config_path()
    if os.path.exists(canonical_path):
        return canonical_path

    # Check if a seed config exists next to executable or in current directory
    seed_candidate = None
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        candidate = os.path.join(exe_dir, preferred_path)
        if os.path.exists(candidate):
            seed_candidate = candidate
    if not seed_candidate and os.path.exists(preferred_path):
        seed_candidate = os.path.abspath(preferred_path)

    # Ensure canonical directory exists
    canonical_dir = os.path.dirname(canonical_path)
    try:
        os.makedirs(canonical_dir, exist_ok=True)
        if seed_candidate and os.path.exists(seed_candidate):
            import shutil
            try:
                shutil.copy2(seed_candidate, canonical_path)
                logger.info("Seeded canonical config from '%s' to '%s'", seed_candidate, canonical_path)
            except Exception as e:
                logger.debug("Could not copy seed config from '%s' to '%s': %s", seed_candidate, canonical_path, e)
        return canonical_path
    except Exception as e:
        logger.warning("Could not create canonical config dir '%s': %s. Falling back to local.", canonical_dir, e)
        if seed_candidate:
            return seed_candidate
        return os.path.abspath(preferred_path)


DEFAULT_CONFIG: Dict[str, Any] = {
    "pet_name": "Mochi",
    "species": "bunny",
    "home_corner": "bottom_right",
    "scale": 1.0,
    "base_color": "#FFB6C1",
    "auto_color": True,
    "eye_color": "#2C3E50",
    "walk_speed": 3.0,
    "taskbar_height": 45,
    "transparent_color": "#000001",
    "sound_enabled": False,
    "focus_mode": {
        "work_duration_minutes": 25,
        "break_duration_minutes": 5,
        "auto_break": True
    },
    "wellness_reminders": {
        "enabled": True,
        "interval_minutes": 20,
        "messages": [
            "Time to drink some water! 💧",
            "Look 20 feet away for 20 seconds! 👁️",
            "Roll your shoulders and stretch! 🧘",
            "Take a slow deep breath in... and out. 🌸",
            "Posture check! Sit up comfortably. 🪑"
        ]
    },
    "circadian": {
        "bedtime_hour": 23,
        "wake_hour": 7,
        "idle_sleep_seconds": 180
    },
    "hotkeys": {
        "toggle_visibility": "alt+q",
        "toggle_focus": "ctrl+shift+f",
        "pet": "ctrl+shift+p"
    }
}


class ConfigManager:
    """Manages application configuration, persistence, fallback resilience, and live hot-reloading."""

    def __init__(self, config_path: str = "config.json"):
        self.config_path = resolve_config_path(config_path)
        self.data: Dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))
        self.last_mtime: float = 0.0
        self.load()

    def load(self) -> bool:
        """Loads configuration from disk with graceful corruption recovery."""
        if not os.path.exists(self.config_path):
            logger.info("Config file '%s' not found. Creating default configuration.", self.config_path)
            self.save()
            return True

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if not content:
                    logger.warning("Config file '%s' is empty. Using defaults.", self.config_path)
                    self.data = json.loads(json.dumps(DEFAULT_CONFIG))
                    return False
                loaded = json.loads(content)
                if isinstance(loaded, dict):
                    # Merge with defaults to ensure missing keys are present
                    merged = json.loads(json.dumps(DEFAULT_CONFIG))
                    self._deep_update(merged, loaded)
                    self.data = merged
                    self.last_mtime = os.path.getmtime(self.config_path)
                    return True
                else:
                    logger.warning("Config root is not a dictionary. Falling back to defaults.")
                    self.data = json.loads(json.dumps(DEFAULT_CONFIG))
                    return False
        except Exception as e:
            logger.warning("Failed to parse config file '%s': %s. Recovering with default settings.", self.config_path, e)
            self.data = json.loads(json.dumps(DEFAULT_CONFIG))
            return False

    def check_hot_reload(self) -> bool:
        """Checks if config file on disk has changed and reloads it if modified."""
        if not os.path.exists(self.config_path):
            return False
        try:
            mtime = os.path.getmtime(self.config_path)
            if mtime > self.last_mtime:
                logger.info("Config file modified on disk. Hot-reloading...")
                return self.load()
        except OSError:
            pass
        return False

    def save(self) -> bool:
        """Persists current configuration to disk."""
        try:
            temp_path = self.config_path + ".tmp"
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2, ensure_ascii=False)
            os.replace(temp_path, self.config_path)
            self.last_mtime = os.path.getmtime(self.config_path)
            return True
        except Exception as e:
            logger.error("Failed to save config to '%s': %s", self.config_path, e)
            return False

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any, auto_save: bool = False) -> None:
        self.data[key] = value
        if auto_save:
            self.save()

    def _deep_update(self, base: Dict[str, Any], update: Dict[str, Any]) -> None:
        for k, v in update.items():
            if k in base and isinstance(base[k], dict) and isinstance(v, dict):
                self._deep_update(base[k], v)
            else:
                base[k] = v
