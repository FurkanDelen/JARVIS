"""
JARVIS Inbox Watcher
=====================
Telegram botundan gelen mesajları izler ve VS Code'daki Cline'a iletir.

Nasıl çalışır:
  1. Bot telegram_inbox.json'a yeni görev yazar
  2. Bu watcher dosyayı izler, yeni görev görünce ekrana basar
  3. VS Code'daki Cline (sen) görevi alır ve çalıştırır
  4. Cline bitince send_result() çağrılır → Telegram'a bildirim gider

Kullanım:
  python jarvis_inbox_watcher.py

  Veya VS Code'da terminal açıp çalıştır — arka planda dinler.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from core.jarvis_paths import JARVIS_ROOT

# ── Dosya yolları ──────────────────────────────────────────────────────────
INBOX_FILE   = JARVIS_ROOT / "workspace" / "telegram_inbox.json"
DONE_FILE    = JARVIS_ROOT / "workspace" / "telegram_inbox_done.json"
RESULT_FILE  = JARVIS_ROOT / "workspace" / "telegram_result.json"

POLL_INTERVAL = 2  # saniye


def _log(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[WATCHER {ts}] {msg}", flush=True)


def _read_inbox() -> dict | None:
    """inbox.json'u oku. Yoksa veya bozuksa None döner."""
    try:
        if not INBOX_FILE.exists():
            return None
        data = json.loads(INBOX_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _read_done() -> str:
    """Son işlenen mesajın ID'sini döner."""
    try:
        if not DONE_FILE.exists():
            return ""
        data = json.loads(DONE_FILE.read_text(encoding="utf-8"))
        return data.get("last_id", "")
    except Exception:
        return ""


def _write_done(msg_id: str) -> None:
    """İşlenen mesajın ID'sini kaydet."""
    try:
        DONE_FILE.parent.mkdir(parents=True, exist_ok=True)
        DONE_FILE.write_text(
            json.dumps({"last_id": msg_id, "processed_at": datetime.now().isoformat()},
                       ensure_ascii=False),
            encoding="utf-8"
        )
    except Exception as e:
        _log(f"done yazma hatası: {e}")


def send_result(result_text: str, success: bool = True, msg_id: str = "") -> None:
    """
    Cline görevi tamamlayınca bu fonksiyonu çağır.
    Bot telegram_result.json'u izleyip Telegram'a gönderir.

    Örnek kullanım (Cline'dan):
        from jarvis_inbox_watcher import send_result
        send_result("Görev tamamlandı: dosya oluşturuldu.", success=True)
    """
    try:
        RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
        RESULT_FILE.write_text(
            json.dumps({
                "msg_id":    msg_id,
                "result":    result_text[:3000],
                "success":   success,
                "sent":      False,
                "created_at": datetime.now().isoformat(),
            }, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
        _log(f"Sonuç yazıldı → telegram_result.json")
    except Exception as e:
        _log(f"send_result hatası: {e}")


def watch() -> None:
    """
    Ana döngü — inbox'u izler.
    Yeni mesaj gelince terminale yazdırır (VS Code'daki Cline görür).
    """
    INBOX_FILE.parent.mkdir(parents=True, exist_ok=True)

    _log("=" * 50)
    _log("JARVIS Inbox Watcher başladı.")
    _log(f"İzlenen dosya: {INBOX_FILE}")
    _log("Telegram'dan mesaj bekleniyor...")
    _log("=" * 50)

    while True:
        try:
            inbox = _read_inbox()
            if inbox:
                msg_id   = inbox.get("id", "")
                message  = inbox.get("message", "").strip()
                chat_id  = inbox.get("chat_id", "")
                sent_at  = inbox.get("sent_at", "")

                last_done = _read_done()

                if msg_id and msg_id != last_done and message:
                    # ── Yeni mesaj! ──────────────────────────────────────
                    print("\n" + "=" * 60, flush=True)
                    print(f"📱 TELEGRAM'DAN YENİ MESAJ ({sent_at})", flush=True)
                    print("=" * 60, flush=True)
                    print(f"{message}", flush=True)
                    print("=" * 60, flush=True)
                    print("⏳ Cline çalışıyor...", flush=True)

                    # İşlendi olarak işaretle
                    _write_done(msg_id)

                    # Cline'ın otomatik pickup yapması için
                    # cline_task.txt'ye de yaz (VS Code Cline bunu okuyabilir)
                    _write_cline_task(message, msg_id, chat_id)

        except Exception as e:
            _log(f"Döngü hatası: {e}")

        time.sleep(POLL_INTERVAL)


def _write_cline_task(message: str, msg_id: str, chat_id: str) -> None:
    """
    Cline'ın okuyacağı görev dosyasını yaz.
    VS Code'daki Cline bu dosyayı otomatik pickup yapar.
    """
    task_file = JARVIS_ROOT / "workspace" / "cline_pending_task.txt"
    try:
        task_file.parent.mkdir(parents=True, exist_ok=True)
        task_file.write_text(
            f"TELEGRAM_MSG_ID={msg_id}\n"
            f"CHAT_ID={chat_id}\n"
            f"---\n"
            f"{message}\n",
            encoding="utf-8"
        )
        _log(f"Görev yazıldı → cline_pending_task.txt")
    except Exception as e:
        _log(f"cline_task yazma hatası: {e}")


if __name__ == "__main__":
    watch()
