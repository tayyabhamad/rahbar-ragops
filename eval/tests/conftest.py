"""Put eval/ on sys.path so the flat scripts import as modules (python eval/<script>.py)."""

from __future__ import annotations

import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1]
if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))
