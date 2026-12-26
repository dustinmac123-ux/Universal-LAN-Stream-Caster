#!/usr/bin/env python3
"""
Backwards-compatible entrypoint shim for Universal LAN Stream Caster.
The main server module now lives in caster.py.
"""

from __future__ import annotations

import sys

import caster

if __name__ == "__main__":
    caster.main()
else:
    sys.modules[__name__] = caster
