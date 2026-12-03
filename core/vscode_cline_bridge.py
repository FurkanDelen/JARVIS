"""
JARVIS — VS Code Cline Bridge

GERÇEK TESPIT (production Cline v4.1.21 bundle incelendi 26M chars):
  - p$u(t) = {startNewTask, sendMessage, pressPrimaryButton, pressSecondaryButton}
  - Bu API yalnizca VS Code extension context'inden erisilebilir.
  - Cline CLI --acp modu JSON-RPC server aciyor (auth gerekiyor).
  - VS Code CLI --command desteklenmiyor.

UYGULANABILIR MODLAR:
  A) VSCODE_HTTP : JARVIS-bridge VS Code extension (localhost:19235)
  B) CLINE_ACP   : Cline CLI + Ollama auth
  C) UNAVAILABLE : Ikisi de yok
"""
from __future__ import annotations
import json, re, subprocess, threading, time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional
import urllib.request, urllib.error

from core.logger import log, log_blocked
from core.jarvis_paths import WORKSPACE_DIR, JARVIS_ROOT
from core.security_patterns import check_input_length

BRIDGE_HTTP_PORT = 19235
BRIDGE_HTTP_HOST = "127.0.0.1"
BRIDGE_TIMEOUT   = 600
MAX_PROMPT_LEN   = 8000
CLINE_NPM        = Path(__import__("os").environ.get("APPDATA","")) / "npm/cline.cmd"
CLINE_DATA_DIR   = JARVIS_ROOT / "cline_ollama_data"

_NULL_RE = re.compile(r"\x00")
_PATH_RE = re.compile(r"(\.\./|\.\.\\|%2e%2e)", re.I)
_PID_RE  = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$")


class BridgeMode(str, Enum):
    VSCODE_HTTP = "VSCODE_HTTP"
    CLINE_ACP   = "CLINE_ACP"
    UNAVAILABLE = "UNAVAILABLE"

class BridgeErrorType(str, Enum):
    SECURITY_ERROR       = "SECURITY_ERROR"
    DUPLICATE_TASK       = "DUPLICATE_TASK"
    CLINE_UNAVAILABLE    = "CLINE_UNAVAILABLE"
    CLI_NOT_FOUND        = "CLI_NOT_FOUND"
    CLI_TIMEOUT          = "CLI_TIMEOUT"
    CLI_FAILED           = "CLI_FAILED"
    CLI_START_FAILED     = "CLI_START_FAILED"
    BRIDGE_UNAVAILABLE   = "VSCODE_BRIDGE_UNAVAILABLE"
    BRIDGE_ERROR         = "BRIDGE_ERROR"

@dataclass
class BridgeResult:
    success:       bool
    status:        str
    project_id:    str
    task_id:       str = ""
    summary:       str = ""
    error:         Optional[str] = None
    error_type:    Optional[str] = None
    files_changed: list = field(default_factory=list)
    duration:      float = 0.0

    def to_dict(self) -> dict:
        return {"success": self.success, "status": self.status,
                "project_id": self.project_id, "task_id": self.task_id,
                "summary": self.summary, "error": self.error,
                "error_type": self.error_type,
                "files_changed": self.files_changed, "duration": self.duration}


def _val_prompt(p: str) -> tuple[bool, str]:
    if _NULL_RE.search(p): return False, "null byte in prompt"
    if len(p) > MAX_PROMPT_LEN: return False, f"prompt too long: {len(p)}"
    return True, ""

def _val_workspace(ws: str, base: Path) -> tuple[bool, str]:
    if not ws: return False, "workspace bos"
    if _NULL_RE.search(ws): return False, "null byte in workspace"
    if _PATH_RE.search(ws): return False, "path traversal"
    try:
        Path(ws).resolve().relative_to(base.resolve()); return True, ""
    except ValueError:
        return False, f"out of base: {ws!r}"

def _val_pid(pid: str) -> tuple[bool, str]:
    if not pid or not _PID_RE.match(pid): return False, f"invalid project_id: {pid!r}"
    return True, ""

def _check_vscode_bridge() -> bool:
    try:
        r = urllib.request.urlopen(
            f"http://{BRIDGE_HTTP_HOST}:{BRIDGE_HTTP_PORT}/status", timeout=2)
        return json.loads(r.read()).get("ready", False)
    except Exception:
        return False

def _http_task(pid: str, ws: str, prompt: str, timeout: int) -> BridgeResult:
    payload = json.dumps({"type":"start_task","project_id":pid,
                          "workspace":ws,"prompt":prompt}).encode()
    try:
        req = urllib.request.Request(
            f"http://{BRIDGE_HTTP_HOST}:{BRIDGE_HTTP_PORT}/task",
            data=payload, method="POST",
            headers={"Content-Type":"application/json"})
        resp = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
        return BridgeResult(resp.get("status")=="completed",
                            resp.get("status","unknown"), pid,
                            task_id=resp.get("task_id",""),
                            summary=resp.get("summary",""),
                            error=resp.get("error"),
                            files_changed=resp.get("files_changed",[]))
    except urllib.error.URLError as e:
        return BridgeResult(False,"BRIDGE_UNAVAILABLE",pid,
                            error=str(e), error_type=BridgeErrorType.BRIDGE_UNAVAILABLE)
    except Exception as e:
        return BridgeResult(False,"ERROR",pid,
                            error=str(e), error_type=BridgeErrorType.BRIDGE_ERROR)

