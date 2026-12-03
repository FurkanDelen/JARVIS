"""
JARVIS Telegram Daemon — Windows Gorev Zamanlayicisi Kaydedici
jarvis_telegram_install.bat tarafından çağrılır.
Kullanım: python jarvis_telegram_register.py [JARVIS_DIR]
Gizli bilgi yazmaz. Tekrar çalıştırmak güvenlidir.

Yöntem: Görev Zamanlayıcısı (schtasks)
- Run key yerine daha güvenilir
- Oturum açışında tetiklenir
- pythonw.exe ile pencere açmadan çalışır
- Yönetici izni gerektirmez (HKCU görevi)
"""
import sys, subprocess, shutil, os
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TASK_PATH  = "\\JARVIS"
TASK_NAME  = "TelegramDaemon"
TASK_FULL  = f"{TASK_PATH}\\{TASK_NAME}"
TASK_ROOT  = "JARVISTelegramDaemon"  # fallback: root'ta düz görev

# JARVIS dizini
if len(sys.argv) > 1:
    jarvis_dir = Path(sys.argv[1].rstrip("\\")).resolve()
else:
    jarvis_dir = Path(__file__).parent.resolve()

launcher   = jarvis_dir / "jarvis_daemon_launcher.pyw"
pythonw    = shutil.which("pythonw") or shutil.which("pythonw.exe")

# pythonw bulunamazsa python kullan (pencere açılır ama çalışır)
if not pythonw:
    pythonw = shutil.which("python") or sys.executable
    print(f"[UYARI] pythonw bulunamadi, python kullaniliyor: {pythonw}")
else:
    print(f"[JARVIS] pythonw: {pythonw}")

print(f"[JARVIS] JARVIS dizini: {jarvis_dir}")
print(f"[JARVIS] Launcher    : {launcher}")
print(f"[JARVIS] Gorev adi   : {TASK_FULL}")
print()

if not launcher.exists():
    print(f"[HATA] Launcher dosyasi bulunamadi: {launcher}")
    sys.exit(1)

# Mevcut görevi sil (her iki isimde — duplicate önleme)
for tn in [TASK_FULL, TASK_ROOT]:
    del_r = subprocess.run(
        ["schtasks", "/delete", "/tn", tn, "/f"],
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if del_r.returncode == 0:
        print(f"[JARVIS] Mevcut gorev silindi: {tn}")

# XML tabanlı görev tanımı — schtasks /create ile doğrudan parametre yerine
# XML kullanmak tırnak sorunlarını önler
task_xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>JARVIS Telegram Daemon - otomatik baslangic</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{os.environ.get('USERNAME', '')}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{pythonw}</Command>
      <Arguments>"{launcher}"</Arguments>
      <WorkingDirectory>{jarvis_dir}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>"""

# XML dosyasını geçici olarak yaz
xml_path = jarvis_dir / "workspace" / "drafts" / "_task_tmp.xml"
xml_path.parent.mkdir(parents=True, exist_ok=True)
xml_path.write_text(task_xml, encoding="utf-16")

# 1. Deneme: alt klasörle (\JARVIS\TelegramDaemon)
r = subprocess.run(
    ["schtasks", "/create", "/tn", TASK_FULL, "/xml", str(xml_path), "/f"],
    capture_output=True, text=True, encoding="utf-8", errors="replace"
)
print(f"[JARVIS] Alt klasor gorev RC={r.returncode}")

if r.returncode != 0:
    print(f"  Hata: {r.stderr.strip()[:100]}")
    print(f"[JARVIS] Root gorev deneniyor: {TASK_ROOT}")
    # 2. Deneme: root'ta düz ad (XML hâlâ silinmedi)
    r = subprocess.run(
        ["schtasks", "/create", "/tn", TASK_ROOT, "/xml", str(xml_path), "/f"],
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    print(f"[JARVIS] Root gorev RC={r.returncode}")

# Geçici XML'i sil
try:
    xml_path.unlink()
except Exception:
    pass

if r.stdout.strip():
    print(f"  stdout: {r.stdout.strip()[:200]}")
if r.stderr.strip():
    print(f"  stderr: {r.stderr.strip()[:200]}")

if r.returncode != 0:
    print(f"[HATA] Gorev Zamanlayicisi basarisiz. Fallback: Run key...")
    import winreg
    KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
    VAL_NAME = "JARVISTelegramDaemon"
    reg_val  = f'"{pythonw}" "{launcher}"'
    try:
        rk = winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY_PATH,
                            access=winreg.KEY_SET_VALUE)
        winreg.SetValueEx(rk, VAL_NAME, 0, winreg.REG_SZ, reg_val)
        winreg.CloseKey(rk)
        print(f"[JARVIS] Run key yazildi: {reg_val}")
        print("[JARVIS] BASARILI — Run key fallback aktif (oturum acilisinda tetiklenir).")
        sys.exit(0)
    except Exception as e2:
        print(f"[HATA] Run key de basarisiz: {e2}")
        sys.exit(1)

# Doğrulama — her iki görev adını dene
active_task = None
for tn in [TASK_FULL, TASK_ROOT]:
    ver_r = subprocess.run(
        ["schtasks", "/query", "/tn", tn, "/fo", "LIST"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace"
    )
    if ver_r.returncode == 0:
        active_task = tn
        print()
        print(f"[JARVIS] Gorev dogrulamasi ({tn}):")
        for line in ver_r.stdout.splitlines():
            if any(k in line for k in ("Gorev Adi", "Durum", "Task Name",
                                        "Status", "Enabled", "Hazir")):
                print(f"  {line.strip()}")
        break

if active_task:
    print()
    print(f"[JARVIS] BASARILI — Gorev Zamanlayicisi kaydi: {active_task}")
    print("[JARVIS] Kullanici oturum actiktan sonra daemon otomatik baslar.")
    sys.exit(0)
else:
    print("[HATA] Gorev Zamanlayicisi dogrulanamadi.")
    sys.exit(1)

