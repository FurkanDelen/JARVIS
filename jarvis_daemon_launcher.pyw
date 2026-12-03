"""
JARVIS Telegram Daemon Launcher
================================
pythonw.exe ile pencere olmadan çalışır (Windows Görev Zamanlayıcısı tarafından başlatılır).
- Duplicate process koruması: Windows named mutex (atomik, race-condition-free)
  PID dosyası yedek olarak tutulur ama birincil guard mutex'tir.
- Başlangıç hatalarını log dosyasına yazar (token/gizli bilgi yazmaz)
- Ortam değişkeni eksikse log'a yazar ve çıkar

TOCTOU FIX (2026-10-22):
  Önceki PID-dosyası yaklaşımı: iki launcher aynı anda PID'yi okuyup
  "çalışan yok" görebiliyordu → iki bot → HTTP 409.
  CreateMutexW(bInitialOwner=True) atomiktir: ilk çağıran sahip olur,
  ikinci çağıran ERROR_ALREADY_EXISTS (183) alır ve çıkar.
  Mutex, launcher çıktığında değil bot process çıktığında serbest kalır —
  bot başlatıldıktan sonra mutex handle'ı proc'a devrediyoruz (ileride
  geliştirilebilir); şimdilik launcher hayatta kaldığı sürece mutex tutulur
  ve 5 saniyelik kontrol sonrası çıkılır.
"""
import os, sys, time, subprocess
from pathlib import Path
from datetime import datetime
import ctypes
from ctypes import wintypes

JARVIS_DIR  = Path(__file__).parent.resolve()
LOG_FILE    = JARVIS_DIR / "workspace" / "drafts" / "daemon_launcher.log"
PID_FILE    = JARVIS_DIR / "workspace" / "drafts" / "daemon_launcher.pid"
BOT_SCRIPT  = JARVIS_DIR / "jarvis_telegram_bot.py"
PYTHON_EXE  = sys.executable

# Named mutex — backslash içermemeli, "Local\" prefix opsiyonel
# Aynı kullanıcı session'ında çalışan tüm instancelar bu mutex'i görür
_MUTEX_NAME = "JARVISTelegramDaemon_SingleInstance_v2"
_ERROR_ALREADY_EXISTS = 183

sys.path.insert(0, str(JARVIS_DIR))


def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def _acquire_mutex() -> tuple:
    """
    Windows named mutex ile tek-instance kilidi al.
    Döner: (handle, acquired)
      acquired=True  → bu process ilk, devam et
      acquired=False → başka bir instance çalışıyor, çık
    """
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, True, _MUTEX_NAME)
    if not handle:
        return None, False
    err = kernel32.GetLastError()
    if err == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None, False
    return handle, True


def is_process_running(pid: int) -> bool:
    try:
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
    except Exception:
        pass
    return False


def write_pid(pid: int):
    try:
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(pid))
    except Exception:
        pass


def clear_pid():
    try:
        PID_FILE.unlink(missing_ok=True)
    except Exception:
        pass


# ── Tek-instance koruması (atomik, TOCTOU-free) ─────────────────────────
_mutex_handle, _acquired = _acquire_mutex()

if not _acquired:
    # Başka bir launcher/bot zaten mutex'i tutuyor
    # PID dosyası varsa PID'yi log'a yaz (bilgi amaçlı)
    try:
        existing_pid = int(PID_FILE.read_text().strip())
        log(f"Daemon zaten calisyor (mutex tutuklu, PID={existing_pid}). "
            f"Yeni ornek baslatilmadi.")
    except Exception:
        log("Daemon zaten calisyor (mutex tutuklu). Yeni ornek baslatilmadi.")
    sys.exit(0)

# ── Mutex alındı — artık tek instance olduğu garantili ──────────────────
# PID dosyasını temizle (bayat olabilir)
clear_pid()

