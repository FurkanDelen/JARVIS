# JARVIS — Cline Otomatik Görev Talimatları (örnek)

> Bu bir şablondur. Kendi bilgisayarında `AGENTS.md` adıyla kopyala ve `<JARVIS_KLASORU>`,
> `<PROJE_KLASORU>` yerlerine kendi yollarını yaz. Gerçek `AGENTS.md` git'e eklenmez.

Bu dosya VS Code'daki Cline tarafından her oturumda okunur.

---

## 📱 Telegram Entegrasyonu (ÖNEMLİ)

**Her görevi tamamladıktan sonra şunu yap:**

Eğer `<JARVIS_KLASORU>\workspace\tg_watching.json` dosyası varsa, görevi bitince aşağıdaki Python kodunu çalıştır:

```python
import json
from pathlib import Path
Path(r'<JARVIS_KLASORU>\workspace\tg_cline_result.json').write_text(
    json.dumps({"status": "done", "success": True, "result": "GÖREV_ÖZETİ_BURAYA"}, ensure_ascii=False),
    encoding='utf-8'
)
```

`GÖREV_ÖZETİ_BURAYA` yerine ne yaptığının kısa özetini yaz (max 500 karakter). Bu dosya yazılınca Telegram'a otomatik bildirim gider.

---

## 📋 Inbox Dosya Formatı

```json
{
  "id": "abc123",
  "chat_id": "<TELEGRAM_CHAT_ID>",
  "message": "kullanıcının yazdığı görev",
  "sent_at": "2026-10-30T13:00:00",
  "status": "pending"
}
```

---

## ✅ Görev Tamamlama Akışı

```
telegram_inbox.json okur
        ↓
status == "pending" → görevi çalıştır
        ↓
jarvis_send_result.py çalıştır (sonucu Telegram'a gönder)
        ↓
inbox status → "done" yap
```

---

## 🔧 Varsayılan Proje Dizini

`<PROJE_KLASORU>`

Görevde hedef dizin belirtilmemişse bu dizini kullan.

---

## 🛡️ Güvenlik

- Secret, token, API key hiçbir zaman loglara yazılmaz
- Sistem dosyalarına (Windows, Program Files) dokunma
- Silme işlemlerinde onay iste
