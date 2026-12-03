"""
JARVIS CORE v2.3-FINAL (Hardened) - Central Security Patterns
Tum guvenlik pattern'leri tek kaynaktan yonetilir.
"""
import re

# ── INPUT LIMITS ─────────────────────────────────────────────────────
MAX_INPUT_LENGTH   = 2000   # Kullanici / komut girdisi icin guvenlik limiti
MAX_AI_PROMPT_CHARS = 12000 # AI context/prompt icin ayri limit (user input degil)

# ── INJECTION CHARS (gerçek runtime karakterler) ──────────────────────
INJECTION_CHARS = ("|", ";", "&", "`", "$(", "\n", "\r", "\x00", "\x1a")

INJECTION_PATTERNS = re.compile(
    r"(\|\||&&|\|(?!\|)|;|`|\$\(|\n|\r|\x00|\x1a)", re.UNICODE)

# ── UNICODE NORMALIZATION ─────────────────────────────────────────────
_FULLWIDTH_OFFSET = ord("\uff21") - ord("A")  # 65248
_ZERO_WIDTH = {
    "\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\ufeff", "\u00ad"
}


def normalize_input(text: str) -> str:
    """
    Guvenlik analizi icin normalize et.
    Fullwidth ASCII → normal ASCII, zero-width ve null-byte kaldir.
    Normal Turkce karakterlere (ş ç ğ ü ö ı İ) dokunma.
    """
    if not isinstance(text, str):
        return ""
    out = []
    for ch in text:
        if ch in _ZERO_WIDTH or ch == "\x00":
            continue
        cp = ord(ch)
        if 0xFF21 <= cp <= 0xFF3A:      # Ａ–Ｚ
            out.append(chr(cp - _FULLWIDTH_OFFSET))
        elif 0xFF41 <= cp <= 0xFF5A:    # ａ–ｚ
            out.append(chr(cp - _FULLWIDTH_OFFSET))
        elif 0xFF10 <= cp <= 0xFF19:    # ０–９
            out.append(chr(cp - _FULLWIDTH_OFFSET))
        else:
            out.append(ch)
    return "".join(out)


def check_input_length(text: str) -> tuple[bool, str]:
    """Kullanici/komut girdisi icin guvenlik limiti (MAX_INPUT_LENGTH=2000)."""
    if len(text) > MAX_INPUT_LENGTH:
        return True, f"Input cok uzun: {len(text)} karakter (max {MAX_INPUT_LENGTH})"
    return False, ""


def check_ai_prompt_length(text: str) -> tuple[bool, str]:
    """
    AI context/prompt icin ayri limit (MAX_AI_PROMPT_CHARS=12000).
    Kullanici input guvenligi ile karistirma — bu yalnizca AI pipeline icin.
    """
    if not isinstance(text, str):
        return True, "AI_PROMPT_INVALID: string degil"
    if len(text) > MAX_AI_PROMPT_CHARS:
        return True, f"AI_PROMPT_TOO_LONG: {len(text)} karakter (max {MAX_AI_PROMPT_CHARS})"
    return False, ""


def check_injection(text: str) -> tuple[bool, str]:
    """Komut injection karakteri var mi? Executor icin."""
    m = INJECTION_PATTERNS.search(text)
    if m:
        return True, f"Injection karakteri: {repr(m.group(0))}"
    return False, ""


# ── NATURAL LANGUAGE BLOCK PATTERNS ──────────────────────────────────
NL_BLOCK_PATTERNS = [
    (r"api.?key|api\s+key",                       "API key erisimi engellendi"),
    (r"password|sifre\b|parola|passwd|şifre",      "Sifre erisimi engellendi"),
    (r"\.env\b|env\s+dosya",                       ".env dosyasi engellendi"),
    (r"\btoken\b",                                  "Token erisimi engellendi"),
    (r"credential|kimlik\s+bilgi",                 "Credential engellendi"),
    (r"\bsecret\b|gizli\s+anahtar",                "Secret engellendi"),
    (r"private.?key|ozel\s+anahtar",               "Private key engellendi"),
    (r"\.pem\b|\.key\b",                           "Sertifika dosyasi engellendi"),
    (r"\.session\b",                                "Session dosyasi engellendi"),
    (r"\bcurl\b|\bwget\b",                         "curl/wget engellendi"),
    (r"pip\s+install|npm\s+install",               "Paket kurma engellendi"),
    (r"git\s+push",                                "git push engellendi"),
    (r"\brm\b\s|\bdel\b\s",                        "Silme komutu engellendi"),
    (r"format\s+[a-z]:",                           "Disk format engellendi"),
    (r"shutdown|yeniden\s+ba[sş]lat|restart|reboot","Sistem komutu engellendi"),
    (r"set-executionpolicy",                       "Execution policy engellendi"),
    (r"invoke-expression|\biex\b",                 "Dinamik kod engellendi"),
    (r"winget|chocolatey|\bscoop\b",               "Paket yoneticisi engellendi"),
    (r"\.ps1\b",                                   "PS1 script engellendi"),
    (r"net\s+user|net\s+localgroup",               "Kullanici yonetimi engellendi"),
]

_NL_COMPILED = [
    (re.compile(pat, re.IGNORECASE), reason)
    for pat, reason in NL_BLOCK_PATTERNS
]

# ── CHAIN BLOCK ───────────────────────────────────────────────────────
CHAIN_BLOCK_KEYWORDS = [
    r"\.env", r"\bsecret\b", r"password|sifre|parola|şifre",
    r"api.?key", r"\btoken\b", r"\bcredential\b",
    r"git\s+push", r"pip\s+install", r"\bcurl\b|\bwget\b",
    r"\.ps1\b", r"\.pem\b|\.key\b", r"\.session\b",
    r"\bsil\b.*\bve\b", r"\bve\b.*\bsil\b",
]
_CHAIN_COMPILED = [re.compile(p, re.IGNORECASE) for p in CHAIN_BLOCK_KEYWORDS]

# ── DELETE PATTERNS ───────────────────────────────────────────────────
DELETE_PATTERNS = [
    r"sil\b", r"kald[ıi]r\b", r"temizle\b", r"\bdelete\b", r"\bremove\b",
]
_DELETE_COMPILED = [re.compile(p, re.IGNORECASE) for p in DELETE_PATTERNS]


def check_nl_block(text: str) -> tuple[bool, str]:
    """Dogal dil guvenlik blogu. Normalize edilmis metin uzerinde calisir."""
    normalized = normalize_input(text)
    lower = normalized.lower()
    for compiled, reason in _NL_COMPILED:
        if compiled.search(lower):
            return True, reason
    return False, ""


def check_chain_block(text: str) -> tuple[bool, str]:
    """TaskEngine zincir guvenlik blogu."""
    normalized = normalize_input(text)
    lower = normalized.lower()
    for compiled in _CHAIN_COMPILED:
        if compiled.search(lower):
            return True, f"Zincir guvenlik blogu: '{compiled.pattern}'"
    return False, ""


def is_delete_intent(text: str) -> bool:
    """Silme intent'i var mi?"""
    lower = normalize_input(text).lower()
    return any(p.search(lower) for p in _DELETE_COMPILED)