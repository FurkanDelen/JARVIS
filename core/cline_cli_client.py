"""
JARVIS CORE -- Cline CLI Client
Cline CLI subprocess wrapper. No shell injection. Only argv list used.
"""
from __future__ import annotations
import json, os, re, shutil, subprocess, time, threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional, List

from core.logger import log, log_blocked
from core.jarvis_paths import WORKSPACE_DIR
from core.security_patterns import check_input_length

CLINE_DEFAULT_TIMEOUT = 600
CLINE_DEFAULT_RETRIES = 6
CLINE_MAX_PROMPT      = 8000
CLINE_NPM_PATH = Path(os.environ.get("APPDATA","")) / "npm" / "cline.cmd"
_NULL_RE = re.compile(r"\x00")

class ClineError(str, Enum):
    CLI_NOT_FOUND      = "CLI_NOT_FOUND"
    CLI_START_FAILED   = "CLI_START_FAILED"
    CLI_TIMEOUT        = "CLI_TIMEOUT"
    CLI_FAILED         = "CLI_FAILED"
    CLI_INVALID_OUTPUT = "CLI_INVALID_OUTPUT"
    CLI_CANCELLED      = "CLI_CANCELLED"
    CLI_SECURITY_ERROR = "CLI_SECURITY_ERROR"
    CLI_PROMPT_TOO_LONG= "CLI_PROMPT_TOO_LONG"

@dataclass
class ClineCLIResult:
    success:      bool
    exit_code:    int
    stdout:       str
    stderr:       str
    duration:     float
    files_changed: List[str] = field(default_factory=list)
    task_summary: str = ""
    error_type:   Optional[str] = None
    raw_output:   str = ""

    def to_dict(self):
        return {"success": self.success, "exit_code": self.exit_code,
                "stdout": self.stdout[:4000], "stderr": self.stderr[:2000],
                "duration": self.duration, "files_changed": self.files_changed,
                "task_summary": self.task_summary, "error_type": self.error_type}

def discover_cline_cli() -> Optional[str]:
    for name in ("cline.cmd", "cline"):
        found = shutil.which(name)
        if found: return found
    if CLINE_NPM_PATH.exists(): return str(CLINE_NPM_PATH)
    return None

def get_cline_version(cli_path: str) -> Optional[str]:
    try:
        r = subprocess.run([cli_path, "--version"], capture_output=True,
                           text=True, timeout=15, shell=False)
        out = (r.stdout + r.stderr).strip()
        for line in out.splitlines():
            line = line.strip()
            if line and not line.startswith(("WARNING","npm",">")):
                return line[:80]
        return out[:80] or None
    except Exception: return None

def _validate_workspace(workspace: str, base_dir: Path):
    if not workspace: return False, "workspace bos"
    if _NULL_RE.search(workspace): return False, "null byte"
    try:
        target = Path(workspace).resolve()
        base   = base_dir.resolve()
        target.relative_to(base)
        return True, ""
    except ValueError: return False, f"path traversal: {workspace!r}"
    except Exception as e: return False, str(e)

def _validate_prompt(prompt: str):
    if _NULL_RE.search(prompt): return False, "null byte in prompt"
    if len(prompt) > CLINE_MAX_PROMPT:
        return False, f"prompt too long: {len(prompt)}"
    return True, ""

