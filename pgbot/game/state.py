"""Moved to pgbot/pgrecord/state.py (2026-11-22). This alias makes pgbot.game.state the same module object."""
import sys

from ..pgrecord import state as _state

sys.modules[__name__] = _state
