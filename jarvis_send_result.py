"""
JARVIS — Cline Görev Sonucu Gönderici
======================================
VS Code'daki Cline bu scripti çalıştırarak görevi tamamlandığında
Telegram'a bildirim gönderir.

Kullanım (Cline terminal'den çalıştırır):
    python jarvis_send_result.py "Görev tamamlandı: X yapıldı." --success
    python jarvis_send_result.py "Hata oluştu: Y." --fail

Veya Python'dan import edip:
    from jarvis_send_result import notify_done, notify_fail
    notify_done("Uygulama başarıyla derlendi.")
    notify_fail("Test hatası: 3 test başarısız.")
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from core.jarvis_paths import JARVIS_ROOT

INBOX_FILE   = JARVIS_ROOT / "workspace" / "telegram_inbox.json"
RESULT_FILE  = JARVIS_ROOT / "workspace" / "telegram_result.json"


def _read_inbox_chat_id() -> str:
    """Mevcut inbox'tan chat_id'yi al (bildirim kime gidecek)."""
    try:
        if INBOX_FILE.exists():
            data = json.loads(INBOX_FILE.read_text(encoding="utf-8"))
            return data.get("chat_id", "")
    except Exception:
        pass
    # Fallback: env var'dan al
    import os
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val, _ = winreg.QueryValueEx(k, "JARVIS_TELEGRAM_CHAT_ID")
            return str(val).strip()
    except Exception:
        pass
    return os.environ.get("JARVIS_TELEGRAM_CHAT_ID", "").strip()


def _read_inbox_msg_id() -> str:
    try:
        if INBOX_FILE.exists():
            data = json.loads(INBOX_FILE.read_text(encoding="utf-8"))
            return data.get("id", "")
    except Exception:
        pass
    return ""


def _write_result(result_text: str, success: bool) -> bool:
    """telegram_result.json'a yaz — bot bunu okuyup Telegram'a gönderir."""
    try:
        RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
        chat_id = _read_inbox_chat_id()
        msg_id  = _read_inbox_msg_id()

        data = {
            "msg_id":     msg_id,
            "chat_id":    chat_id,
            "result":     result_text[:3000],
            "success":    success,
            "sent":       False,
            "created_at": datetime.now().isoformat(),
        }
        tmp = RESULT_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(RESULT_FILE)
        print(f"[JARVIS] ✅ Sonuç yazıldı → telegram_result.json (success={success})", flush=True)
        return True
    except Exception as e:
        print(f"[JARVIS] ❌ Sonuç yazılamadı: {e}", flush=True)
        return False


def notify_done(message: str = "Görev tamamlandı.") -> bool:
    """
    Görevi başarıyla tamamladığında çağır.
    Bot Telegram'a '✅ Cline Görevi Tamamlandı' mesajı gönderir.
    """
    return _write_result(message, success=True)


def notify_fail(message: str = "Görev başarısız oldu.") -> bool:
    """
    Görev başarısız olduğunda çağır.
    Bot Telegram'a '❌ Cline Görevi Tamamlandı' mesajı gönderir.
    """
    return _write_result(message, success=False)


# ── CLI kullanımı ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="JARVIS Telegram sonuç bildirici")
    parser.add_argument("message", nargs="?", default="Görev tamamlandı.",
                        help="Telegram'a gönderilecek sonuç mesajı")
    parser.add_argument("--success", action="store_true", default=True,
                        help="Görev başarılı (varsayılan)")
    parser.add_argument("--fail",    action="store_true", default=False,
                        help="Görev başarısız")
    args = parser.parse_args()

    success = not args.fail
    ok = _write_result(args.message, success=success)
    sys.exit(0 if ok else 1)
