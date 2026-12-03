"""
JARVIS CORE v2.2 - NaturalRouter
Turkce dogal dil girdisini analiz eder, intent belirler.
Tamamen LOCAL / RULE-BASED. LLM/API/Internet YOK.
"""

import re
from dataclasses import dataclass, field
from core.logger import log, log_blocked
from core.jarvis_paths import JARVIS_ROOT, USER_HOME
from core import local_settings
from core.policy import check, PolicyResult
from core.security_patterns import (
    check_nl_block, check_input_length, normalize_input,
    is_delete_intent, NL_BLOCK_PATTERNS
)


class Intent:
    FILE_LIST        = "FILE_LIST"
    FILE_READ        = "FILE_READ"
    FILE_SEARCH      = "FILE_SEARCH"
    FILE_INFO        = "FILE_INFO"
    SYSTEM_INFO      = "SYSTEM_INFO"
    EXECUTE_ALLOWED  = "EXECUTE_ALLOWED"
    PROJECT_INFO     = "PROJECT_INFO"
    MEMORY           = "MEMORY"
    UNKNOWN          = "UNKNOWN"
    BLOCKED          = "BLOCKED"
    CONFIRMATION_REQ = "CONFIRMATION_REQUIRED"


@dataclass
class NaturalResult:
    intent: str
    confidence: str
    agent: str
    action: str
    path: str = ""
    pattern: str = ""
    args: list = field(default_factory=list)
    blocked: bool = False
    block_reason: str = ""
    original: str = ""
    matched_rule: str = ""


# ── GÜVENLİK BLOCK — merkezi security_patterns.py'den gelir ─────────
# BLOCK_PATTERNS ve DELETE_PATTERNS artik security_patterns.py'de tanimli.
# Geriye donuk uyumluluk icin alias:
BLOCK_PATTERNS = NL_BLOCK_PATTERNS

# ── INTENT KURALLARI ─────────────────────────────────────────────────
INTENT_RULES = [
    # EXECUTE_ALLOWED — önce kontrol et (git status/branch spesifik)
    (["git status", "git durumu", "degisiklik var mi", "değişiklik var mı",
      "commit edilmemis", "commit edilmemiş", "git durumuna bak",
      "uncommitted", "staged"],
     Intent.EXECUTE_ALLOWED, "git status", "HIGH", "Executor"),

    (["git branch", "hangi branch", "mevcut branch", "aktif branch",
      "branch'tayım", "branchtayim", "hangi dalda"],
     Intent.EXECUTE_ALLOWED, "git branch --show-current", "HIGH", "Executor"),

    # SYSTEM_INFO — çok spesifik çoklu kelime kurallar
    (["python sürüm", "python surum", "python versiyon", "python kurulu",
      "hangi python", "python var mı", "python var mi"],
     Intent.SYSTEM_INFO, "python", "HIGH", "SystemAgent"),

    (["node sürüm", "node surum", "node versiyon", "node kurulu",
      "hangi node", "node var mı", "node kontrol"],
     Intent.SYSTEM_INFO, "node", "HIGH", "SystemAgent"),

    (["git sürüm", "git surum", "git versiyon", "git kurulu",
      "hangi git", "git var mı", "git var mi", "git kurulu mu"],
     Intent.SYSTEM_INFO, "git", "HIGH", "SystemAgent"),

    (["disk alan", "disk bilgi", "depolama", "storage",
      "ne kadar yer", "yer kaldı", "yer kaldi", "gb boş", "gb bos",
      "disk durumu", "disk kullanım"],
     Intent.SYSTEM_INFO, "disk", "HIGH", "SystemAgent"),

    (["env var", "ortam degisken", "ortam değişken",
      "sistem degisken", "environment variable", "çevre değişken"],
     Intent.SYSTEM_INFO, "env", "HIGH", "SystemAgent"),

    (["bulunduğum dizin", "bulundugum dizin", "aktif dizin",
      "mevcut dizin", "working dir", "şu an hangi dizin",
      "su an hangi dizin", "hangi dizindeyim"],
     Intent.SYSTEM_INFO, "cwd", "HIGH", "SystemAgent"),

    (["sistem bilgi", "sistem durumu", "sistem özeti", "sistem ozeti",
      "bilgisayar bilgi", "donanım bilgi", "donanim bilgi",
      "genel sistem", "sistem özeti göster"],
     Intent.SYSTEM_INFO, "summary", "HIGH", "SystemAgent"),

    # MEMORY — spesifik hafıza kelimeleri
    (["hatırlıyor musun", "hatirlıyor musun", "hatirliyor musun",
      "ne hatırlıyorsun", "ne hatirliyorsun",
      "beni tanıyor musun", "beni taniyor musun",
      "hatırla bunu", "hatirla bunu", "remember"],
     Intent.MEMORY, "recall", "HIGH", "MemoryAgent"),

    (["hafızanda neler", "hafizanda neler", "hafızanda ne var",
      "hafizanda ne var", "hafıza durumu", "hafiza durumu"],
     Intent.MEMORY, "recall", "HIGH", "MemoryAgent"),

    # PROJECT_INFO — spesifik proje isimleri
    (["goldbot", "linguaforge", "hafiza_sarayi", "hafıza sarayı",
      "english-game", "local-ai", "xauusd", "dilermetmir", "magazine"],
     Intent.PROJECT_INFO, "info", "HIGH", "ProjectManager"),

    (["proje bilgi", "proje durumu", "projeye bak", "projesine bak",
      "proje hakkında", "proje hakkinda", "project info"],
     Intent.PROJECT_INFO, "info", "HIGH", "ProjectManager"),

    # FILE_SEARCH — ara/bul + dosya/klasör bağlamı
    (["dosyaları bul", "dosyaları ara", "dosya ara", "dosya bul",
      ".py bul", ".md bul", ".json bul", "nerede bul",
      ".py ara", ".md ara", ".json ara", ".dart ara", ".js ara",
      "python dosya", "dart dosya", "hangi dosyalar var",
      "dosyaları nerede", "bul bana", "klasörde ara"],
     Intent.FILE_SEARCH, "search", "HIGH", "FileAgent"),

    # FILE_READ — oku/içerik
    (["dosyasını oku", "dosyayı oku", "içeriğini oku", "icerigini oku",
      "içeriğini göster", "icerigini goster", "ne yazıyor", "ne yaziyor",
      "dosya içeriği", "dosya icerigi"],
     Intent.FILE_READ, "read", "HIGH", "FileAgent"),

    # FILE_INFO — bilgi/detay (göster olmadan)
    (["hakkında bilgi", "hakkinda bilgi", "detaylarını göster",
      "detaylarini goster", "meta bilgi", "dosya boyutu",
      "ne zaman oluşturuldu", "ne zaman olusturuldu"],
     Intent.FILE_INFO, "info", "HIGH", "FileAgent"),

    # FILE_LIST — listele/içerik
    (["listele", "listesi", "içindekiler", "icindekiler",
      "neler var", "ne var", "klasörü listele", "klasoru listele",
      "dosyaları listele", "dosyalari listele",
      "içeriğini listele", "icerigini listele"],
     Intent.FILE_LIST, "list", "HIGH", "FileAgent"),
]

