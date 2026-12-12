#!/usr/bin/env python3
"""Restricted helper for the Localzet Live installer handoff."""
from __future__ import annotations

import sys
from pathlib import Path


LIVE_SOURCE = Path("/opt/localzet-os/src")
if LIVE_SOURCE.is_dir():
    sys.path.insert(0, str(LIVE_SOURCE))
else:
    REPOSITORY_SOURCE = Path(__file__).resolve().parents[2] / "src"
    if REPOSITORY_SOURCE.is_dir():
        sys.path.insert(0, str(REPOSITORY_SOURCE))

from localzet.installer.live_handoff import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
