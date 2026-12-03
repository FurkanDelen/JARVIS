# JARVIS Telegram Bildirim Sistemi

## Kurulum

JARVIS tamamlandığında Telegram bildirimi alabilmek için iki environment variable gerekir.

### 1. Telegram Bot Oluşturma

1. Telegram'da `@BotFather`'a git
2. `/newbot` yaz, bot adı ver
3. BotFather sana bir **token** verecek (örnek: `1234567890:ABCdef...`)
4. Botuna bir mesaj gönder (bot seni tanıması için)
5. `https://api.telegram.org/bot<TOKEN>/getUpdates` adresine git → `chat.id` değerini al

### 2. Environment Variables Ayarlama

#### Windows — Kalıcı (System Environment Variables)

PowerShell (Admin):
```powershell
[System.Environment]::SetEnvironmentVariable("JARVIS_TELEGRAM_BOT_TOKEN", "YOUR_TOKEN_HERE", "User")
[System.Environment]::SetEnvironmentVariable("JARVIS_TELEGRAM_CHAT_ID", "YOUR_CHAT_ID_HERE", "User")
```
Sonra PowerShell'i kapatıp yeniden aç.

#### Windows — Geçici (sadece bu session)

```powershell
$env:JARVIS_TELEGRAM_BOT_TOKEN = "YOUR_TOKEN_HERE"
$env:JARVIS_TELEGRAM_CHAT_ID   = "YOUR_CHAT_ID_HERE"
```
Ardından hemen JARVIS'i başlat:
```powershell
cd <JARVIS klasörü>
& 'C:\Program Files\Python311\python.exe' start_silver_bullet_v3.py
```

### 3. Doğrulama

```powershell
cd <JARVIS klasörü>
& 'C:\Program Files\Python311\python.exe' -c "from core.telegram_notifier import status; import json; print(json.dumps(status(), indent=2))"
```

Beklenen çıktı:
```json
{
  "configured": true,
  "token_present": true,
  "chat_id_present": true
}
```

## Bildirim Tipleri

| Durum | Mesaj |
|-------|-------|
| ✅ COMPLETED | 🚀 JARVIS PROJECT COMPLETED — proje adı, ID, süre, iterasyon, sonuçlar |
| ❌ FAILED | ❌ JARVIS PROJECT FAILED — hata, iterasyon, state |
| ⚠️ INTERVENTION | ⚠️ JARVIS HUMAN INTERVENTION REQUIRED — neden, iterasyon |

## Güvenlik

- Token ve Chat ID **asla** loglara, raporlara veya koda yazılmaz
- Telegram mesajlarında API key, password veya secret bilgisi yer almaz
- Credentials yoksa JARVIS sessizce devam eder (hiç hata vermez)
- Duplicate notification prevention: aynı proje için 1 kez gönderilir
- Crash/restart sonrası spam gönderilmez

## Test

```powershell
cd <JARVIS klasörü>
& 'C:\Program Files\Python311\python.exe' -m pytest tests/test_telegram_notifier.py -v
```

E2E test (gerçek Telegram — credentials gerekli):
```powershell
$env:JARVIS_TELEGRAM_BOT_TOKEN = "YOUR_TOKEN"
$env:JARVIS_TELEGRAM_CHAT_ID   = "YOUR_CHAT_ID"
& 'C:\Program Files\Python311\python.exe' -m pytest tests/test_telegram_notifier.py::TestTelegramE2E -v
```
