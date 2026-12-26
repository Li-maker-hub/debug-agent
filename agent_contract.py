"""Compatibility shim: implementation lives in :mod:`dsh.agent_contract`."""

from __future__ import annotations

import sys as _sys

from dsh import agent_contract as _impl

for _name in dir(_impl):
    if not _name.startswith("__"):
        globals()[_name] = getattr(_impl, _name)
_sys.modules[__name__] = _impl
