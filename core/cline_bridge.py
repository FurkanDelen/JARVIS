"""
JARVIS CORE — Cline Bridge (Phase 4B)
Cline VS Code extension ile GERCEK programmatic entegrasyon.

DOGRULANMIS INTERFACE (extension.js kaynak kodu incelenerek):
  /task URI:    vscode://saoudrizwan.claude-dev/task?prompt=<encoded>
  /lg-task URI: vscode://saoudrizwan.claude-dev/lg-task
                ?prompt-file=<path>&webhook-url=<url>&webhook-token=<token>
  Webhook:      TaskComplete.ps1 hook'u JARVIS'e POST atar

SINIRLAR:
  - VS Code + Cline extension ACIK olmali
  - Headless calisma DESTEKLENMIYOR
"""
import json, uuid, time, secrets, threading, subprocess
import urllib.parse, urllib.request
from pathlib import Path
from datetime import datetime
from http.server import HTTPServer, BaseHTTPRequestHandler
from core.logger import log, log_blocked
from core.jarvis_paths import WORKSPACE_DIR, USER_HOME
from core.security_patterns import check_input_length

CLINE_EXT_ID     = "saoudrizwan.claude-dev"
WEBHOOK_HOST     = "127.0.0.1"
WEBHOOK_PORT     = 19234
WEBHOOK_TIMEOUT  = 300
MAX_PROMPT_LEN   = 8000

# IDE CLI Discovery — Trae oncelikli, VS Code fallback
_IDE_CANDIDATES = [
    # Trae — standart kurulum yerleri
    USER_HOME / "AppData/Local/Programs/Trae/bin/trae.cmd",
    Path("C:/Users") / Path(__import__("os").environ.get("USERNAME","")) / "AppData/Local/Programs/Trae/bin/trae.cmd",
    # VS Code — fallback
    USER_HOME / "AppData/Local/Programs/Microsoft VS Code/bin/code.cmd",
    Path("C:/Program Files/Microsoft VS Code/bin/code.cmd"),
]

def _discover_ide_cli() -> tuple[str, Path | None]:
    """IDE CLI'yi otomatik keşfet. (ide_name, path) döndürür."""
    for p in _IDE_CANDIDATES:
        if p.exists():
            name = "TRAE" if "trae" in str(p).lower() else "VSCODE"
            return name, p
    # PATH üzerinden de ara
    import shutil
    for cmd, name in [("trae", "TRAE"), ("trae.cmd", "TRAE"), ("code", "VSCODE"), ("code.cmd", "VSCODE")]:
        found = shutil.which(cmd)
        if found:
            return name, Path(found)
    return "NOT_FOUND", None

IDE_NAME, IDE_CLI = _discover_ide_cli()
# Legacy alias — mevcut testleri bozmamak icin
VSCODE_CLI = IDE_CLI if IDE_CLI else USER_HOME / "AppData/Local/Programs/Microsoft VS Code/bin/code.cmd"

class BridgeStatus:
    AVAILABLE     = "AVAILABLE"
    PARTIAL       = "PARTIAL"
    NOT_AVAILABLE = "NOT_AVAILABLE"


def check_status() -> dict:
    """Cline bridge durumunu kontrol et — IDE-agnostic."""
    ide_ok = IDE_CLI is not None and IDE_CLI.exists()
    return {
        "status":               BridgeStatus.AVAILABLE if ide_ok else BridgeStatus.NOT_AVAILABLE,
        "vscode_cli":           ide_ok,        # legacy key — testleri bozmamak icin
        "ide_name":             IDE_NAME,
        "ide_cli":              str(IDE_CLI) if IDE_CLI else None,
        "uri_handler":          True,
        "lg_task_support":      True,
        "webhook_support":      True,
        "programmatic_inject":  True,
        "requires_vscode_open": True,
        "interface": "vscode://saoudrizwan.claude-dev/lg-task?prompt-file=<path>&webhook-url=<url>&webhook-token=<token>",
        "note": f"URI handler kaynak kodda dogrulandi. {IDE_NAME} + Cline acik olmali.",
    }


class _WebhookResult:
    """Thread-safe webhook sonucu tutucu."""
    def __init__(self):
        self._lock   = threading.Lock()
        self._result = None
        self._event  = threading.Event()

    def set(self, data: dict) -> None:
        with self._lock: self._result = data
        self._event.set()

    def wait(self, timeout: float) -> bool:
        return self._event.wait(timeout)

    def get(self) -> dict | None:
        with self._lock: return self._result


