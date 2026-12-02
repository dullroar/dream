"""Locations of the user-private configuration and state directories.

Order for each directory: the DREAM_* variable, then the platform default.
Tests set DREAM_CONFIG_DIR and DREAM_STATE_DIR to a temporary directory. No test reads the real home.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _base(env_name: str, xdg_name: str, posix_default: str) -> Path:
    override = os.environ.get(env_name)
    if override:
        return Path(override)
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        root = Path(local) if local else Path.home() / "AppData" / "Local"
        return root / "dream" / posix_default.rsplit("/", 1)[-1]
    xdg = os.environ.get(xdg_name)
    root = Path(xdg) if xdg else Path.home() / posix_default
    return root / "dream"


def config_dir() -> Path:
    """Directory of config.toml and the authorization policy."""
    return _base("DREAM_CONFIG_DIR", "XDG_CONFIG_HOME", ".config")


def state_dir() -> Path:
    """Directory of the state database and the run artifacts."""
    return _base("DREAM_STATE_DIR", "XDG_STATE_HOME", ".local/state")


def ensure_private(path: Path) -> Path:
    """Create the directory for the current user only (mode 0700 where the platform has modes)."""
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(path, 0o700)
    return path