def _cline_available() -> bool:
    return CLINE_NPM.exists()

def _cline_acp_task(pid: str, ws: str, prompt: str, timeout: int) -> BridgeResult:
    if not _cline_available():
        return BridgeResult(False,"UNAVAILABLE",pid,
                            error="Cline CLI bulunamadi",
                            error_type=BridgeErrorType.CLI_NOT_FOUND)
    wp = Path(ws); wp.mkdir(parents=True, exist_ok=True)
    argv = [str(CLINE_NPM),"--auto-approve","true",
            "-c",str(wp),"--data-dir",str(CLINE_DATA_DIR),
            "--retries","3","-t",str(timeout),prompt]
    t0 = time.time()
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=str(wp), shell=False, text=True,
                                encoding="utf-8", errors="replace",
                                stdin=subprocess.DEVNULL)
        out, err = proc.communicate(timeout=timeout+30)
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        proc.kill(); proc.communicate()
        return BridgeResult(False,"TIMEOUT",pid, error=f"Timeout {timeout}s",
                            error_type=BridgeErrorType.CLI_TIMEOUT, duration=time.time()-t0)
    except Exception as e:
        return BridgeResult(False,"ERROR",pid, error=str(e),
                            error_type=BridgeErrorType.CLI_START_FAILED, duration=time.time()-t0)
    dur = time.time()-t0
    files=[str(f.relative_to(wp)) for f in wp.rglob("*") if f.is_file()][:50]
    ok = (rc==0)
    return BridgeResult(ok,"completed" if ok else "failed",pid,
                        duration=dur,files_changed=files,
                        summary=out[-500:] if ok else "",
                        error=err[-1000:] if not ok else None,
                        error_type=None if ok else BridgeErrorType.CLI_FAILED)


class VSCodeClineBridge:
    def __init__(self, timeout: int = BRIDGE_TIMEOUT,
                 base_workspace_dir: Optional[Path] = None):
        self.timeout  = timeout
        self.base_dir = base_workspace_dir or WORKSPACE_DIR
        self._lock    = threading.Lock()
        self._active: dict = {}

    def get_mode(self) -> BridgeMode:
        if _check_vscode_bridge(): return BridgeMode.VSCODE_HTTP
        if _cline_available():     return BridgeMode.CLINE_ACP
        return BridgeMode.UNAVAILABLE

    def check_status(self) -> dict:
        mode = self.get_mode()
        return {"mode": mode.value, "available": mode != BridgeMode.UNAVAILABLE,
                "vscode_bridge": _check_vscode_bridge(),
                "cline_cli": _cline_available(),
                "cline_path": str(CLINE_NPM) if _cline_available() else None,
                "cline_data_dir": str(CLINE_DATA_DIR),
                "bridge_port": BRIDGE_HTTP_PORT}

    def submit_task(self, project_id: str, workspace: str, prompt: str) -> BridgeResult:
        for ok, reason in [_val_pid(project_id),
                           _val_workspace(workspace, self.base_dir),
                           _val_prompt(prompt)]:
            if not ok:
                log_blocked("vscode_cline_bridge", reason)
                return BridgeResult(False,"REJECTED",project_id,
                                    error=reason, error_type=BridgeErrorType.SECURITY_ERROR)
        with self._lock:
            if self._active.get(project_id) == "RUNNING":
                return BridgeResult(False,"DUPLICATE",project_id,
                                    error="Task already running",
                                    error_type=BridgeErrorType.DUPLICATE_TASK)
            self._active[project_id] = "RUNNING"
        t0 = time.time()
        try:
            mode = self.get_mode()
            log(action=f"vscode_cline_bridge: mode={mode} pid={project_id}",
                category="CODE", risk="LOW", result="RUNNING")
            if mode == BridgeMode.VSCODE_HTTP:
                result = _http_task(project_id, workspace, prompt, self.timeout)
            elif mode == BridgeMode.CLINE_ACP:
                result = _cline_acp_task(project_id, workspace, prompt, self.timeout)
            else:
                result = BridgeResult(False,"UNAVAILABLE",project_id,
                                      error="VS Code bridge ve Cline CLI yok",
                                      error_type=BridgeErrorType.CLINE_UNAVAILABLE)
            result.duration = time.time()-t0
            log(action=f"vscode_cline_bridge: {result.status} dur={result.duration:.1f}s",
                category="CODE", risk="LOW", result="OK" if result.success else "ERROR")
            return result
        finally:
            with self._lock: self._active.pop(project_id, None)

    def cancel_task(self, project_id: str) -> bool:
        with self._lock:
            if self._active.get(project_id) == "RUNNING":
                self._active[project_id] = "CANCELLED"; return True
        return False


_bridge: Optional[VSCodeClineBridge] = None

def get_bridge() -> VSCodeClineBridge:
    global _bridge
    if _bridge is None: _bridge = VSCodeClineBridge()
    return _bridge

def check_status() -> dict:
    return get_bridge().check_status()