def _make_webhook_handler(result_holder: _WebhookResult, token: str):
    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                length  = int(self.headers.get("Content-Length", 0))
                body    = self.rfile.read(length)
                payload = json.loads(body.decode("utf-8"))
                auth    = self.headers.get("Authorization", "")
                if auth != f"Bearer {token}":
                    self.send_response(401); self.end_headers(); return
                result_holder.set({
                    "event":     payload.get("event", ""),
                    "task_id":   payload.get("data", {}).get("task_id", ""),
                    "status":    payload.get("data", {}).get("status", ""),
                    "timestamp": payload.get("timestamp", ""),
                    "raw_size":  len(body),
                })
                self.send_response(200); self.end_headers()
                self.wfile.write(b'{"ok":true}')
            except Exception:
                self.send_response(500); self.end_headers()
        def log_message(self, fmt, *args): pass
    return _Handler


def _start_webhook_server(result_holder: _WebhookResult, token: str):
    try:
        handler = _make_webhook_handler(result_holder, token)
        server  = HTTPServer((WEBHOOK_HOST, WEBHOOK_PORT), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server
    except OSError as e:
        log(action=f"cline_bridge.webhook_fail: {e}",
            category="GENERAL", risk="HIGH", result="ERROR")
        return None


def _launch_uri(uri: str) -> dict:
    """Windows'ta VS Code URI'sini tetikle."""
    try:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(["cmd", "/c", "start", "", uri],
                         creationflags=flags, shell=False)
        return {"success": True}
    except Exception as e:
        return {"success": False, "error": str(e)}


def create_task(prompt: str, workspace_path: str = "",
                wait_for_result: bool = True) -> dict:
    """
    Cline'a /lg-task URI ile task gonder + webhook ile sonuc al.
    Secret loglama yapilmaz.
    """
    too_long, reason = check_input_length(prompt)
    if too_long:
        log_blocked("cline_bridge.create_task", reason)
        return {"success": False, "error": reason}
    if not prompt.strip():
        return {"success": False, "error": "Bos prompt"}

    task_id  = str(uuid.uuid4())[:8]
    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    prompt_f = WORKSPACE_DIR / "drafts" / f"cline_task_{task_id}.md"
    prompt_f.parent.mkdir(parents=True, exist_ok=True)
    prompt_f.write_text(f"# JARVIS Task — {ts}\n\n{prompt}\n", encoding="utf-8")

    token       = secrets.token_hex(16)
    webhook_url = f"http://{WEBHOOK_HOST}:{WEBHOOK_PORT}/webhook"

    result_holder = _WebhookResult()
    server = _start_webhook_server(result_holder, token) if wait_for_result else None

    params = urllib.parse.urlencode({
        "prompt-file":   str(prompt_f),
        "webhook-url":   webhook_url,
        "webhook-token": token,
    })
    uri    = f"vscode://{CLINE_EXT_ID}/lg-task?{params}"
    launch = _launch_uri(uri)

    if not launch["success"]:
        if server: server.shutdown()
        return {"success": False, "error": f"URI launch failed: {launch['error']}",
                "task_id": task_id}

    log(action=f"cline_bridge.task_launched: {task_id}",
        category="GENERAL", risk="MEDIUM", result="OK")

    if not wait_for_result:
        return {"success": True, "task_id": task_id,
                "prompt_file": str(prompt_f), "status": "LAUNCHED", "result": None}

    received = result_holder.wait(timeout=WEBHOOK_TIMEOUT)
    if server: server.shutdown()

    if not received:
        log(action=f"cline_bridge.timeout: {task_id}",
            category="GENERAL", risk="HIGH", result="TIMEOUT")
        return {"success": False, "task_id": task_id, "status": "TIMEOUT",
                "error": f"{WEBHOOK_TIMEOUT}s icinde sonuc alinamadi.",
                "note": "VS Code veya Cline kapali olabilir."}

    result = result_holder.get()
    log(action=f"cline_bridge.result: {task_id}",
        category="GENERAL", risk="LOW", result="OK")
    return {"success": True, "task_id": task_id, "status": "COMPLETED",
            "event": result.get("event", ""),
            "cline_status": result.get("status", ""),
            "timestamp": result.get("timestamp", ""),
            "prompt_file": str(prompt_f)}


def send_simple_prompt(prompt: str) -> dict:
    """Basit /task URI — fire-and-forget, webhook yok."""
    too_long, reason = check_input_length(prompt)
    if too_long:
        log_blocked("cline_bridge.simple_prompt", reason)
        return {"success": False, "error": reason}
    if not prompt.strip():
        return {"success": False, "error": "Bos prompt"}
    encoded = urllib.parse.quote(prompt, safe="")
    uri     = f"vscode://{CLINE_EXT_ID}/task?prompt={encoded}"
    result  = _launch_uri(uri)
    log(action="cline_bridge.simple_prompt", category="GENERAL",
        risk="LOW", result="OK" if result["success"] else "ERROR")
    return result


def is_available() -> bool:
    """IDE (Trae veya VS Code) CLI mevcut mu?"""
    return IDE_CLI is not None and IDE_CLI.exists()