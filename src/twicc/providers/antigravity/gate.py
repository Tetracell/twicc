"""Whether the Antigravity provider is compiled in.

Antigravity is opt-in (``TWICC_ENABLE_ANTIGRAVITY``): the provider registries add it only
when this is true. Kept apart from ``__init__`` so importing the package stays free of Django.
"""

from __future__ import annotations


def is_compiled_in() -> bool:
    """True when the user opted in; read at call time so tests can change it."""
    from django.conf import settings

    return bool(getattr(settings, "ANTIGRAVITY_ENABLED", False))
