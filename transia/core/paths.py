from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    """%APPDATA%/Transia on Windows, ~/.config/Transia elsewhere (override: TRANSIA_HOME)."""
    override = os.environ.get("TRANSIA_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Transia"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "Transia"
    base.mkdir(parents=True, exist_ok=True)
    return base