# ── YARDIMCI FONKSİYONLAR ────────────────────────────────────────────

KNOWN_PATHS = {
    "jarvis":        JARVIS_ROOT.as_posix(),
    "desktop":       (USER_HOME / "Desktop").as_posix(),
    "masaüstü":      (USER_HOME / "Desktop").as_posix(),
    "masaustu":      (USER_HOME / "Desktop").as_posix(),
    "belgeler":      (USER_HOME / "Documents").as_posix(),
    "documents":     (USER_HOME / "Documents").as_posix(),
    "home":          USER_HOME.as_posix(),
}
# personal project shortcuts live in config/local_settings.json (not in git)
KNOWN_PATHS.update(local_settings.project_aliases())

FILE_EXTENSIONS = [".py", ".md", ".json", ".txt", ".yaml", ".yml",
                   ".dart", ".js", ".html", ".css", ".mq5"]


def _extract_path(text: str) -> str:
    lower = text.lower()
    for key, path in KNOWN_PATHS.items():
        if key in lower:
            return path
    m = re.search(r'["\']([^"\']+)["\']', text)
    if m:
        return m.group(1)
    return ""


def _extract_pattern(text: str) -> str:
    lower = text.lower()
    for ext in FILE_EXTENSIONS:
        if ext in lower:
            return ext
    ext_map = {"python": ".py", "dart": ".dart", "javascript": ".js",
               "markdown": ".md", "json": ".json"}
    for word, ext in ext_map.items():
        if word in lower:
            return ext
    return ""


def _check_block(text: str) -> tuple[bool, str]:
    """Merkezi security_patterns.check_nl_block kullaniyor."""
    return check_nl_block(text)


def _check_delete(text: str) -> bool:
    """Merkezi security_patterns.is_delete_intent kullaniyor."""
    return is_delete_intent(text)


def _score_intent(text: str, keywords: list) -> int:
    lower = text.lower()
    return sum(1 for kw in keywords if kw in lower)


