"""
JARVIS CORE v2.1 - FileAgent
Dosya listeleme, okuma, arama, bilgi alma.
Hassas dosyalara erisimi BLOCK eder. Silme ozelligi YOK.
"""

from pathlib import Path
from datetime import datetime
from core.logger import log, log_blocked
from core.policy import is_sensitive_file, PolicyResult, check_file
from core.jarvis_paths import JARVIS_ROOT, USER_HOME

# Dinamik: kullanicinin home dizini + JARVIS dizini her zaman erisime acik
ALLOWED_ROOTS = [USER_HOME.resolve(), JARVIS_ROOT.resolve()]

BLOCKED_NAMES = {
    ".env", ".env.local", ".env.production", ".env.development",
    ".env.staging", ".env.test", "credentials", "secrets",
    "secrets.json", "secrets.yaml", ".ssh", "id_rsa", "id_ed25519",
}

BLOCKED_EXTENSIONS = {".pem", ".key", ".p12", ".pfx", ".cer", ".crt", ".ppk"}

BLOCKED_KEYWORDS = {
    "token", "secret", "credential", "password", "passwd",
    "api_key", "apikey", "private_key", "session",
}


def _is_blocked(path: Path) -> tuple[bool, str]:
    name_lower = path.name.lower()
    stem_lower = path.stem.lower()
    if is_sensitive_file(str(path)):
        return True, f"Policy: hassas dosya: {path.name}"
    if name_lower in BLOCKED_NAMES:
        return True, f"Engellenen ad: {path.name}"
    if path.suffix.lower() in BLOCKED_EXTENSIONS:
        return True, f"Engellenen uzanti: {path.suffix}"
    for kw in BLOCKED_KEYWORDS:
        if kw in stem_lower:
            return True, f"Engellenen keyword '{kw}': {path.name}"
    return False, ""


def _validate_path(path_str: str):
    try:
        p = Path(path_str).resolve()
    except Exception as e:
        return None, f"Gecersiz yol: {e}"
    in_allowed = any(str(p).startswith(str(r.resolve())) for r in ALLOWED_ROOTS)
    if not in_allowed:
        return None, f"Erisim reddi: izin verilen dizin disinda: {p}"
    return p, ""


def list_directory(path_str: str, show_hidden: bool = False) -> dict:
    """Dizin icerigini listele."""
    p, err = _validate_path(path_str)
    if not p:
        log_blocked(f"file_agent.list: {path_str}", err)
        return {"success": False, "error": err, "items": []}
    blocked, reason = _is_blocked(p)
    if blocked:
        log_blocked(f"file_agent.list: {p}", reason)
        return {"success": False, "error": reason, "items": []}
    if not p.exists() or not p.is_dir():
        return {"success": False, "error": f"Gecersiz dizin: {p}", "items": []}
    items = []
    try:
        for item in sorted(p.iterdir()):
            if not show_hidden and item.name.startswith("."):
                continue
            is_sens, _ = _is_blocked(item)
            items.append({
                "name": item.name,
                "type": "dir" if item.is_dir() else "file",
                "size": item.stat().st_size if item.is_file() else None,
                "sensitive": is_sens,
            })
    except PermissionError as e:
        return {"success": False, "error": str(e), "items": []}
    log(action=f"file_agent.list: {p.name}", category="FILE",
        risk="LOW", result="OK", detail=f"{len(items)} item")
    return {"success": True, "path": str(p), "items": items, "count": len(items)}


def read_file(path_str: str, max_lines: int = 200) -> dict:
    """Dosya icerigini oku. Hassas dosyalar BLOCK."""
    p, err = _validate_path(path_str)
    if not p:
        log_blocked(f"file_agent.read: {path_str}", err)
        return {"success": False, "error": err, "content": None}
    blocked, reason = _is_blocked(p)
    if blocked:
        log_blocked(f"file_agent.read: {p}", reason)
        return {"success": False, "error": f"BLOCK: {reason}", "content": None}
    decision = check_file(str(p), "file_read")
    if decision.result == PolicyResult.BLOCKED:
        log_blocked(f"file_agent.read: {p}", decision.reason)
        return {"success": False, "error": decision.reason, "content": None}
    if not p.exists() or not p.is_file():
        return {"success": False, "error": f"Dosya bulunamadi: {p}", "content": None}
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        content = "".join(lines[:max_lines])
        log(action=f"file_agent.read: {p.name}", category="FILE",
            risk="LOW", result="OK", detail=f"{len(lines)} satir")
        return {"success": True, "path": str(p), "content": content,
                "lines": len(lines), "truncated": len(lines) > max_lines,
                "shown_lines": min(len(lines), max_lines)}
    except Exception as e:
        return {"success": False, "error": str(e), "content": None}


def search_files(root_str: str, pattern: str,
                 extensions: list = None, max_results: int = 50) -> dict:
    """Dizin altinda dosya ara."""
    p, err = _validate_path(root_str)
    if not p:
        log_blocked(f"file_agent.search: {root_str}", err)
        return {"success": False, "error": err, "matches": []}
    if not p.exists() or not p.is_dir():
        return {"success": False, "error": f"Gecersiz dizin: {p}", "matches": []}
    pattern_lower = pattern.lower()
    matches = []
    try:
        for item in p.rglob("*"):
            if len(matches) >= max_results:
                break
            if not item.is_file():
                continue
            blocked, _ = _is_blocked(item)
            if blocked:
                continue
            if extensions and item.suffix.lower() not in extensions:
                continue
            if pattern_lower in item.name.lower():
                matches.append({"name": item.name, "path": str(item),
                                 "size": item.stat().st_size})
    except PermissionError:
        pass
    log(action=f"file_agent.search: '{pattern}'", category="FILE",
        risk="LOW", result="OK", detail=f"{len(matches)} eslesme")
    return {"success": True, "matches": matches, "count": len(matches),
            "truncated": len(matches) >= max_results}


def file_info(path_str: str) -> dict:
    """Dosya/dizin metadata bilgisi al."""
    p, err = _validate_path(path_str)
    if not p:
        log_blocked(f"file_agent.info: {path_str}", err)
        return {"success": False, "error": err}
    blocked, reason = _is_blocked(p)
    if blocked:
        log_blocked(f"file_agent.info: {p}", reason)
        return {"success": False, "error": f"BLOCK: {reason}"}
    if not p.exists():
        return {"success": False, "error": f"Bulunamadi: {p}"}
    stat = p.stat()
    log(action=f"file_agent.info: {p.name}", category="FILE", risk="LOW", result="OK")
    return {
        "success": True, "name": p.name, "path": str(p),
        "type": "directory" if p.is_dir() else "file",
        "size_bytes": stat.st_size if p.is_file() else None,
        "extension": p.suffix if p.is_file() else None,
        "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "created": datetime.fromtimestamp(stat.st_ctime).strftime("%Y-%m-%d %H:%M:%S"),
        "sensitive": is_sensitive_file(str(p)),
    }