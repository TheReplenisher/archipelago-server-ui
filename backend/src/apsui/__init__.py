"""Archipelago Server UI: the web service.

This package holds the database and secrets, and must never import Archipelago world
code. Anything that runs apworld code belongs in the worker or server service
(DESIGN.md §2).
"""

import json
from pathlib import Path

WHATS_NEW = json.loads((Path(__file__).parent / "whats_new.json").read_text(encoding="utf-8"))
"""The version, its date and the notes for the people who use the app: docs/releasing.md."""

__version__: str = WHATS_NEW["version"]