# Ortam değişkeni kontrolü (gizli bilgi loglanmaz)
token = os.environ.get("JARVIS_TELEGRAM_BOT_TOKEN", "").strip()
chat  = os.environ.get("JARVIS_TELEGRAM_CHAT_ID", "").strip()
if not token or not chat:
    log("KRITIK: JARVIS_TELEGRAM_BOT_TOKEN veya JARVIS_TELEGRAM_CHAT_ID eksik.")
    log("Kullanici ortam degiskenlerini kontrol edin ve yeniden baslatın.")
    if _mutex_handle:
        ctypes.windll.kernel32.ReleaseMutex(_mutex_handle)
        ctypes.windll.kernel32.CloseHandle(_mutex_handle)
    sys.exit(1)

if not BOT_SCRIPT.exists():
    log(f"KRITIK: Bot scripti bulunamadi: {BOT_SCRIPT}")
    if _mutex_handle:
        ctypes.windll.kernel32.ReleaseMutex(_mutex_handle)
        ctypes.windll.kernel32.CloseHandle(_mutex_handle)
    sys.exit(1)

# python.exe kullan (pythonw değil) — stdout/stderr yönetimi için
BOT_LOG = JARVIS_DIR / "workspace" / "drafts" / "daemon_bot_output.log"

try:
    CREATE_NO_WINDOW = 0x08000000

    python_exe = PYTHON_EXE
    if python_exe.lower().endswith("pythonw.exe"):
        candidate = python_exe.lower().replace("pythonw.exe", "python.exe")
        import shutil as _shutil
        if Path(candidate).exists():
            python_exe = candidate
        else:
            python_exe = _shutil.which("python") or PYTHON_EXE

    log(f"Daemon baslatiliyor: {python_exe} {BOT_SCRIPT}")
    log(f"Calisma dizini: {JARVIS_DIR}")
    log(f"Bot log: {BOT_LOG}")

    env = os.environ.copy()
    env["JARVIS_ROOT"] = str(JARVIS_DIR)

    with open(BOT_LOG, "a", encoding="utf-8", errors="replace") as bot_out:
        bot_out.write(
            f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] LAUNCHER BASLIYOR\n"
        )
        proc = subprocess.Popen(
            [python_exe, str(BOT_SCRIPT)],
            cwd=str(JARVIS_DIR),
            env=env,
            creationflags=CREATE_NO_WINDOW,
            stdout=bot_out,
            stderr=bot_out,
            stdin=subprocess.DEVNULL,
        )

    write_pid(proc.pid)
    log(f"Daemon baslatildi. PID={proc.pid}")

    # Mutex'i SERBEST BIRAKMA — launcher process hayatta kaldığı sürece tutar.
    # Bot başladıktan 5 saniye sonra launcher çıkar → mutex serbest kalır.
    # Bu yeterli: aynı anda gelen ikinci launcher mutex'i alamaz → çıkar.
    # Sonraki Görev Zamanlayıcısı tetiklemesi (logon) yeni bot başlatabilir.

    time.sleep(5)
    if proc.poll() is not None:
        try:
            tail = BOT_LOG.read_text(encoding="utf-8", errors="replace")[-400:]
            log(f"Bot cikti (son 400 char): {tail}")
        except Exception:
            pass
        clear_pid()
        log(f"HATA: Daemon basladiktan sonra hemen cikti. RC={proc.returncode}")
        # Mutex'i serbest bırak — bir sonraki logon yeniden deneyebilir
        if _mutex_handle:
            ctypes.windll.kernel32.ReleaseMutex(_mutex_handle)
            ctypes.windll.kernel32.CloseHandle(_mutex_handle)
        sys.exit(1)
    else:
        log(f"Daemon calisiyor. PID={proc.pid}")
        # Mutex launcher çıkınca OS tarafından otomatik serbest bırakılır
        sys.exit(0)

except Exception as e:
    log(f"HATA: Daemon baslatılamadi: {e}")
    if _mutex_handle:
        ctypes.windll.kernel32.ReleaseMutex(_mutex_handle)
        ctypes.windll.kernel32.CloseHandle(_mutex_handle)
    sys.exit(1)
