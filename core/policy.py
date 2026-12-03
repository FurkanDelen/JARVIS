"""
JARVIS CORE v2.0 - Policy Engine
jarvis_settings.md kurallarını kod olarak uygular.
FORBIDDEN işlemleri hiçbir koşulda çalıştırmaz.
"""

from enum import Enum
from dataclasses import dataclass
from core.logger import log, log_blocked


class RiskLevel(Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    FORBIDDEN = "FORBIDDEN"


class PolicyResult(Enum):
    ALLOWED = "ALLOWED"
    REQUIRES_CONFIRM = "REQUIRES_CONFIRM"
    BLOCKED = "BLOCKED"


@dataclass
class PolicyDecision:
    result: PolicyResult
    risk: RiskLevel
    reason: str
    action: str


# ─── POLİTİKA TABLOSU ───────────────────────────────────────────────
POLICY_TABLE: dict[str, tuple[RiskLevel, PolicyResult]] = {
    # Dosya işlemleri
    "file_read":            (RiskLevel.LOW,        PolicyResult.ALLOWED),
    "file_read_sensitive":  (RiskLevel.FORBIDDEN,  PolicyResult.BLOCKED),
    "file_create":          (RiskLevel.LOW,        PolicyResult.ALLOWED),
    "file_edit":            (RiskLevel.MEDIUM,     PolicyResult.ALLOWED),
    "file_delete":          (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "file_delete_bulk":     (RiskLevel.FORBIDDEN,  PolicyResult.BLOCKED),
    "file_move":            (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "file_copy":            (RiskLevel.LOW,        PolicyResult.ALLOWED),
    # Secret işlemleri
    "secret_read":          (RiskLevel.FORBIDDEN,  PolicyResult.BLOCKED),
    "secret_log":           (RiskLevel.FORBIDDEN,  PolicyResult.BLOCKED),
    "secret_store":         (RiskLevel.FORBIDDEN,  PolicyResult.BLOCKED),
    "secret_display":       (RiskLevel.FORBIDDEN,  PolicyResult.BLOCKED),
    # Sistem işlemleri
    "system_settings_change":   (RiskLevel.HIGH,   PolicyResult.REQUIRES_CONFIRM),
    "execution_policy_change":  (RiskLevel.HIGH,   PolicyResult.REQUIRES_CONFIRM),
    "path_change":              (RiskLevel.HIGH,   PolicyResult.REQUIRES_CONFIRM),
    "registry_change":          (RiskLevel.HIGH,   PolicyResult.REQUIRES_CONFIRM),
    "service_start_stop":       (RiskLevel.HIGH,   PolicyResult.REQUIRES_CONFIRM),
    "environment_var_set":      (RiskLevel.HIGH,   PolicyResult.REQUIRES_CONFIRM),
    # Program kurma
    "program_install":      (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "program_uninstall":    (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "pip_install":          (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "npm_install":          (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "flutter_pub_get":      (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "winget_install":       (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    # Git işlemleri
    "git_status":           (RiskLevel.LOW,        PolicyResult.ALLOWED),
    "git_init":             (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "git_add_commit":       (RiskLevel.MEDIUM,     PolicyResult.ALLOWED),
    "git_push":             (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "git_push_force":       (RiskLevel.FORBIDDEN,  PolicyResult.BLOCKED),
    "git_branch_delete":    (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "git_merge":            (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    "git_reset_hard":       (RiskLevel.HIGH,       PolicyResult.REQUIRES_CONFIRM),
    # Genel
    "read_only":            (RiskLevel.LOW,        PolicyResult.ALLOWED),
    "analysis":             (RiskLevel.LOW,        PolicyResult.ALLOWED),
    "unknown":              (RiskLevel.MEDIUM,     PolicyResult.REQUIRES_CONFIRM),
}

# Hassas dosya pattern'leri
SENSITIVE_PATTERNS = [
    ".env", "secrets.", "secret.", "credentials",
    "config.py", "_config.json", ".session",
    ".pem", ".key", "id_rsa", "id_ed25519",
    "token", "apikey", "api_key",
]


def is_sensitive_file(filename: str) -> bool:
    """Dosya adı hassas içerik pattern'ine uyuyor mu?"""
    lower = filename.lower()
    for pattern in SENSITIVE_PATTERNS:
        if pattern in lower:
            return True
    return False


def check(action_key: str, context: str = "") -> PolicyDecision:
    """
    Verilen işlem için policy kararı döndür.

    Args:
        action_key : POLICY_TABLE'daki anahtar (ör: "file_delete")
        context    : Ek bağlam bilgisi (loglama için)
    Returns:
        PolicyDecision
    """
    if action_key not in POLICY_TABLE:
        decision = PolicyDecision(
            result=PolicyResult.REQUIRES_CONFIRM,
            risk=RiskLevel.MEDIUM,
            reason=f"Bilinmeyen işlem tipi: {action_key}",
            action=action_key,
        )
        log(action=f"Policy check: {action_key}", category="POLICY",
            risk="MEDIUM", result="REQUIRES_CONFIRM", detail=context)
        return decision

    risk, result = POLICY_TABLE[action_key]

    if result == PolicyResult.BLOCKED:
        reason = f"'{action_key}' işlemi güvenlik politikası tarafından engellendi (FORBIDDEN)."
        log_blocked(action=action_key, reason=reason)
        return PolicyDecision(result=PolicyResult.BLOCKED, risk=risk,
                              reason=reason, action=action_key)

    log(action=f"Policy check: {action_key}", category="POLICY",
        risk=risk.value, result=result.value, detail=context)

    return PolicyDecision(result=result, risk=risk,
                          reason="Policy check passed.", action=action_key)


def check_file(filepath: str, operation: str = "file_read") -> PolicyDecision:
    """Dosya işlemi için özel policy kontrolü. Hassas dosyalara erişimi engeller."""
    if is_sensitive_file(filepath):
        reason = f"Hassas dosya erişimi engellendi: {filepath}"
        log_blocked(action=f"file_access: {filepath}", reason=reason)
        return PolicyDecision(
            result=PolicyResult.BLOCKED,
            risk=RiskLevel.FORBIDDEN,
            reason=reason,
            action="file_read_sensitive",
        )
    return check(operation, context=filepath)


def get_policy_summary() -> dict:
    """Mevcut policy ayarlarının özetini döndür."""
    allowed = [k for k, v in POLICY_TABLE.items() if v[1] == PolicyResult.ALLOWED]
    confirm = [k for k, v in POLICY_TABLE.items() if v[1] == PolicyResult.REQUIRES_CONFIRM]
    blocked = [k for k, v in POLICY_TABLE.items() if v[1] == PolicyResult.BLOCKED]
    return {
        "security_level": "HIGH",
        "mode": "interactive",
        "total_rules": len(POLICY_TABLE),
        "allowed_count": len(allowed),
        "requires_confirm_count": len(confirm),
        "blocked_count": len(blocked),
        "sensitive_patterns": len(SENSITIVE_PATTERNS),
    }
