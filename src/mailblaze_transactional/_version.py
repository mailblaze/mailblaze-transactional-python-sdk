from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    __version__: str = version("mailblaze-transactional")
except PackageNotFoundError:  # pragma: no cover - only when running from an uninstalled tree
    __version__ = "0.0.0+unknown"
