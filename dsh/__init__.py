"""Core package for the debug-agent.

Modules are split from the former monolithic ``agent.py`` while keeping the
top-level ``agent`` module as the thin CLI entry point and compatibility
façade.
"""

from pathlib import Path as _Path
import sys as _sys

_ROOT = str(_Path(__file__).resolve().parent.parent)
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)