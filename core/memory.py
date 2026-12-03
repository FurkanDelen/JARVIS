"""
JARVIS CORE v2.3-FINAL (Hardened) - Memory System
Atomic write, corruption recovery, load validation, secret detection.
"""

import json
import os
import re
import tempfile
from pathlib import Path
from datetime import datetime
from core.logger import log, log_blocked, log_error
from core.jarvis_paths import JARVIS_ROOT, MEMORY_DIR, MEMORY_FILE

# ── LIMITS ──────────────────────────────────────────────────────────
MAX_KEY_LEN     = 128
MAX_VALUE_LEN   = 500
MAX_ENTRY_COUNT = 500

# ── RESERVED KEYS ───────────────────────────────────────────────────
RESERVED_KEYS = {"_meta", "_META", "_Meta", "_JARVIS", "_version"}

# ── FORBIDDEN KEY KEYWORDS ──────────────────────────────────────────
FORBIDDEN_KEYS = {
    "password", "passwd", "secret", "api_key", "apikey",
    "token", "credential", "auth", "private_key", "access_key",
    "secret_key", "client_secret", "bearer", "authorization",
    "ssh_key", "private", "pin", "otp",
}

# ── SECRET VALUE PATTERNS ────────────────────────────────────────────
SECRET_PREFIXES = (
    "sk-", "ghp_", "github_pat_",
    "xoxb-", "xoxp-", "xoxa-",
    "akia", "eyj", "ya29.", "glpat-",
)

SECRET_KV_PATTERNS = re.compile(
    r"(api_?key|apikey|token|password|passwd|secret|credential)\s*[=:]\s*\S+",
    re.IGNORECASE
)


def _is_reserved_key(key: str) -> bool:
    """_ ile başlayan tüm keyler reserved (case-insensitive)."""
    return key.lower().startswith("_")


def _is_forbidden_key(key: str) -> bool:
    """Anahtar adı yasak kelime içeriyor mu?"""
    lower = key.lower()
    return any(fk in lower for fk in FORBIDDEN_KEYS)


def _is_forbidden_value(value: str) -> bool:
    """Secret pattern kontrolü: prefix, kv-format, uzunluk."""
    if not isinstance(value, str):
        return False
    v = value.strip()
    lower = v.lower()
    if len(v) > 200:
        return True
    for prefix in SECRET_PREFIXES:
        if lower.startswith(prefix):
            return True
    if SECRET_KV_PATTERNS.search(v):
        return True
    return False


def _empty_state() -> dict:
    return {
        "_meta": {
            "created": datetime.now().isoformat(),
            "version": "1.0",
            "description": "JARVIS kalici hafiza dosyasi",
            "warning": "Bu dosya secret, token veya credential icermez.",
        }
    }


def _safe_backup_path() -> Path:
    """Çakışmayan benzersiz backup path oluştur."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = MEMORY_DIR / f"memory.corrupt.{ts}.json"
    if not base.exists():
        return base
    for i in range(1, 100):
        c = MEMORY_DIR / f"memory.corrupt.{ts}_{i}.json"
        if not c.exists():
            return c
    return MEMORY_DIR / f"memory.corrupt.{ts}_x.json"


def _validate_loaded(data: dict) -> dict:
    """Yüklenen memory dict'ini validate et, geçersiz entry'leri at."""
    if not isinstance(data, dict):
        log(action="memory._load: root not dict, reinitializing",
            category="MEMORY", risk="HIGH", result="WARN")
        return _empty_state()

    clean = {}
    # _meta koru veya yeniden oluştur
    if "_meta" in data and isinstance(data["_meta"], dict):
        clean["_meta"] = data["_meta"]
    else:
        clean["_meta"] = _empty_state()["_meta"]

    skipped = 0
    for key, entry in data.items():
        if key == "_meta":
            continue
        if not isinstance(key, str) or len(key) > MAX_KEY_LEN:
            skipped += 1; continue
        if _is_reserved_key(key):
            skipped += 1; continue
        if _is_forbidden_key(key):
            skipped += 1
            log_blocked(f"memory.validate: forbidden key '{key[:30]}'",
                        "Forbidden key in loaded memory"); continue
        if not isinstance(entry, dict) or "value" not in entry:
            skipped += 1; continue
        value = entry.get("value", "")
        if not isinstance(value, str) or len(value) > MAX_VALUE_LEN:
            skipped += 1; continue
        if _is_forbidden_value(value):
            skipped += 1
            log_blocked(f"memory.validate: secret value key='{key[:30]}'",
                        "Secret pattern in loaded memory"); continue
        clean[key] = entry

    if skipped:
        log(action=f"memory._load: {skipped} invalid entry skipped",
            category="MEMORY", risk="MEDIUM", result="WARN")
    return clean


def _save(data: dict) -> None:
    """Atomic write: temp → fsync → replace."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        fd, tmp_str = tempfile.mkstemp(
            dir=str(MEMORY_DIR), suffix=".tmp", prefix="memory_")
        tmp_path = Path(tmp_str)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass  # fsync desteklenmiyorsa geç
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        tmp_path.replace(MEMORY_FILE)
        tmp_path = None
    except Exception as e:
        log_error("memory._save: atomic write failed", str(e)[:150], "MEMORY")
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _load() -> dict:
    """memory.json yükle. Bozuksa backup al, sıfırla, devam et."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    if not MEMORY_FILE.exists():
        empty = _empty_state()
        _save(empty)
        return empty

    try:
        raw = MEMORY_FILE.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        log_error("memory._load: read failed", str(e)[:100], "MEMORY")
        return _empty_state()

    if not raw.strip():
        log(action="memory._load: empty file, reinitializing",
            category="MEMORY", risk="MEDIUM", result="WARN")
        empty = _empty_state()
        _save(empty)
        return empty

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        backup = _safe_backup_path()
        try:
            backup.write_text(raw[:4096], encoding="utf-8")
        except OSError:
            pass
        log(action=f"memory._load: corrupt JSON, backup={backup.name}",
            category="MEMORY", risk="HIGH", result="WARN",
            detail=f"pos={e.pos}")
        empty = _empty_state()
        _save(empty)
        return empty

    return _validate_loaded(data)


def init_memory() -> None:
    """memory.json yoksa boş olarak oluştur."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    if not MEMORY_FILE.exists():
        _save(_empty_state())
        log(action="Memory initialized", category="MEMORY", risk="LOW", result="OK")


