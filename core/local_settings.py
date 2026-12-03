"""
Machine-specific / personal settings, kept OUT of git.

Read from config/local_settings.json (git-ignored). A template without personal data lives in
config/local_settings.example.json. Missing file or keys -> neutral defaults, so JARVIS still runs.
"""
from __future__ import annotations

import json

from core.jarvis_paths import JARVIS_ROOT

LOCAL_FILE = JARVIS_ROOT / "config" / "local_settings.json"


def load() -> dict:
    try:
        return json.loads(LOCAL_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def owner_possessive() -> str:
    """How the assistant refers to its owner, e.g. "Ali'nin". Default: "kullanıcının"."""
    return str(load().get("owner_possessive") or "kullanıcının")


def project_aliases() -> dict[str, str]:
    """Extra natural-language path shortcuts, e.g. {"myproject": "C:/Users/me/Desktop/MyProject"}."""
    v = load().get("project_aliases") or {}
    return {str(k): str(p) for k, p in v.items()} if isinstance(v, dict) else {}
