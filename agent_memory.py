"""Compatibility shim: implementation lives in :mod:`dsh.memory`."""

from __future__ import annotations

import sys as _sys

from dsh import memory as _impl

for _name in dir(_impl):
    if not _name.startswith("__"):
        globals()[_name] = getattr(_impl, _name)
_sys.modules[__name__] = _impl
