@echo off
REM JARVIS Telegram Daemon — Windows Startup Installer
REM Windows girişinde Telegram daemon'ını otomatik başlatmak için kayıt yapar.
REM Gizli bilgiler bu dosyaya veya registry'e yazılmaz — sadece env var'dan okunur.
REM Tekrar çalıştırmak güvenlidir (mevcut kaydın üzerine yazar).

cd /d "%~dp0"

set STARTUP_KEY=HKCU\Software\Microsoft\Windows\CurrentVersion\Run
set STARTUP_NAME=JARVISTelegramDaemon

REM Gerçek JARVIS dizini — %~dp0 her zaman \ ile biter, sonundakini kaldır
set JARVIS_DIR=%~dp0
if "%JARVIS_DIR:~-1%"=="\" set JARVIS_DIR=%JARVIS_DIR:~0,-1%

echo [JARVIS] Telegram daemon Windows baslangic kaydi ekleniyor...
echo [JARVIS] Dizin: %JARVIS_DIR%

REM Python winreg ile güvenli yaz (tırnak kaçışlama sorununu önler)
python -X utf8 jarvis_telegram_register.py "%JARVIS_DIR%"

if %ERRORLEVEL%==0 (
    echo.
    echo [JARVIS] BASARILI: Telegram daemon bir sonraki Windows girisinde otomatik baslayacak.
    echo.
    echo [JARVIS] NOT: Asagidaki ortam degiskenlerinin Kullanici ortam degiskeni
    echo [JARVIS]      olarak tanimli olmasi gerekir:
    echo [JARVIS]        JARVIS_TELEGRAM_BOT_TOKEN
    echo [JARVIS]        JARVIS_TELEGRAM_CHAT_ID
    echo.
    echo [JARVIS] Kaydi dogrulamak icin:
    echo [JARVIS]   reg query "%STARTUP_KEY%" /v "%STARTUP_NAME%"
    echo.
    echo [JARVIS] Kaydi kaldirmak icin:
    echo [JARVIS]   reg delete "%STARTUP_KEY%" /v "%STARTUP_NAME%" /f
) else (
    echo.
    echo [JARVIS] HATA: Registry kaydi eklenemedi. Hata kodu: %ERRORLEVEL%
    echo [JARVIS] Yonetici olarak calistirmayi deneyin.
    pause
    exit /b 1
)

echo.
echo [JARVIS] Daemon'i simdi manuel baslatmak icin:
echo [JARVIS]   jarvis_telegram_start.bat
echo.
pause