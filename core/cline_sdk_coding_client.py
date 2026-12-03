from __future__ import annotations
import json, os, pathlib, re, subprocess, tempfile, threading, time, queue
from typing import Optional
from core.coding_client import CodingClient
from core.client_protocol import TaskMessage, ResultMessage, TestResult, ProtocolError
from core.logger import log, log_blocked
from core.jarvis_paths import JARVIS_ROOT

PYTEST_TIMEOUT = 120
MAX_TOOL_CALLS = 200
SDK_TASK_TIMEOUT = int(os.environ.get("JARVIS_SDK_TIMEOUT", "300"))
_APPDATA = pathlib.Path(os.environ.get("APPDATA", ""))
_CLINE_CORE_JS = (_APPDATA / "npm" / "node_modules" / "cline" /
                  "node_modules" / "@cline" / "core" / "dist" / "index.js")
_CLINE_SECRETS_PATH = pathlib.Path.home() / ".cline" / "data" / "secrets.json"
# Provider configuration — overridable via environment variables.
# Defaults retain existing app.claude.gg behaviour; set env vars to switch provider.
# ROLLBACK: unset all JARVIS_PROVIDER_* vars to restore these defaults.
_CLINE_PROVIDER_URL = os.environ.get("JARVIS_PROVIDER_URL", "https://app.claude.gg/v1")
_CLINE_MODEL_ID     = os.environ.get("JARVIS_MODEL_ID",     "claude-sonnet-4-5")
_CLINE_PROVIDER_ID  = os.environ.get("JARVIS_PROVIDER_ID",  "openai-compatible")
_NULL_BYTE_RE = re.compile(r"\x00")

_EMPTY_RESULT = TestResult(passed=0, failed=0, command="", output="")


def _read_api_key():
    # 1. Environment variable override (never logged)
    env_key = os.environ.get("JARVIS_CLINE_API_KEY", "").strip()
    if env_key:
        return env_key
    # 2. Fall back to ~/.cline/data/secrets.json (existing mechanism)
    try:
        data = json.loads(_CLINE_SECRETS_PATH.read_text(encoding="utf-8"))
        return data.get("apiKey", "").strip() or None
    except Exception:
        return None

def _sdk_available():
    return _CLINE_CORE_JS.exists()

def _find_node():
    import shutil
    for n in ("node.exe", "node"):
        f = shutil.which(n)
        if f: return f
    return None

def _js_str(s):
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"

def _escape_js(s):
    s = s.replace("\\", "\\\\")
    s = s.replace("`", "\\`")
    s = s.replace("$", "\\$")
    s = s.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")
    s = s.replace("\x00", "")
    return f"`{s}`"

def _parse_pytest_counts(output):
    passed = failed = 0
    m = re.search(r"(\d+) passed", output)
    if m: passed = int(m.group(1))
    m = re.search(r"(\d+) failed", output)
    if m: failed = int(m.group(1))
    return passed, failed

def sdk_status():
    return {"sdk_available": _sdk_available(), "sdk_path": str(_CLINE_CORE_JS),
            "api_key": "FOUND" if _read_api_key() else "MISSING",
            "node": _find_node(), "provider": _CLINE_PROVIDER_ID,
            "model": _CLINE_MODEL_ID, "base_url": _CLINE_PROVIDER_URL}

def _fail(pid, itr, summary, error):
    return ResultMessage(type="result", project_id=pid, iteration=itr,
                         status="failure", summary=summary,
                         changed_files=[], tests=_EMPTY_RESULT, error=error)


