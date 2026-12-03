"""
JARVIS CORE — Persistent Notification Queue
=============================================
Exactly-once notification delivery.
Events written here survive Telegram daemon restart.
No duplicate sends. No historical replay.

File: workspace/drafts/pending_notifications.json
Format:
  {
    "<event_id>": {
      "event_id": str,
      "text": str,
      "queued_at": ISO,
      "sent": bool,
      "sent_at": ISO|null,
      "telegram_message_id": int|null,
      "attempts": int
    }
  }
"""
from __future__ import annotations

import json
import os
import time
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Optional

from core.jarvis_paths import JARVIS_ROOT
from core.logger import log

_QUEUE_FILE = JARVIS_ROOT / "workspace" / "drafts" / "pending_notifications.json"
_MAX_ATTEMPTS = 5  # after this, event is marked failed (not retried)


def _load() -> dict:
    try:
        if _QUEUE_FILE.exists():
            return json.loads(_QUEUE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save(data: dict) -> None:
    try:
        _QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _QUEUE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_QUEUE_FILE)
    except Exception as exc:
        log(action=f"notification_queue.save_error:{type(exc).__name__}",
            category="GENERAL", risk="LOW", result="WARN")


def make_event_id(project_id: str, event_type: str, state_version: str = "") -> str:
    """Deterministic event ID — same inputs always → same ID (idempotent enqueue)."""
    raw = f"{project_id}:{event_type}:{state_version}"
    return "EVT_" + hashlib.sha1(raw.encode()).hexdigest()[:16]


def enqueue(event_id: str, text: str) -> bool:
    """
    Add notification to queue. Idempotent — if event_id already exists (sent or unsent),
    does NOT overwrite. Returns True if newly queued, False if already known.
    """
    data = _load()
    if event_id in data:
        return False  # already known — do not re-queue
    data[event_id] = {
        "event_id": event_id,
        "text": text,
        "queued_at": datetime.now().isoformat(),
        "sent": False,
        "sent_at": None,
        "telegram_message_id": None,
        "attempts": 0,
    }
    _save(data)
    log(action=f"notification_queue.enqueued:{event_id}",
        category="GENERAL", risk="LOW", result="OK")
    return True


def mark_sent(event_id: str, telegram_message_id: Optional[int] = None) -> None:
    """Mark event as successfully sent. Idempotent."""
    data = _load()
    if event_id not in data:
        return
    data[event_id]["sent"] = True
    data[event_id]["sent_at"] = datetime.now().isoformat()
    data[event_id]["telegram_message_id"] = telegram_message_id
    _save(data)


def increment_attempt(event_id: str) -> int:
    """Increment attempt counter. Returns new count."""
    data = _load()
    if event_id not in data:
        return 0
    data[event_id]["attempts"] = data[event_id].get("attempts", 0) + 1
    _save(data)
    return data[event_id]["attempts"]


def get_pending() -> list[dict]:
    """Return all unsent events that haven't exceeded max attempts, oldest first."""
    data = _load()
    pending = [
        v for v in data.values()
        if not v.get("sent") and v.get("attempts", 0) < _MAX_ATTEMPTS
    ]
    pending.sort(key=lambda x: x.get("queued_at", ""))
    return pending


def is_sent(event_id: str) -> bool:
    """Check if event was already sent."""
    data = _load()
    return data.get(event_id, {}).get("sent", False)


def is_known(event_id: str) -> bool:
    """Check if event_id is already in queue (sent or unsent)."""
    return event_id in _load()


def queue_stats() -> dict:
    """Return queue statistics (no secrets)."""
    data = _load()
    total = len(data)
    sent = sum(1 for v in data.values() if v.get("sent"))
    pending = total - sent
    return {"total": total, "sent": sent, "pending": pending}
