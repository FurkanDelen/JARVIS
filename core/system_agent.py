"""
JARVIS CORE v2.1 - SystemAgent
Sadece read-only sistem bilgileri.
Secret/API key/password/token degerleri gosterilmez.
"""

import os
import sys
import platform
import shutil
from pathlib import Path
from core.logger import log
from core.executor import run_allowed

# Gizlenmesi gereken env var anahtar kelimeleri
SECRET_ENV_KEYWORDS = {
    "key", "secret", "token", "password", "passwd", "credential",
    "auth", "api", "private", "access", "bearer", "jwt",
    "oauth", "client_secret", "client_id", "refresh",
}


def _mask_env_value(key: str) -> str:
    """Env var degerini goster mi gizle mi?"""
    key_lower = key.lower()
    for kw in SECRET_ENV_KEYWORDS:
        if kw in key_lower:
            return "[GIZLI]"
    return None  # None = gosterilmeyecek, cagiran karar verir


def get_python_version() -> dict:
    """Python surum bilgisi."""
    result = run_allowed("python --version")
    log(action="system_agent.python_version", category="SYSTEM",
        risk="LOW", result="OK")
    return {
        "version": sys.version,
        "version_info": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "executable": sys.executable,
        "executor_output": result.get("stdout", "").strip(),
    }


def get_node_version() -> dict:
    """Node.js surum bilgisi."""
    result = run_allowed("node --version")
    log(action="system_agent.node_version", category="SYSTEM", risk="LOW", result="OK")
    return {
        "available": result.get("success", False),
        "version": result.get("stdout", "").strip(),
        "error": result.get("stderr", "").strip() if not result.get("success") else None,
    }


def get_git_version() -> dict:
    """Git surum bilgisi."""
    result = run_allowed("git --version")
    log(action="system_agent.git_version", category="SYSTEM", risk="LOW", result="OK")
    return {
        "available": result.get("success", False),
        "version": result.get("stdout", "").strip(),
        "error": result.get("stderr", "").strip() if not result.get("success") else None,
    }


def get_disk_info() -> dict:
    """C: surucusu disk kullanim bilgisi."""
    try:
        usage = shutil.disk_usage("C:/")
        log(action="system_agent.disk_info", category="SYSTEM", risk="LOW", result="OK")
        return {
            "success": True,
            "drive": "C:",
            "total_gb": round(usage.total / (1024**3), 2),
            "used_gb": round(usage.used / (1024**3), 2),
            "free_gb": round(usage.free / (1024**3), 2),
            "used_percent": round(usage.used / usage.total * 100, 1),
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def get_env_var_names() -> dict:
    """
    Environment variable ISIMLERINI dondur.
    Deger gosterme — sadece isim.
    Potansiyel secret isimleri isaretlenir.
    """
    all_keys = sorted(os.environ.keys())
    safe_names = []
    flagged_names = []

    for key in all_keys:
        is_secret = _mask_env_value(key) == "[GIZLI]"
        if is_secret:
            flagged_names.append(key)
        else:
            safe_names.append(key)

    log(action="system_agent.env_var_names", category="SYSTEM",
        risk="LOW", result="OK",
        detail=f"{len(all_keys)} var, {len(flagged_names)} potansiyel secret")
    return {
        "success": True,
        "total_count": len(all_keys),
        "safe_names": safe_names,
        "flagged_names": flagged_names,
        "note": "Sadece isimler gosterildi. Hicbir deger okunmadi.",
    }


def get_cwd() -> dict:
    """Mevcut calisma dizini."""
    result = run_allowed("Get-Location")
    cwd = os.getcwd()
    log(action="system_agent.cwd", category="SYSTEM", risk="LOW", result="OK")
    return {
        "success": True,
        "cwd": cwd,
        "executor_output": result.get("stdout", "").strip(),
    }


def get_system_summary() -> dict:
    """Tam sistem ozeti (tum bilgileri birlestir)."""
    return {
        "platform": platform.system(),
        "platform_version": platform.version()[:60],
        "machine": platform.machine(),
        "python": get_python_version(),
        "node": get_node_version(),
        "git": get_git_version(),
        "disk": get_disk_info(),
        "cwd": get_cwd(),
    }