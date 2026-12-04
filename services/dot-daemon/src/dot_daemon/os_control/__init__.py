"""OS adapters + permission router."""
import sys

from .base import OSAdapter, WindowInfo
from .null import NullAdapter


def default_adapter() -> OSAdapter:
    if sys.platform == "darwin":
        from .macos import MacOSAdapter

        return MacOSAdapter()
    if sys.platform == "win32":
        from .windows import WindowsAdapter

        return WindowsAdapter()
    if sys.platform.startswith("linux"):
        from .linux import LinuxAdapter

        return LinuxAdapter()
    return NullAdapter()


__all__ = ["OSAdapter", "WindowInfo", "NullAdapter", "default_adapter"]
