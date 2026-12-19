"""Moved to pgbot/pgrecord/mem (2026-11-22: one self-contained recorder package). This alias keeps the old import
paths (pgbot.mem.jvm, ...) pointing at the same module objects."""
import sys

from ..pgrecord import mem as _mem
from ..pgrecord.mem import java, jvm, pe, process, vmstructs  # noqa: F401

for _name in ("java", "jvm", "pe", "process", "vmstructs"):
    sys.modules[f"{__name__}.{_name}"] = getattr(_mem, _name)