class ClineSDKCodingClient(CodingClient):
    """Production CodingClient backed by @cline/core SDK Agent."""

    def __init__(self, workspace_root=None, timeout=SDK_TASK_TIMEOUT,
                 base_url=_CLINE_PROVIDER_URL, model=_CLINE_MODEL_ID,
                 provider=_CLINE_PROVIDER_ID):
        self._ws_root   = pathlib.Path(workspace_root or (JARVIS_ROOT / "workspace"))
        self._timeout   = timeout
        self._base_url  = base_url
        self._model     = model
        self._provider  = provider
        self._connected = False
        self._lock      = threading.RLock()
        self._result_q: queue.Queue = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._node_proc: Optional[subprocess.Popen] = None
        self._cancelled = False

    def connect(self) -> bool:
        if not _sdk_available():
            log(action="cline_sdk: SDK not found", category="CODE", risk="HIGH", result="FAIL")
            return False
        if not _read_api_key():
            log(action="cline_sdk: API key missing", category="CODE", risk="HIGH", result="FAIL")
            return False
        if not _find_node():
            log(action="cline_sdk: node not found", category="CODE", risk="HIGH", result="FAIL")
            return False
        with self._lock:
            self._connected = True
        log(action="cline_sdk.connect", category="CODE", risk="LOW", result="OK")
        return True

    def disconnect(self) -> None:
        with self._lock:
            self._connected = False
        self._cancel_node()

    def submit_task(self, task: TaskMessage) -> bool:
        if not isinstance(task, TaskMessage):
            raise ProtocolError("task must be TaskMessage")
        with self._lock:
            if not self._connected:
                return False
            if self._worker and self._worker.is_alive():
                return False
            self._cancelled = False
        self._worker = threading.Thread(target=self._execute, args=(task,), daemon=True)
        self._worker.start()
        return True

    def get_result(self, timeout: float = 700.0) -> Optional[ResultMessage]:
        try:
            return self._result_q.get(timeout=timeout)
        except Exception:
            return None

    def cancel_task(self, project_id: str) -> bool:
        self._cancelled = True
        self._cancel_node()
        return True

    def get_status(self) -> dict:
        return {"client": "ClineSDKCodingClient",
                "sdk": str(_sdk_available()),
                "api_key": "FOUND" if _read_api_key() else "MISSING",
                "provider": self._provider, "model": self._model,
                "base_url": self._base_url, "connected": self._connected,
                "busy": bool(self._worker and self._worker.is_alive())}

    # Transient error patterns that warrant retry
    _TRANSIENT_ERRORS = (
        "UND_ERR_SOCKET", "SocketError", "other side closed",
        "connection reset", "connection closed", "ECONNRESET",
        "ECONNREFUSED", "socket hang up", "EPIPE", "network",
        "SOCKET_ERROR_RETRY_EXHAUSTED",
        # REMOVED: "PROCESS_EXIT_NO_DONE" — this is NOT a transient network error.
        # It means node exited cleanly without writing done_file, which is a logic
        # error or early kill. Retrying it endlessly loops without progress.
        # Node runner exit codes / termination patterns
        "terminated:", "fetch failed", "UND_ERR",
        # Node unhandledRejection / uncaughtException socket errors
        # These are written by jarvis_sdk_runner.mjs when process.on('unhandledRejection')
        # fires and node exits with code 2 — the done_file gets "SOCKET_UNHANDLED:..." error
        "SOCKET_UNHANDLED", "SOCKET_UNCAUGHT",
        # Any unhandled rejection that caused node to crash
        "UNHANDLED_REJECTION", "UNCAUGHT_EXCEPTION",
    )
    _MAX_RETRIES      = 3
    _RETRY_DELAYS     = (3.0, 8.0, 20.0)   # seconds, exponential backoff

    # Tool-loop patterns: Cline SDK detected repeated identical tool calls.
    # NOT transient network errors — require strategy change in next iteration.
    _TOOL_LOOP_PATTERNS = (
        "consecutive identical calls",
        "repeated tool",
        "tool loop detected",
        "same tool call",
        "identical tool calls",
        "TOOL_LOOP:",
        # Cline SDK internal message format variants
        "detected 5 consecutive",
        "detected 3 consecutive",
        "stopping to avoid a loop",
        # Cline SDK event type emitted for tool execution failures (incl. loop guard)
        "tool_execution_failed",
        "tool loop",
    )

    @classmethod
    def _is_transient_error(cls, msg: str) -> bool:
        m = (msg or "").lower()
        return any(t.lower() in m for t in cls._TRANSIENT_ERRORS)

    @classmethod
    def _is_tool_loop_error(cls, msg: str) -> bool:
        """Return True if the error indicates Cline SDK detected a tool-call loop."""
        m = (msg or "").lower()
        return any(t.lower() in m for t in cls._TOOL_LOOP_PATTERNS)

    def _execute(self, task: TaskMessage) -> None:
        last_result = None
        last_err    = ""
        try:
            for attempt in range(self._MAX_RETRIES + 1):
                if attempt > 0:
                    delay = self._RETRY_DELAYS[min(attempt - 1, len(self._RETRY_DELAYS) - 1)]
                    log(action=f"cline_sdk.retry attempt={attempt} delay={delay}s err={last_err[:80]}",
                        category="CODE", risk="MEDIUM", result="RETRY")
                    time.sleep(delay)
                try:
                    last_result = self._run_sdk_task(task)
                except Exception as e:
                    last_err = str(e)
                    last_result = _fail(task.project_id, task.iteration,
                                        f"SDK error: {e}", str(e))
                # Check if result is transient failure
                if last_result and last_result.status == "failure":
                    err_msg = last_result.error or ""
                    if self._is_transient_error(err_msg):
                        last_err = err_msg
                        if attempt < self._MAX_RETRIES:
                            log(action=f"cline_sdk.transient_error attempt={attempt} err={err_msg[:80]}",
                                category="CODE", risk="MEDIUM", result="WILL_RETRY")
                            continue
                        else:
                            log(action=f"cline_sdk.retry_exhausted err={err_msg[:80]}",
                                category="CODE", risk="HIGH", result="FAIL")
                break  # success or non-transient error
        except Exception as _exec_ex:
            # P2 DEADLOCK FIX: If _execute() dies unexpectedly, always put a
            # result so get_result() does not block for its full timeout.
            log(action=f"cline_sdk._execute unhandled: {_exec_ex}",
                category="CODE", risk="HIGH", result="FAIL")
            if last_result is None:
                last_result = _fail(task.project_id, task.iteration,
                                    f"EXECUTE_DIED: {_exec_ex}", "EXECUTE_DIED")
        finally:
            # Always put a result — prevents get_result() deadlock
            if last_result is None:
                last_result = _fail(task.project_id, task.iteration,
                                    "EXECUTE_NO_RESULT", "EXECUTE_NO_RESULT")
            self._result_q.put(last_result)

    def _workspace_for(self, task: TaskMessage) -> pathlib.Path:
        # Use task.workspace directly if provided and valid absolute path
        if hasattr(task, "workspace") and task.workspace and str(task.workspace).strip():
            ws = pathlib.Path(task.workspace)
            if ws.is_absolute():
                ws.mkdir(parents=True, exist_ok=True)
                return ws
        safe = re.sub(r"[^a-zA-Z0-9_\-]", "_", task.project_id)[:40]
        ws = self._ws_root / f"{safe}_i{task.iteration}"
        ws.mkdir(parents=True, exist_ok=True)
        return ws

    def _validate_workspace(self, ws: pathlib.Path) -> bool:
        try:
            s = str(ws)
            if "\x00" in s or "..\\" in s or "../" in s:
                log_blocked("cline_sdk", f"traversal: {ws}")
                return False
            # Reject UNC paths
            if s.startswith("\\\\") or s.startswith("//"):
                log_blocked("cline_sdk", f"UNC path: {ws}")
                return False
            resolved = ws.resolve()
            base = self._ws_root.resolve()
            # Accept if ws is under ws_root
            try:
                resolved.relative_to(base)
                return True
            except ValueError:
                pass
            # Accept if ws is under the user's home directory
            # This allows --dir targets like C:\Users\<kullanici>\projeler\...
            # while still blocking system paths and UNC paths.
            try:
                home = pathlib.Path.home().resolve()
                resolved.relative_to(home)
                # Additional safety: reject known sensitive subdirs
                rel = str(resolved).lower()
                _BLOCKED = ("\\appdata\\roaming\\microsoft",
                            "\\appdata\\local\\microsoft",
                            "\\windows\\", "\\system32\\",
                            "\\program files", "\\programdata")
                if any(b in rel for b in _BLOCKED):
                    log_blocked("cline_sdk", f"sensitive path: {ws}")
                    return False
                return True
            except ValueError:
                pass
            # Reject: not under ws_root or home
            log_blocked("cline_sdk", f"traversal outside ws_root/home: {ws}")
            return False
        except Exception:
            log_blocked("cline_sdk", f"error: {ws}")
            return False

    def _cancel_node(self) -> None:
        with self._lock:
            proc = self._node_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate(); time.sleep(0.3)
                if proc.poll() is None: proc.kill()
            except Exception:
                pass

    def _run_sdk_task(self, task: TaskMessage) -> ResultMessage:
        api_key = _read_api_key()
        if not api_key:
            return _fail(task.project_id, task.iteration,
                         "CONFIGURATION_ERROR", "CONFIGURATION_ERROR")
        ws = self._workspace_for(task)
        if not self._validate_workspace(ws):
            return _fail(task.project_id, task.iteration,
                         "SECURITY_ERROR", "SECURITY_ERROR")
        parts = [task.instruction]
        if task.requirements:
            parts.append("Requirements: " + "; ".join(task.requirements))
        parts.append(f"Working directory: {str(ws).replace(chr(92), chr(47))}")
        parts.append("Do not ask questions. Complete all tasks.")
        prompt = "\n".join(parts)
        if _NULL_BYTE_RE.search(prompt):
            log_blocked("cline_sdk", "null byte")
            return _fail(task.project_id, task.iteration,
                         "SECURITY_ERROR: null byte", "SECURITY_ERROR")
        node_exe = _find_node()
        if not node_exe:
            return _fail(task.project_id, task.iteration,
                         "NODE_NOT_FOUND", "NODE_NOT_FOUND")
        # Write script to workspace (not tmp) — Windows Defender scans tmp dirs aggressively
        if True:
            tmp_p = ws  # use workspace dir directly
            script_file = ws / ".jarvis_run_agent.mjs"
            log_file    = ws / ".jarvis_agent.log"
            done_file   = ws / ".jarvis_done.json"
            # Load runner from external .mjs template
            _runner_tpl_path = pathlib.Path(__file__).parent / "jarvis_sdk_runner.mjs"
            _runner_tpl = _runner_tpl_path.read_text(encoding="utf-8")
            # target_ws: user-specified project dir (from --dir / proje:)
            # Passed as __TWS__ placeholder — empty string means "use JARVIS workspace"
            _target_ws = ""
            if hasattr(task, "target_workspace") and task.target_workspace:
                _tw = pathlib.Path(task.target_workspace)
                if _tw.is_absolute() and self._validate_workspace(_tw):
                    _target_ws = str(_tw).replace("\\", "/")
            script_src = (
                _runner_tpl
                .replace("__LOG__", _js_str(str(log_file)))
                .replace("__DONE__", _js_str(str(done_file)))
                .replace("__WS__", _js_str(str(ws).replace("\\", "/")))
                .replace("__TWS__", _js_str(_target_ws))
                .replace("__PROMPT__", _escape_js(prompt))
                .replace("__PROVIDER__", _js_str(self._provider))
                .replace("__MODEL__", _js_str(self._model))
                .replace("__BURL__", _js_str(self._base_url))
                .replace("__KEY__", _js_str(api_key))
                .replace("__CORE__", _js_str(str(_CLINE_CORE_JS).replace("\\", "/")))
                .replace("__MXT__", str(MAX_TOOL_CALLS))
                .replace("__TMS__", str(self._timeout * 1000))
                .replace("__PMS__", str(PYTEST_TIMEOUT * 1000))
            )
            script_file.write_text(script_src, encoding="utf-8")
            # CRITICAL: Remove stale done_file before starting new attempt
            # Without this, retry reads the old done_file immediately and
            # returns a false result (either old success or old failure).
            if done_file.exists():
                try:
                    done_file.unlink()
                    log(action="cline_sdk.stale_done_removed",
                        category="CODE", risk="LOW", result="OK")
                except Exception as _e:
                    log(action=f"cline_sdk.stale_done_remove_failed: {_e}",
                        category="CODE", risk="LOW", result="WARN")
            log(action=f"cline_sdk.start ws={ws.name}",
                category="CODE", risk="LOW", result="STARTING")
            try:
                # WINDOWS DEADLOCK FIX: Do NOT use a Python file handle for node stdout/stderr.
                # When stdout=file_handle and proc.kill() is called, Windows keeps the file
                # handle alive until Python closes it — proc.wait() then blocks indefinitely.
                # Solution: Redirect stdout/stderr to DEVNULL. The real agent log is written
                # by lg() inside jarvis_sdk_runner.mjs directly to .jarvis_agent.log (not stdout).
                # A minimal .nodeout stub is created so downstream code that checks it still works.
                node_out_f = None  # no file handle — DEVNULL redirect
                _nodeout_path = pathlib.Path(str(log_file) + ".nodeout")
                try:
                    _nodeout_path.write_text("", encoding="utf-8")
                except Exception:
                    pass
                try:
                    # Use --max-old-space-size for large ESM bundles
                    # NODE_DISABLE_COLORS avoids ANSI escape in file output
                    # Build clean env for node — exclude JARVIS/Python vars
                    # that could interfere with @cline/core tool discovery
                    _exclude_keys = {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
                                     "JARVIS_ROOT", "JARVIS_ENV", "VIRTUAL_ENV"}
                    node_env = {k: v for k, v in os.environ.items()
                                if k not in _exclude_keys}
                    node_env["NODE_DISABLE_COLORS"] = "1"
                    node_env["NO_COLOR"] = "1"
                    # CRITICAL FIX: Run node from cline package root, NOT workspace.
                    # @cline/core imports bare specifiers like @opentelemetry/*, @cline/shared, etc.
                    # These packages live in cline/node_modules/ — Node.js resolves bare specifiers
                    # by walking up from cwd. If cwd=workspace (no node_modules), resolution fails
                    # silently and import() hangs indefinitely.
                    # Solution: cwd = cline package root where node_modules/ contains all deps.
                    _cline_pkg_root = _CLINE_CORE_JS.parent.parent.parent.parent.parent  # .../npm/node_modules/cline
                    _node_cwd = str(_cline_pkg_root) if _cline_pkg_root.is_dir() else str(ws)
                    log(action=f"cline_sdk.node_cwd={_node_cwd}",
                        category="CODE", risk="LOW", result="INFO")
                    # CRITICAL FIX: stdout/stderr must NOT be DEVNULL.
                    # @cline/core writes to stdout during ESM import (Node 24+).
                    # DEVNULL causes the write to block the event loop indefinitely.
                    # Fix: redirect to a log file (avoids pipe deadlock AND keeps logs).
                    _nodeout_path = ws / ".jarvis_node_stdout.log"
                    try:
                        _nodeout_path.write_text("", encoding="utf-8")
                    except Exception:
                        pass
                    with self._lock:
                        _node_log_f = open(_nodeout_path, "ab")
                        self._node_proc = subprocess.Popen(
                            [node_exe, "--max-old-space-size=512", str(script_file)],
                            stdout=_node_log_f, stderr=_node_log_f,
                            cwd=_node_cwd, shell=False,
                            env=node_env)
                        _node_log_f.close()  # child inherits fd; parent closes its copy
                    proc = self._node_proc
                    # Snapshot pre-existing files BEFORE node starts
                    _pre_existing = set(f.name for f in ws.iterdir()
                                        if f.is_file() and not f.name.startswith("."))
                    # ── Watchdog thread — kills node if poll loop itself hangs ─────
                    # poll loop runs time.sleep(3) which should not block, but if the
                    # OS or Windows defender freezes the thread, the watchdog provides
                    # an independent hard deadline from a separate thread.
                    _watchdog_stop = threading.Event()
                    _watchdog_deadline = time.time() + self._timeout + 30  # 30s grace

                    def _watchdog_fn(proc_ref, df, deadline, stop_ev, ws_ref):
                        while not stop_ev.wait(timeout=10):
                            if time.time() > deadline:
                                # Hard kill — poll loop did not finish in time
                                try:
                                    if proc_ref.poll() is None:
                                        proc_ref.kill()
                                except Exception:
                                    pass
                                # Write done_file if missing
                                if not df.exists():
                                    try:
                                        _fl = [f.name for f in ws_ref.iterdir()
                                               if not f.name.startswith(".")]
                                    except Exception:
                                        _fl = []
                                    try:
                                        df.write_text(json.dumps({
                                            "success": False,
                                            "error": "SDK_TIMEOUT_WATCHDOG",
                                            "files": _fl, "pytest_rc": -1,
                                            "pytest_output": ""}), encoding="utf-8")
                                    except Exception:
                                        pass
                                return
                            # Also stop if done_file appears
                            if df.exists():
                                return

                    _watchdog_t = threading.Thread(
                        target=_watchdog_fn,
                        args=(proc, done_file, _watchdog_deadline,
                              _watchdog_stop, ws),
                        daemon=True, name="jarvis-node-watchdog")
                    _watchdog_t.start()

                    # Poll for done_file; kill node if done_file appears or timeout
                    _poll_start = time.time()
                    _poll_interval = 3.0
                    _node_done = False
                    while time.time() - _poll_start < self._timeout:
                        # Check if node exited
                        if proc.poll() is not None:
                            _node_done = True
                            break
                        # Check if done_file written
                        if done_file.exists():
                            _node_done = True
                            break
                        # REMOVED: early_success heuristic.
                        # Rationale: running pytest while node is still active and writing
                        # done_file ourselves while node hasn't called submit_and_exit is
                        # incorrect — it kills a task that may still have pending LLM
                        # evaluation steps, and produces PROCESS_EXIT_NO_DONE on the node
                        # side (because Python kills it before it finishes).
                        # The correct behaviour: wait for node to write done_file itself.
                        # Node's jarvis_sdk_runner.mjs handles pytest and done_file writing.
                        time.sleep(_poll_interval)
                    # Stop watchdog — poll loop finished (timeout or done_file)
                    _watchdog_stop.set()

                    if not _node_done:
                        # Timeout — kill node, collect what we have
                        proc.kill()
                        # node_out_f is None (DEVNULL) — no file to close
                        # proc.wait() is safe because there's no pipe/file deadlock
                        try: proc.wait(timeout=5)
                        except Exception: pass
                        # Write partial done_file if missing
                        if not done_file.exists():
                            _flist = [f.name for f in ws.iterdir()
                                      if not f.name.startswith(".")]
                            done_file.write_text(json.dumps({
                                "success": False, "error": "SDK_TIMEOUT",
                                "files": _flist, "pytest_rc": -1,
                                "pytest_output": ""}), encoding="utf-8")
                    else:
                        # Node done naturally — wait briefly for cleanup
                        # node_out_f is None (DEVNULL) — no file to close
                        try: proc.wait(timeout=5)
                        except Exception: pass
                        # If node exited early without done_file, read log and
                        # write a transient-error done_file so retry logic fires
                        if not done_file.exists():
                            # node_out_f is None (DEVNULL) — nothing to flush
                            _early_log = ""
                            try:
                                _early_log = log_file.read_text(encoding="utf-8",
                                                                 errors="replace")[-2000:]
                            except Exception:
                                pass
                            # Also grab whatever node wrote to its stdout file
                            try:
                                _node_stdout = Path(str(log_file) + ".nodeout")
                                if _node_stdout.exists():
                                    _early_log += _node_stdout.read_text(
                                        encoding="utf-8", errors="replace")[-1000:]
                            except Exception:
                                pass
                            _transient = any(
                                p.lower() in _early_log.lower()
                                for p in self._TRANSIENT_ERRORS
                            )
                            _err_label = "PROCESS_EXIT_NO_DONE"
                            for _tp in self._TRANSIENT_ERRORS:
                                if _tp.lower() in _early_log.lower():
                                    _err_label = f"TRANSIENT:{_tp}"
                                    break
                            _flist2 = []
                            try:
                                _flist2 = [f.name for f in ws.iterdir()
                                           if not f.name.startswith(".")]
                            except Exception:
                                pass
                            done_file.write_text(json.dumps({
                                "success": False,
                                "error": f"{_err_label}: exit_code={proc.returncode} "
                                         f"log_tail={_early_log[-300:]}",
                                "files": _flist2,
                                "pytest_rc": -1,
                                "pytest_output": "",
                                "transient": _transient,
                            }), encoding="utf-8")
                    with self._lock:
                        self._node_proc = None
                finally:
                    # node_out_f is None when stdout=DEVNULL — nothing to close
                    if node_out_f is not None:
                        try: node_out_f.close()
                        except Exception: pass
                    # P0 SECURITY FIX: Delete script file after use.
                    # The runner script contains the API key in plaintext.
                    # Leaving it on disk risks key exposure via logs or VCS.
                    try:
                        if script_file.exists():
                            script_file.unlink()
                    except Exception:
                        pass
            except Exception as e:
                return _fail(task.project_id, task.iteration,
                             f"NODE_START_FAILED: {e}", "NODE_START_FAILED")
            done_data = {}; agent_log = ""
            if done_file.exists():
                try: done_data = json.loads(done_file.read_text(encoding="utf-8"))
                except Exception: pass
            if log_file.exists():
                try: agent_log = log_file.read_text(encoding="utf-8")[-3000:]
                except Exception: pass
            success    = done_data.get("success", False)
            error_msg  = done_data.get("error")
            files_list = done_data.get("files", [])
            pytest_rc  = done_data.get("pytest_rc", -1)
            pytest_out = done_data.get("pytest_output", "")
            passed, failed = _parse_pytest_counts(pytest_out)
            status  = "success" if success else "failure"
            summary = (f"Cline SDK: {len(files_list)} files, "
                       f"pytest {passed}p/{failed}f rc={pytest_rc}")
            log(action=f"cline_sdk.done success={success} files={len(files_list)} "
                        f"pytest={passed}p/{failed}f",
                category="CODE", risk="LOW", result=status.upper())
            # If no explicit error from done file, scan agent log for transient errors
            # so _is_transient_error() can detect them and trigger retry
            if not success and not error_msg and agent_log:
                for _pat in self._TRANSIENT_ERRORS:
                    if _pat.lower() in agent_log.lower():
                        error_msg = f"TRANSIENT_FROM_LOG:{_pat}: {agent_log[-300:]}"
                        break
                if not error_msg:
                    # Generic process failure — also mark as transient for one retry
                    error_msg = f"PROCESS_EXIT_NO_DONE: {agent_log[-300:]}"
            err = error_msg or (agent_log[-500:] if not success else None)
            return ResultMessage(
                type="result",
                project_id=task.project_id, iteration=task.iteration,
                status=status, summary=summary,
                changed_files=files_list,
                tests=TestResult(passed=passed, failed=failed,
                                 command="python -m pytest", output=pytest_out),
                error=err)

