"""
JARVIS CORE - Cline ACP Client
Real Cline 3.0.66+ ACP protocol via stdin/stdout newline-delimited JSON-RPC 2.0.
Security: no shell injection, no eval, no exec, no os.system.
"""
from __future__ import annotations
import json, os, re, shutil, subprocess, threading, time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import List, Optional

from core.logger import log, log_blocked
from core.jarvis_paths import WORKSPACE_DIR

ACP_PROTOCOL_VERSION = 1
ACP_DEFAULT_TIMEOUT  = 600
ACP_MAX_PROMPT_LEN   = 8000
ACP_MAX_EVENTS       = 1000
NPM_PATH = Path(os.environ.get("APPDATA","")) / "npm" / "cline.cmd"
_NULL_RE = re.compile(r'\x00')
_PATH_RE = re.compile(r'(\.\.[/\\]|[/\\]\.\.)')


class ACPError(str, Enum):
    CLI_NOT_FOUND  = "CLI_NOT_FOUND"
    START_FAILED   = "START_FAILED"
    INIT_FAILED    = "INIT_FAILED"
    TASK_FAILED    = "TASK_FAILED"
    TIMEOUT        = "TIMEOUT"
    CANCELLED      = "CANCELLED"
    SECURITY_ERROR = "SECURITY_ERROR"
    PROTOCOL_ERROR = "PROTOCOL_ERROR"


@dataclass
class ACPResult:
    success:       bool
    task_id:       str = ""
    session_id:    str = ""
    summary:       str = ""
    files_changed: List[str] = field(default_factory=list)
    error:         Optional[str] = None
    error_type:    Optional[str] = None
    duration:      float = 0.0
    events:        List[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"success": self.success, "session_id": self.session_id,
                "summary": self.summary[:500], "files_changed": self.files_changed,
                "error": self.error, "error_type": self.error_type,
                "duration": self.duration}


def _validate_workspace(ws: str, base: Path) -> tuple:
    if not ws:
        return False, "workspace bos"
    if _NULL_RE.search(ws):
        return False, "null byte in workspace"
    if _PATH_RE.search(ws):
        return False, "path traversal detected"
    try:
        Path(ws).resolve().relative_to(base.resolve())
        return True, ""
    except ValueError:
        return False, f"workspace outside base: {ws!r}"


def _validate_prompt(p: str) -> tuple:
    if _NULL_RE.search(p):
        return False, "null byte in prompt"
    if len(p) > ACP_MAX_PROMPT_LEN:
        return False, f"prompt too long: {len(p)}"
    return True, ""


def _find_cline() -> Optional[str]:
    for name in ("cline.cmd", "cline"):
        found = shutil.which(name)
        if found:
            return found
    return str(NPM_PATH) if NPM_PATH.exists() else None