def analyze(user_input: str) -> NaturalResult:
    """Kullanici girdisini analiz et, NaturalResult don."""
    text = user_input.strip()
    lower = text.lower()

    # 1. Slash komutu → passthrough
    if text.startswith("/"):
        return NaturalResult(intent=Intent.UNKNOWN, confidence="HIGH",
            agent="CLI", action="passthrough",
            original=text, matched_rule="slash_command_passthrough")

    # 2. Security block
    blocked, reason = _check_block(lower)
    if blocked:
        log_blocked(action=f"natural_router: {text[:50]}", reason=reason)
        return NaturalResult(intent=Intent.BLOCKED, confidence="HIGH",
            agent="None", action="block",
            blocked=True, block_reason=reason,
            original=text, matched_rule="security_block")

    # 3. Silme → CONFIRMATION_REQUIRED
    if _check_delete(lower):
        log(action=f"natural_router.confirm: {text[:50]}",
            category="FILE", risk="HIGH", result="CONFIRM_REQ")
        return NaturalResult(intent=Intent.CONFIRMATION_REQ, confidence="HIGH",
            agent="None", action="delete_request",
            original=text, matched_rule="delete_pattern")

    # 4. Intent skorlama
    best_intent = Intent.UNKNOWN
    best_action = ""
    best_agent = "None"
    best_score = 0
    best_confidence = "LOW"
    best_rule = "no_match"

    for keywords, intent, action, confidence, agent in INTENT_RULES:
        score = _score_intent(lower, keywords)
        if score > best_score:
            best_score = score
            best_intent = intent
            best_action = action
            best_agent = agent
            best_confidence = confidence if score >= 2 else "MEDIUM"
            best_rule = f"{intent}(score={score})"

    # 5. Path ve pattern
    path = _extract_path(text)
    pattern = _extract_pattern(text) if best_intent in (
        Intent.FILE_SEARCH, Intent.FILE_LIST) else ""

    # 6. Policy kontrolu
    policy_map = {
        Intent.FILE_LIST: "file_read", Intent.FILE_READ: "file_read",
        Intent.FILE_SEARCH: "file_read", Intent.FILE_INFO: "file_read",
        Intent.SYSTEM_INFO: "read_only", Intent.EXECUTE_ALLOWED: "git_status",
        Intent.PROJECT_INFO: "file_read", Intent.MEMORY: "file_read",
    }
    decision = check(policy_map.get(best_intent, "read_only"))
    if decision.result == PolicyResult.BLOCKED:
        log_blocked(f"natural_router.policy: {text[:50]}", decision.reason)
        return NaturalResult(intent=Intent.BLOCKED, confidence="HIGH",
            agent="None", action="block",
            blocked=True, block_reason=decision.reason,
            original=text, matched_rule="policy_block")

    log(action=f"natural_router: '{text[:40]}' -> {best_intent}",
        category="GENERAL", risk="LOW", result="OK", detail=best_rule)

    return NaturalResult(intent=best_intent, confidence=best_confidence,
        agent=best_agent, action=best_action,
        path=path, pattern=pattern,
        original=text, matched_rule=best_rule)


def execute_natural(result: NaturalResult) -> dict:
    """NaturalResult'u ilgili agent'a yonlendir."""
    if result.blocked:
        return {"success": False, "blocked": True, "reason": result.block_reason}
    if result.intent == Intent.CONFIRMATION_REQ:
        return {"success": False, "confirmation_required": True,
                "message": "Bu islem onay gerektiriyor."}
    if result.intent == Intent.UNKNOWN:
        return {"success": False, "message": "Anlayamadim. /help yazin."}

    if result.intent in (Intent.FILE_LIST, Intent.FILE_READ,
                          Intent.FILE_SEARCH, Intent.FILE_INFO):
        from core.agents import dispatch_file
        path = result.path or JARVIS_ROOT.as_posix()
        op_map = {Intent.FILE_LIST: "list", Intent.FILE_READ: "read",
                  Intent.FILE_SEARCH: "search", Intent.FILE_INFO: "info"}
        op = op_map[result.intent]
        if op == "search":
            return dispatch_file(op, root=path, pattern=result.pattern)
        return dispatch_file(op, path=path)

    if result.intent == Intent.SYSTEM_INFO:
        from core.agents import dispatch_system
        return dispatch_system(result.action)

    if result.intent == Intent.EXECUTE_ALLOWED:
        from core.executor import run_allowed
        return run_allowed(result.action)

    if result.intent == Intent.PROJECT_INFO:
        from core.project_manager import get_project
        lower = result.original.lower()
        for name in ["goldbot", "linguaforge", "hafiza_sarayi", "english-game",
                     "local-ai", "xauusd_ict_bot", "dilermetmir_robot",
                     "magazine", "xauusd", "dilermetmir"]:
            if name.replace("_", " ").replace("-", " ") in lower or name in lower:
                p = get_project(name)
                if p:
                    return {"success": True, "project": p}
        return {"success": False, "message": "Proje bulunamadi."}

    if result.intent == Intent.MEMORY:
        from core.memory import list_keys
        keys = list_keys()
        return {"success": True, "keys": keys,
                "message": f"Hafizamda {len(keys)} kayit var."}

    return {"success": False, "message": f"Intent islenemiyor: {result.intent}"}