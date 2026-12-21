"""Explicitly trusted editor origin; no network calls or settings writes."""
import os
from urllib.parse import urlsplit

INTERNAL_EDITOR = "https://drawio.plnbatam.com/"
INTERNAL_PORT_EDITOR = "https://erm.plnbatam.com:8443/"
EXTERNAL_DUMMY_EDITOR = "https://embed.diagrams.net/"


def editor_url(environ=None):
    env = os.environ if environ is None else environ
    value = env.get("PRISMA_DRAWIO_URL", "")
    if not isinstance(value, str) or not value or len(value) > 1024:
        return ""
    if any(ord(c) <= 32 or ord(c) == 127 for c in value) or "\\" in value:
        return ""
    # Explicit internal HTTPS editor endpoint.
    if value in (INTERNAL_PORT_EDITOR, INTERNAL_PORT_EDITOR.rstrip("/")):
        return INTERNAL_PORT_EDITOR

    # A new internal hostname requires explicit review, not a wildcard allowlist.
    if value in (INTERNAL_EDITOR, INTERNAL_EDITOR.rstrip("/")):
        return INTERNAL_EDITOR
    # Keep dummy-only external opt-in for explicit DEV tests, never PROD.
    dev = env.get("DJANGO_SETTINGS_MODULE") == "riskproject.settings.dev"
    if dev and value == EXTERNAL_DUMMY_EDITOR and env.get("PRISMA_DRAWIO_DUMMY_ONLY") == "1":
        return value
    try:
        parts = urlsplit(value)
        port = parts.port  # validate malformed ports as well
    except ValueError:
        return ""
    # Keep existing loopback support for offline local editing.
    if (parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}
            and parts.username is None and parts.password is None
            and not parts.query and not parts.fragment and "?" not in value and "#" not in value
            and (port is None or 1 <= port <= 65535)):
        prefix = parts.hostname + (f":{port}" if port is not None else "")
        if parts.netloc == prefix:
            return value
    return ""