# JS template: {{}} = literal { }, {} = Python format placeholder
_NODE_RUNNER = (
    "import {{readFileSync,writeFileSync,mkdirSync,readdirSync,existsSync}} from 'node:fs';\n"
    "import {{execSync}} from 'node:child_process';\n"
    "import {{pathToFileURL}} from 'node:url';\n"
    "const LOG={log_file},DONE={done_file},WS={workspace},PROMPT={prompt};\n"
    "const PROVIDER={provider},MODEL={model},BURL={base_url},KEY={api_key};\n"
    "const CORE={core_js},MXT={max_tool_calls},TMS={timeout_ms},PMS={pytest_timeout_ms};\n"
    "function lg(m){{const l=`[${{new Date().toISOString().slice(11,19)}}] ${{m}}`;console.log(l);"
    "try{{writeFileSync(LOG,l+'\\n',{{flag:'a'}})}}catch{{}}}}\n"
    "function dn(ok,er,fi,rc,out){{writeFileSync(DONE,JSON.stringify({{success:ok,error:er||null,"
    "files:fi||[],pytest_rc:rc,pytest_output:out||''}}));lg(`DONE ok=${{ok}}`)}}\n"
    "try{{writeFileSync(LOG,'')}}catch{{}}\n"
    "lg('SDK runner v2');mkdirSync(WS,{{recursive:true}});\n"
    "let core;try{{core=await import(pathToFileURL(CORE).href);lg('core ok')}}"
    "catch(e){{dn(false,`IMPORT:${{e.message?.slice(0,80)}}`,[],-1,'');process.exit(1)}}\n"
    "const {{createAgentRuntime,createBuiltinTools,createProviderConfig}}=core;\n"
    "let pc;try{{pc=createProviderConfig({{provider:PROVIDER,model:MODEL,apiKey:KEY,baseUrl:BURL}});"
    "lg('prov ok')}}catch(e){{dn(false,`PROV:${{e.message?.slice(0,80)}}`,[],-1,'');process.exit(1)}}\n"
    "let tools=[];try{{tools=createBuiltinTools({{cwd:WS,workspaceRoot:WS,enableSubmitAndExit:true,"
    "executorOptions:{{bash:{{cwd:WS}}}}}});"
    "lg(`tools=${{Array.isArray(tools)?tools.length:0}} names=${{Array.isArray(tools)?tools.map(t=>t.name||t.id||'?').join(','):''}}`)}}catch(e){{lg(`tools warn:${{e.message?.slice(0,60)}}`)}}\n"
    "let agent;try{{agent=createAgentRuntime({{...pc,cwd:WS,workspaceRoot:WS,mode:'act',"
    "tools:Array.isArray(tools)?tools:[]}});lg('agent ok')}}"
    "catch(e){{dn(false,`AGENT:${{e.message?.slice(0,80)}}`,[],-1,'');process.exit(1)}}\n"
    "let tc=0,done=false;\n"
    "agent.subscribe(ev=>{{try{{\n"
    "  if(ev.type==='tool-started'){{tc++;lg(`T[${{tc}}]:${{ev.toolName||''}}`);"
    "if(tc>MXT){{lg('MAX_TOOLS');finish(false,'MAX_TOOLS_EXCEEDED')}}}}\n"
    "  if(ev.type==='run-finished'){{lg(`run-finished status=${{ev.snapshot?.status}}`);finish(true,null)}}\n"
    "  if(ev.type==='run-error'){{lg(`run-error ${{JSON.stringify(ev).slice(0,100)}}`);finish(false,`RUN_ERROR`)}}\n"
    "}}catch{{}}}});\n"
    "function finish(ok,er){{if(done)return;done=true;\n"
    "clearTimeout(tmr);\n"
    "let files=[];try{{files=readdirSync(WS).filter(f=>!f.startsWith('.'))}}catch{{}}\n"
    "const tf=files.filter(f=>f.startsWith('test_')||f.endsWith('_test.py'));\n"
    "let rc=-1,out='';\n"
    "if(tf.length>0){{try{{out=execSync(`python -m pytest ${{tf.join(' ')}} -v 2>&1`,"
    "{{cwd:WS,timeout:PMS,encoding:'utf-8'}});rc=0;lg('pytest PASS')}}"
    "catch(e){{out=(e.stdout||e.message||'').slice(0,3000);rc=e.status||1;lg(`pytest rc=${{rc}}`)}}}}\n"
    "dn(ok&&(rc===0||tf.length===0),er,files,rc,out);setTimeout(()=>process.exit(ok?0:1),500);}}\n"
    "const tmr=setTimeout(()=>{{lg('TIMEOUT');finish(false,'TIMEOUT')}},TMS);\n"
    "lg('calling agent.run...');\n"
    "const FULL_PROMPT=`You are working in directory: ${{WS}}\nAll files MUST be created inside: ${{WS}}\n\n${{PROMPT}}\nWhen all tasks are done, you MUST call the submit_and_exit tool.`;\n"
    "agent.run(FULL_PROMPT).then(r=>{{lg(`run resolved status=${{r?.status}}`);if(!done)finish(r?.status==='completed',null)}}).catch(e=>{{lg(`run threw:${{e.message?.slice(0,80)}}`);if(!done)finish(false,`RUN_THREW:${{e.message?.slice(0,40)}}`)}});\n"
)
