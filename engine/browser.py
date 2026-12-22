"""The Chromium-family browser on this machine, for checks that open a page. EQUIVGATE_BROWSER: its executable, when it is not in a usual place."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

BROWSER_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
BROWSER_COMMANDS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")


def find_browser() -> str | None:
    explicit = os.getenv("EQUIVGATE_BROWSER")
    if explicit:
        return explicit if Path(explicit).exists() or shutil.which(explicit) else None
    for path in BROWSER_PATHS:
        if Path(path).exists():
            return path
    for name in BROWSER_COMMANDS:
        found = shutil.which(name)
        if found:
            return found
    return None
