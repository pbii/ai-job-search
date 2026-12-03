"""Helpers to load canonical repository utilities under tools/."""

from __future__ import annotations

import importlib
import sys
from functools import lru_cache
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "tools"


@lru_cache(maxsize=8)
def load_tool_module(name: str) -> ModuleType:
    """Import a module from tools/ cleanly without duplicating its logic."""
    tools_str = str(TOOLS_DIR)
    if tools_str not in sys.path:
        sys.path.insert(0, tools_str)
    return importlib.import_module(name)