def remember(key: str, value: str) -> dict:
    """Hafızaya bir değer kaydet."""
    if not isinstance(key, str) or not key.strip():
        return {"success": False, "message": "Gecersiz anahtar."}
    key = key.strip()
    if _is_reserved_key(key):
        reason = f"'{key}' reserved anahtar; hafizaya kaydedilemez."
        log_blocked(f"memory.remember: reserved '{key}'", reason)
        return {"success": False, "message": reason}
    if len(key) > MAX_KEY_LEN:
        return {"success": False, "message": f"Anahtar cok uzun (max {MAX_KEY_LEN})."}
    if _is_forbidden_key(key):
        reason = f"Yasak anahtar: '{key}' gizli veri iceriyor olabilir."
        log_blocked(f"memory.remember({key})", reason)
        return {"success": False, "message": reason}
    value = str(value)
    if len(value) > MAX_VALUE_LEN:
        return {"success": False, "message": f"Deger cok uzun (max {MAX_VALUE_LEN})."}
    if _is_forbidden_value(value):
        reason = "Deger gizli veri iceriyor olabilir; hafizaya kaydedilmez."
        log_blocked(f"memory.remember({key})", reason)
        return {"success": False, "message": reason}
    data = _load()
    non_meta = [k for k in data if k != "_meta"]
    if key not in data and len(non_meta) >= MAX_ENTRY_COUNT:
        return {"success": False, "message": f"Hafiza dolu (max {MAX_ENTRY_COUNT})."}
    data[key] = {"value": value, "updated": datetime.now().isoformat()}
    _save(data)
    log(action=f"memory.remember: {key}", category="MEMORY", risk="LOW", result="OK")
    return {"success": True, "message": f"'{key}' hafizaya kaydedildi."}


def recall(key: str) -> dict:
    """Hafızadan bir değeri oku."""
    data = _load()
    if key in data and key != "_meta":
        entry = data[key]
        log(action=f"memory.recall: {key}", category="MEMORY", risk="LOW", result="OK")
        return {
            "success": True,
            "value": entry.get("value"),
            "updated": entry.get("updated"),
            "message": f"'{key}' bulundu."
        }
    log(action=f"memory.recall: {key}", category="MEMORY", risk="LOW",
        result="WARN", detail="Key not found")
    return {"success": False, "value": None, "message": f"'{key}' hafizada bulunamadi."}


def forget(key: str) -> dict:
    """Hafızadan bir değeri sil."""
    if _is_reserved_key(key):
        return {"success": False, "message": f"'{key}' reserved anahtar; silinemez."}
    data = _load()
    if key in data:
        del data[key]
        _save(data)
        log(action=f"memory.forget: {key}", category="MEMORY", risk="MEDIUM", result="OK")
        return {"success": True, "message": f"'{key}' hafizadan silindi."}
    return {"success": False, "message": f"'{key}' hafizada bulunamadi."}


def list_keys() -> list[str]:
    """Hafızadaki tüm anahtar isimlerini listele (_meta hariç)."""
    data = _load()
    return [k for k in data.keys() if k != "_meta"]


def get_memory_status() -> dict:
    """Hafıza durumu özeti."""
    data = _load()
    keys = [k for k in data.keys() if k != "_meta"]
    meta = data.get("_meta", {})
    return {
        "file": str(MEMORY_FILE),
        "exists": MEMORY_FILE.exists(),
        "entry_count": len(keys),
        "keys": keys,
        "created": meta.get("created", "bilinmiyor"),
    }