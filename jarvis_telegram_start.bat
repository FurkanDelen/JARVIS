@echo off
REM JARVIS Telegram Daemon Launcher
REM Telegram botunu arka planda baslatir. Credentials sadece env var'dan okunur.

cd /d "%~dp0"

if "%JARVIS_TELEGRAM_BOT_TOKEN%"=="" (
    echo [HATA] JARVIS_TELEGRAM_BOT_TOKEN ortam degiskeni ayarlanmamis.
    echo Lutfen bu scripti calistirmadan once ayarlayin.
    pause
    exit /b 1
)

REM Duplicate process koruması: zaten calisiyorsa baslatma
tasklist /FI "WINDOWTITLE eq JARVIS Telegram Daemon" 2>nul | find /I "cmd.exe" >nul
if not errorlevel 1 (
    echo [JARVIS] Telegram daemon zaten calisiyor. Yeni pencere acilmadi.
    echo [JARVIS] Durumu gormek icin Telegram'dan /durum yazin.
    exit /b 0
)

echo [JARVIS] Telegram daemon baslatiliyor...
start "JARVIS Telegram Daemon" cmd /k python jarvis_telegram_bot.py

echo [JARVIS] Telegram daemon penceresi acildi.
echo [JARVIS] Bu terminal diger JARVIS komutlari icin kullanilabilir.
echo [JARVIS] Durumu Telegram'dan /durum komutuyla sorgulayabilirsiniz.
