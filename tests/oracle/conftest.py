"""Make scripts/oracle importable when running pytest tests/oracle."""

from __future__ import annotations

import sys
from pathlib import Path

_ORACLE_DIR = Path(__file__).resolve().parents[2] / "scripts" / "oracle"
if str(_ORACLE_DIR) not in sys.path:
    sys.path.insert(0, str(_ORACLE_DIR))
