from __future__ import annotations

import os
import sys
from pathlib import Path


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    raw = os.environ.get("TRACKER_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    if getattr(sys, "frozen", False):
        if os.name == "nt":
            base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
            return base / "ChaosTracker"
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "ChaosTracker"
        return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "chaos-tracker"
    return app_root() / "data"
