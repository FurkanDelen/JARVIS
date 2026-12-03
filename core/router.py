"""
JARVIS CORE v2.0 - Router
Kullanıcı komutunu analiz eder ve uygun kategoriye yönlendirir.
Şimdilik kural tabanlı çalışır; AI kullanmaz.
"""

import re
from dataclasses import dataclass
from core.logger import log


@dataclass
class RouteResult:
    category: str        # FILE | CODE | PROJECT | SYSTEM | GIT | RESEARCH | MEMORY | UNKNOWN
    confidence: str      # HIGH | MEDIUM | LOW
    matched_rule: str
    original_input: str
    args: list[str]


# ─── YÖNLENDİRME KURALLARI ──────────────────────────────────────────
# Her kural: (pattern_listesi, kategori, confidence)

ROUTING_RULES: list[tuple[list[str], str, str]] = [
    # GIT
    (["git", "commit", "push", "pull", "branch", "merge",
      "repository", "repo", "clone", "stash", "diff", "gitignore"],
     "GIT", "HIGH"),

    # FILE
    (["dosya", "klasör", "dizin", "oluştur", "sil", "taşı", "kopyala",
      "listele", "oku", "file", "folder", "directory", "create",
      "delete", "move", "copy", "read", "open", "yaz"],
     "FILE", "HIGH"),

    # CODE
    (["kod", "hata", "bug", "fix", "düzelt", "yaz", "fonksiyon",
      "class", "import", "python", "javascript", "dart", "flutter",
      "refactor", "debug", "compile", "syntax", "code", "script",
      "mql5", "gdscript", "html", "css"],
     "CODE", "HIGH"),

    # PROJECT
    (["proje", "project", "linguaforge", "goldbot", "hafiza",
      "english-game", "local-ai", "xauusd", "dilermetmir",
      "magazine", "hafıza", "tarama", "scan", "keşfet"],
     "PROJECT", "HIGH"),

    # SYSTEM
    (["sistem", "system", "servis", "service", "process", "işlem",
      "başlat", "durdur", "start", "stop", "powershell", "terminal",
      "cmd", "kurulum", "install", "kur", "ram", "cpu", "disk"],
     "SYSTEM", "HIGH"),

    # MEMORY
    (["hafıza", "memory", "hatırla", "remember", "unut", "forget",
      "recall", "bağlam", "context", "önceki", "previous",
      "ne hatırlıyorsun", "biliyorsun", "hatirliyorsun",
      "hatirla", "hatırlıyor", "hatirlıyor", "unutma"],
     "MEMORY", "HIGH"),

    # RESEARCH
    (["araştır", "bul", "search", "research", "nedir", "nasıl",
      "açıkla", "explain", "what is", "how to", "dökümantasyon",
      "documentation", "öğren", "learn"],
     "RESEARCH", "HIGH"),
]

# CLI komutlarından kategori eşlemesi
COMMAND_CATEGORY_MAP = {
    "/help":     "GENERAL",
    "/status":   "GENERAL",
    "/projects": "PROJECT",
    "/project":  "PROJECT",
    "/memory":   "MEMORY",
    "/remember": "MEMORY",
    "/forget":   "MEMORY",
    "/logs":     "GENERAL",
    "/agents":   "GENERAL",
    "/policy":   "GENERAL",
    "/scan":     "PROJECT",
    "/exit":     "GENERAL",
    # v2.1
    "/file":     "FILE",
    "/system":   "SYSTEM",
    "/exec":     "SYSTEM",
}


def route(user_input: str) -> RouteResult:
    """
    Kullanıcı girdisini analiz et ve kategori belirle.

    Args:
        user_input: Kullanıcının yazdığı metin

    Returns:
        RouteResult
    """
    raw = user_input.strip()
    lower = raw.lower()
    tokens = re.split(r"[\s,./]+", lower)

    # 1. CLI komutu mu?
    if raw.startswith("/"):
        cmd = raw.split()[0].lower()
        args = raw.split()[1:] if len(raw.split()) > 1 else []
        category = COMMAND_CATEGORY_MAP.get(cmd, "UNKNOWN")
        result = RouteResult(
            category=category,
            confidence="HIGH",
            matched_rule=f"cli_command:{cmd}",
            original_input=raw,
            args=args,
        )
        log(action=f"route: {cmd} → {category}", category="GENERAL",
            risk="LOW", result="OK", detail=f"CLI command")
        return result

    # 2. Kural tabanlı eşleştirme
    best_category = "UNKNOWN"
    best_confidence = "LOW"
    best_rule = "no_match"
    best_score = 0

    for keywords, category, confidence in ROUTING_RULES:
        score = sum(1 for kw in keywords if kw in lower or kw in tokens)
        if score > best_score:
            best_score = score
            best_category = category
            best_confidence = confidence if score >= 2 else "MEDIUM"
            best_rule = f"keyword_match:{category}(score={score})"

    result = RouteResult(
        category=best_category,
        confidence=best_confidence,
        matched_rule=best_rule,
        original_input=raw,
        args=[],
    )
    log(action=f"route: '{raw[:40]}' → {best_category}",
        category="GENERAL", risk="LOW", result="OK",
        detail=best_rule)
    return result


def route_summary(result: RouteResult) -> str:
    """RouteResult'ı insan okunabilir özete dönüştür."""
    return (
        f"Kategori  : {result.category}\n"
        f"Güven     : {result.confidence}\n"
        f"Eşleşme   : {result.matched_rule}\n"
        f"Girdi     : {result.original_input}"
    )