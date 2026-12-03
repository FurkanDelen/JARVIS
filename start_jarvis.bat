@echo off
cd /d "%~dp0"

REM Ollama serve'i arka planda başlat
tasklist /FI "IMAGENAME eq ollama.exe" 2>NUL | find /I /N "ollama.exe" >NUL
if "%ERRORLEVEL%"=="1" (
    echo Ollama baslatiliyor...
    start /B "" ollama serve
    timeout /t 5 /nobreak >NUL
)

REM JARVIS botu başlat
pythonw jarvis_telegram_bot.py