class ClineACPClient:
    """Cline ACP stdio JSON-RPC client. One instance per task."""

    def __init__(self, cli_path=None, timeout=ACP_DEFAULT_TIMEOUT, base_workspace_dir=None):
        self.cli_path = cli_path or _find_cline()
        self.timeout  = timeout
        self.base_dir = base_workspace_dir or WORKSPACE_DIR
        self._proc: Optional[subprocess.Popen] = None
        self._lock   = threading.Lock()
        self._req_id = 0
        self._cancelled = False

    def is_available(self) -> bool:
        return self.cli_path is not None and Path(self.cli_path).exists()

    def run_task(self, prompt: str, workspace: str) -> ACPResult:
        t0 = time.time()
        self._cancelled = False
        self._req_id = 0
        if not self.is_available():
            return ACPResult(False, error="Cline CLI not found",
                             error_type=ACPError.CLI_NOT_FOUND)
        ok, reason = _validate_workspace(workspace, self.base_dir)
        if not ok:
            log_blocked("cline_acp", reason)
            return ACPResult(False, error=reason, error_type=ACPError.SECURITY_ERROR)
        ok, reason = _validate_prompt(prompt)
        if not ok:
            log_blocked("cline_acp.prompt", reason)
            return ACPResult(False, error=reason, error_type=ACPError.SECURITY_ERROR)
        ws = Path(workspace)
        ws.mkdir(parents=True, exist_ok=True)
        argv = [self.cli_path, "--acp"]
        log(action=f"cline_acp: start ws={ws.name}", category="CODE", risk="LOW", result="RUNNING")
        try:
            with self._lock:
                self._proc = subprocess.Popen(
                    argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, cwd=str(ws), shell=False,
                    text=True, encoding="utf-8", errors="replace")
        except FileNotFoundError as e:
            return ACPResult(False, error=str(e), error_type=ACPError.CLI_NOT_FOUND)
        except Exception as e:
            return ACPResult(False, error=str(e), error_type=ACPError.START_FAILED)

        events: List[dict] = []
        session_id = ""
        error_msg  = None
        completed  = False
        stderr_lines: List[str] = []
        stdout_buf: List[str] = []
        stdout_lock = threading.Lock()

        def _read_stderr():
            try:
                for line in self._proc.stderr:
                    stderr_lines.append(line.rstrip())
            except Exception:
                pass

        def _read_stdout():
            try:
                for line in self._proc.stdout:
                    s = line.strip()
                    if s:
                        with stdout_lock:
                            stdout_buf.append(s)
            except Exception:
                pass

        stderr_t = threading.Thread(target=_read_stderr, daemon=True)
        stderr_t.start()
        stdout_t = threading.Thread(target=_read_stdout, daemon=True)
        stdout_t.start()

        def _wait_resp(req_id: int, secs: float) -> Optional[dict]:
            # Use min(secs, self.timeout) so mock tests with short timeout work
            actual = min(secs, self.timeout) if self.timeout > 0 else secs
            deadline = time.time() + actual
            while time.time() < deadline:
                if self._proc and self._proc.poll() is not None:
                    break  # process died, no point waiting
                time.sleep(0.1)
                with stdout_lock:
                    buf = list(stdout_buf)
                for l in reversed(buf):
                    try:
                        obj = json.loads(l)
                        if obj.get("id") == req_id:
                            return obj
                    except Exception:
                        pass
            return None

        try:
            # Step 1: initialize
            init_id = self._next_id()
            self._send_raw({"jsonrpc":"2.0","id":init_id,"method":"initialize",
                "params":{"protocolVersion":ACP_PROTOCOL_VERSION,"capabilities":{},
                          "clientInfo":{"name":"JARVIS","version":"1.0"}}})
            init_resp = _wait_resp(init_id, 10)
            if not init_resp or "error" in init_resp:
                self._kill()
                err = str(init_resp.get("error","no response")) if init_resp else "no response"
                return ACPResult(False, error=f"ACP initialize failed: {err}",
                                 error_type=ACPError.INIT_FAILED)

            # Step 1b: authenticate with existing credentials
            auth_id = self._next_id()
            self._send_raw({"jsonrpc":"2.0","id":auth_id,"method":"authenticate",
                "params":{"methodId":"cline"}})
            auth_resp = _wait_resp(auth_id, 10)
            if not auth_resp or "error" in auth_resp:
                self._kill()
                err = str(auth_resp.get("error","no response")) if auth_resp else "no response"
                return ACPResult(False, error=f"ACP authenticate failed: {err}",
                                 error_type=ACPError.INIT_FAILED)

            # Step 2: session/new (verified working protocol)
            sess_id = self._next_id()
            self._send_raw({"jsonrpc":"2.0","id":sess_id,"method":"session/new",
                "params":{"cwd":str(ws),"mcpServers":[]}})
            sess_resp = _wait_resp(sess_id, 15)
            if not sess_resp or "error" in sess_resp:
                self._kill()
                err = str(sess_resp.get("error","no response")) if sess_resp else "no response"
                return ACPResult(False, error=f"session/new failed: {err}",
                                 error_type=ACPError.TASK_FAILED)
            session_id = sess_resp.get("result", {}).get("sessionId", "")

            # Step 3: session/prompt — prompt as array of content objects (verified)
            prompt_id = self._next_id()
            self._send_raw({"jsonrpc":"2.0","id":prompt_id,"method":"session/prompt",
                "params":{"sessionId":session_id,
                          "prompt":[{"type":"text","text":prompt}]}})

            # Step 4: stream session/update events until stopReason or timeout
            # We also watch for the direct prompt_id response with stopReason
            deadline = time.time() + self.timeout
            seen_idx: int = 0
            approved_perm_ids: set = set()
            last_event_time = time.time()
            IDLE_COMPLETE_SECS = 60  # treat 60s idle after any event as done
            while time.time() < deadline:
                if self._cancelled:
                    self._kill()
                    return ACPResult(False, error="Cancelled",
                                     error_type=ACPError.CANCELLED,
                                     session_id=session_id, events=events,
                                     duration=time.time()-t0)
                proc_ref = self._proc
                if proc_ref is None or proc_ref.poll() is not None:
                    break
                time.sleep(0.1)
                with stdout_lock:
                    new_lines = stdout_buf[seen_idx:]
                    seen_idx = len(stdout_buf)
                if new_lines:
                    last_event_time = time.time()
                else:
                    idle_secs = time.time() - last_event_time
                    if idle_secs > IDLE_COMPLETE_SECS and len(events) > 0:
                        # No new events for IDLE_COMPLETE_SECS — Cline finished
                        # but didn't send stopReason (common in ACP stdio mode)
                        completed = True
                        break
                # File-based completion: if workspace has .py files and
                # none changed in last 30s, Cline is done
                try:
                    ws_path = Path(workspace)
                    py_files = list(ws_path.rglob("*.py"))
                    if py_files and len(events) > 0:
                        now = time.time()
                        newest_mtime = max(f.stat().st_mtime for f in py_files)
                        if now - newest_mtime > 30:
                            completed = True
                            break
                except Exception:
                    pass
                for l in new_lines:
                    try:
                        msg = json.loads(l)
                    except Exception:
                        continue
                    events.append(msg)
                    if len(events) > ACP_MAX_EVENTS:
                        events = events[-ACP_MAX_EVENTS:]
                    # Handle permission requests — approve with allow_always
                    if msg.get("method") == "session/request_permission":
                        perm_id = msg.get("id")
                        if perm_id not in approved_perm_ids:
                            approved_perm_ids.add(perm_id)
                            options = msg.get("params",{}).get("options",[])
                            # Prefer allow_always, fallback to first option
                            opt_id = "allow_always"
                            for o in options:
                                if o.get("optionId") == "allow_always":
                                    opt_id = "allow_always"
                                    break
                            if options and not any(o.get("optionId")=="allow_always" for o in options):
                                opt_id = options[0].get("optionId","allow_once")
                            self._send_raw({"jsonrpc":"2.0","id":perm_id,
                                "result":{"outcome":{"outcome":"selected","optionId":opt_id}}})
                    # prompt response with stopReason
                    if msg.get("id") == prompt_id:
                        res = msg.get("result", {})
                        stop = res.get("stopReason","") if isinstance(res,dict) else ""
                        if stop in ("end_turn","stop","complete","max_tokens"):
                            completed = True; break
                        if msg.get("error"):
                            error_msg = str(msg["error"]); break
                    # streaming update events
                    upd = msg.get("params",{}).get("update",{})
                    su = upd.get("sessionUpdate","")
                    if su in ("task_complete","session_complete","agent_finished",
                              "task_finished","completed","done"):
                        completed = True; break
                    # stopReason in session/update
                    if su == "stop" or upd.get("stopReason"):
                        completed = True; break
                    # process exited cleanly → treat as complete
                    proc_ref2 = self._proc
                    if proc_ref2 is not None and proc_ref2.poll() == 0:
                        completed = True; break
                if completed or error_msg:
                    break
                # Check process exit between inner loops
                proc_ref3 = self._proc
                if proc_ref3 is not None and proc_ref3.poll() is not None:
                    # process died — if rc=0 treat as complete, else error
                    rc = proc_ref3.poll()
                    if rc == 0:
                        completed = True
                    else:
                        error_msg = f"Cline process exited rc={rc}"
                    break
            else:
                self._kill()
                return ACPResult(False, error=f"Timeout {self.timeout}s",
                                 error_type=ACPError.TIMEOUT,
                                 session_id=session_id, events=events,
                                 duration=time.time()-t0)
        except Exception as e:
            self._kill()
            return ACPResult(False, error=f"ACP error: {e}",
                             error_type=ACPError.PROTOCOL_ERROR,
                             events=events, duration=time.time()-t0)
        finally:
            self._kill()
            stderr_t.join(timeout=2)
            stdout_t.join(timeout=2)

        dur = time.time()-t0
        files = [str(f.relative_to(ws)) for f in ws.rglob("*")
                 if f.is_file() and not any(p.startswith(".") for p in f.parts)][:50]
        if error_msg:
            return ACPResult(False, session_id=session_id, error=error_msg,
                             error_type=ACPError.TASK_FAILED, files_changed=files,
                             events=events, duration=dur)
        summary = " | ".join(stderr_lines[-3:]) if stderr_lines else ""
        log(action=f"cline_acp: done completed={completed} files={len(files)} dur={dur:.1f}s",
            category="CODE", risk="LOW", result="OK" if completed else "PARTIAL")
        return ACPResult(success=completed, session_id=session_id,
                         files_changed=files, summary=summary,
                         events=events, duration=dur)

    def cancel(self) -> bool:
        self._cancelled = True
        with self._lock:
            proc = self._proc
        if proc and proc.poll() is None:
            try:
                self._send_raw({"jsonrpc": "2.0", "id": self._next_id(),
                                "method": "cancelTask", "params": {}})
                time.sleep(0.1)
            except Exception:
                pass
            try:
                proc.terminate()
                time.sleep(0.2)
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass
            return True
        return False

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _send_raw(self, obj: dict) -> bool:
        try:
            if self._proc and self._proc.stdin and not self._proc.stdin.closed:
                self._proc.stdin.write(json.dumps(obj) + "\n")
                self._proc.stdin.flush()
                return True
        except Exception:
            pass
        return False

    def _readline_timeout(self, secs: float) -> Optional[str]:
        result: list = [None]
        done = threading.Event()

        def _read():
            try:
                if self._proc and self._proc.stdout:
                    line = self._proc.stdout.readline()
                    result[0] = line.strip() if line else None
            except Exception:
                pass
            finally:
                done.set()

        threading.Thread(target=_read, daemon=True).start()
        done.wait(secs)
        return result[0]

    # _send_initialize and _send_new_task replaced by inline flow in run_task
    # using verified protocol: initialize → session/new → session/prompt

    def _kill(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                    time.sleep(0.5)
                    if self._proc.poll() is None:
                        self._proc.kill()
                except Exception:
                    pass


def check_status() -> dict:
    cli = _find_cline()
    return {"available": cli is not None, "cli_path": cli,
            "protocol": ACP_PROTOCOL_VERSION,
            "error": None if cli else "Cline CLI not found"}