class ClineCLIClient:
    def __init__(self, cli_path=None, timeout=CLINE_DEFAULT_TIMEOUT,
                 retries=CLINE_DEFAULT_RETRIES, base_workspace_dir=None):
        self.cli_path = cli_path or discover_cline_cli()
        self.timeout  = timeout
        self.retries  = retries
        self.base_dir = base_workspace_dir or WORKSPACE_DIR
        self._proc    = None
        self._lock    = threading.Lock()
        self._cancelled = False

    def is_available(self):
        return self.cli_path is not None and Path(self.cli_path).exists()
    def get_version(self):
        return get_cline_version(self.cli_path) if self.is_available() else None
    def is_running(self):
        with self._lock: return self._proc is not None and self._proc.poll() is None

    def run_task(self, prompt: str, workspace: str, json_mode: bool = True) -> ClineCLIResult:
        t_start = time.time(); self._cancelled = False
        if not self.is_available():
            return ClineCLIResult(False,-1,"","",0.0,
                error_type=ClineError.CLI_NOT_FOUND,task_summary="Cline CLI bulunamadi")
        ok, reason = _validate_workspace(workspace, self.base_dir)
        if not ok:
            log_blocked("cline_cli_client", reason)
            return ClineCLIResult(False,-1,"",reason,0.0,
                error_type=ClineError.CLI_SECURITY_ERROR,task_summary=reason)
        ok, reason = _validate_prompt(prompt)
        if not ok:
            log_blocked("cline_cli_client.prompt", reason)
            return ClineCLIResult(False,-1,"",reason,0.0,
                error_type=ClineError.CLI_PROMPT_TOO_LONG,task_summary=reason)
        ws_path = Path(workspace); ws_path.mkdir(parents=True, exist_ok=True)
        argv = [self.cli_path]
        if json_mode: argv += ["--json"]
        argv += ["--auto-approve","true","-c",str(ws_path),"--retries",str(self.retries)]
        if self.timeout > 0: argv += ["-t", str(self.timeout)]
        argv.append(prompt)
        log(action=f"cline:start ws={ws_path.name} plen={len(prompt)}",
            category="CODE",risk="LOW",result="RUNNING")
        try:
            with self._lock:
                self._proc = subprocess.Popen(
                    argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    cwd=str(ws_path), shell=False,
                    text=True, encoding="utf-8", errors="replace")
        except FileNotFoundError as e:
            return ClineCLIResult(False,-1,"",str(e),time.time()-t_start,
                error_type=ClineError.CLI_NOT_FOUND,task_summary=str(e))
        except Exception as e:
            return ClineCLIResult(False,-1,"",str(e),time.time()-t_start,
                error_type=ClineError.CLI_START_FAILED,task_summary=str(e))
        try:
            to = self.timeout if self.timeout > 0 else None
            stdout_data, stderr_data = self._proc.communicate(timeout=to)
            exit_code = self._proc.returncode
        except subprocess.TimeoutExpired:
            self._proc.kill(); stdout_data,stderr_data = self._proc.communicate()
            dur = time.time()-t_start
            return ClineCLIResult(False,-1,stdout_data or "",stderr_data or "",dur,
                error_type=ClineError.CLI_TIMEOUT,task_summary=f"Timeout:{self.timeout}s",
                raw_output=(stdout_data or "")[:2000])
        except Exception as e:
            return ClineCLIResult(False,-1,"",str(e),time.time()-t_start,
                error_type=ClineError.CLI_FAILED,task_summary=str(e))
        finally:
            with self._lock: self._proc = None
        dur = time.time()-t_start
        if self._cancelled:
            return ClineCLIResult(False,exit_code,stdout_data,stderr_data,dur,
                error_type=ClineError.CLI_CANCELLED,task_summary="Iptal")
        files = self._scan_files(ws_path)
        summary = self._extract_summary(stdout_data,stderr_data)
        success = (exit_code == 0)
        log(action=f"cline:done rc={exit_code} files={len(files)} dur={dur:.1f}s",
            category="CODE",risk="LOW",result="OK" if success else "ERROR")
        return ClineCLIResult(success,exit_code,
            stdout_data[:6000],stderr_data[:2000],dur,
            files_changed=files,task_summary=summary,
            error_type=None if success else ClineError.CLI_FAILED,
            raw_output=(stdout_data+stderr_data)[:3000])

    def cancel(self) -> bool:
        self._cancelled = True
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.terminate(); time.sleep(0.3)
                    if self._proc.poll() is None: self._proc.kill()
                    log(action="cline:CANCELLED",category="CODE",risk="MEDIUM",result="OK")
                    return True
                except Exception: return False
        return False

    def _scan_files(self, ws) -> List[str]:
        try:
            return [str(f.relative_to(ws)) for f in Path(ws).rglob("*")
                    if f.is_file() and not any(pt.startswith(".") for pt in f.parts)][:50]
        except Exception: return []

    def _extract_summary(self, stdout: str, stderr: str) -> str:
        combined = (stdout + "\n" + stderr)[:4000]
        lines = [l.strip() for l in combined.splitlines() if l.strip()]
        for line in reversed(lines):
            if line.startswith("{"):
                try:
                    obj = json.loads(line)
                    msg = obj.get("message") or obj.get("text") or obj.get("content","")
                    if msg: return str(msg)[:400]
                except Exception: pass
        return " | ".join(lines[-3:])[:400] if lines else ""

_default_client: Optional[ClineCLIClient] = None

def get_client() -> ClineCLIClient:
    global _default_client
    if _default_client is None: _default_client = ClineCLIClient()
    return _default_client

def check_status() -> dict:
    cli = discover_cline_cli()
    version = get_cline_version(cli) if cli else None
    return {"available": cli is not None, "cli_path": cli, "version": version,
            "error": None if cli else "Cline CLI bulunamadi"}
