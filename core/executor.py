"""
JARVIS CORE v2.3-FINAL (Hardened) - Executor
Sadece allowlist komutlarini calistirir.
Gercek runtime karakterleri ile injection koruması.
"""

import subprocess
from core.logger import log, log_blocked
from core.security_patterns import (
    check_injection, check_input_length,
    normalize_input, MAX_INPUT_LENGTH
)

DEFAULT_TIMEOUT = 10

ALLOWED_COMMANDS = {
    "python --version",
    "python3 --version",
    "node --version",
    "git --version",
    "git status",
    "git branch --show-current",
    "git log --oneline -5",
    "where python",
    "where node",
    "where git",
    "where flutter",
    "Get-Location",
    "Get-ChildItem",
}

ALLOWED_PREFIXES = (
    "git status",
    "git branch",
    "git log --oneline",
    "Get-ChildItem",
    "Test-Path",
    "where ",
)

# Allowlist string-bazli yasak kelimeler (normalize edilmis lowercase)
FORBIDDEN_KEYWORDS = (
    "rm ", "del ", "remove-item", "format", "mkfs",
    "shutdown", "restart", "reboot",
    "net user", "net localgroup",
    "reg add", "reg delete", "regedit",
    "set-executionpolicy", "invoke-expression", "iex ",
    "invoke-webrequest", "wget ", "curl ",
    "start-process", "start ",
    "install", "uninstall", "winget", "choco", "scoop",
    "pip install", "npm install", "npm i ",
    "push", "fetch", "clone", "pull",
    "$env:", "set ",
    "../", "..\\", "\\\\",            # path traversal / UNC
    "%userprofile%", "%temp%", "%appdata%",
)


def _is_allowed(command: str) -> tuple[bool, str]:
    """
    Komut guvenlik kontrolu:
    1. Uzunluk limiti
    2. Null byte / unicode normalize
    3. Injection karakterleri (gercek runtime char)
    4. Forbidden keyword
    5. Allowlist eslesme
    """
    # 1. Uzunluk
    too_long, reason = check_input_length(command)
    if too_long:
        return False, reason

    # 2. Injection kontrolu — NORMALIZE ONCESI orijinal komutta yap
    #    (null-byte, pipe, semicolon vb. normalize edilmeden yakalanmali)
    injected, inj_reason = check_injection(command)
    if injected:
        return False, f"Injection engellendi: {inj_reason}"

    # 3. Normalize (fullwidth bypass, zero-width kaldir)
    normalized = normalize_input(command)
    cmd_lower = normalized.strip().lower()

    # 4. Forbidden keyword
    for kw in FORBIDDEN_KEYWORDS:
        if kw in cmd_lower:
            return False, f"Yasak kelime: '{kw}'"

    # 5. Exact match (orijinal, normalize degil)
    if command.strip() in ALLOWED_COMMANDS:
        return True, "exact_match"

    # 6. Prefix match (normalize lowercase)
    for prefix in ALLOWED_PREFIXES:
        if cmd_lower.startswith(prefix.lower()):
            return True, f"prefix_match:{prefix}"

    return False, f"Allowlist'te degil: '{command[:60]}'"


def run_allowed(command: str, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """
    Allowlist'teki komutu calistir.

    Args:
        command : Calistirilacak komut
        timeout : Maksimum bekleme suresi (saniye)

    Returns:
        {success, stdout, stderr, exit_code, command, blocked, reason}
    """
    allowed, reason = _is_allowed(command)

    if not allowed:
        log_blocked(action=f"executor.run: {command[:50]}", reason=reason)
        return {
            "success": False,
            "blocked": True,
            "reason": reason,
            "stdout": "",
            "stderr": "",
            "exit_code": -1,
            "command": command,
        }

    log(action=f"executor.run: {command[:50]}", category="SYSTEM",
        risk="LOW", result="RUNNING")

    try:
        # PowerShell uzerinden calistir (Windows)
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-Command", command],
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )

        success = result.returncode == 0
        log(action=f"executor.done: {command[:40]}", category="SYSTEM",
            risk="LOW",
            result="OK" if success else "WARN",
            detail=f"exit={result.returncode}")

        return {
            "success": success,
            "blocked": False,
            "reason": "",
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
            "exit_code": result.returncode,
            "command": command,
        }

    except subprocess.TimeoutExpired:
        log(action=f"executor.timeout: {command[:40]}", category="SYSTEM",
            risk="HIGH", result="ERROR", detail=f"timeout={timeout}s")
        return {
            "success": False,
            "blocked": False,
            "reason": f"Timeout: {timeout}s asimi",
            "stdout": "",
            "stderr": "TimeoutExpired",
            "exit_code": -2,
            "command": command,
        }

    except Exception as e:
        log(action=f"executor.error: {command[:40]}", category="SYSTEM",
            risk="HIGH", result="ERROR", detail=str(e)[:100])
        return {
            "success": False,
            "blocked": False,
            "reason": str(e),
            "stdout": "",
            "stderr": str(e),
            "exit_code": -3,
            "command": command,
        }


def get_allowlist() -> list[str]:
    """Izin verilen komutlarin listesini dondur."""
    return sorted(ALLOWED_COMMANDS) + [f"{p}..." for p in ALLOWED_PREFIXES]