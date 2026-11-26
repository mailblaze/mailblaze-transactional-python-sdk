"""A stand-in for a lower-level exception."""

from __future__ import annotations


class RedactedError(Exception):
    """Replaces an HTTP library exception as ``__cause__``.

    Its text is the original exception's class name and message with the API key removed. The
    original exception, its traceback and its local variables are not kept.
    """
