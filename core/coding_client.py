"""
core/coding_client.py  —  Phase 6C
Abstract CodingClient interface + StandaloneCoderClient implementation.

StandaloneCoderClient:
  - Uses JARVIS AI bridge to generate code from instruction
  - Writes real files to workspace
  - Runs pytest and captures real results
  - Returns structured ResultMessage
  - NO UI automation, NO Cline, NO clipboard
"""
from __future__ import annotations

import abc, json, os, pathlib, re, subprocess, sys, threading, queue
from typing import Optional

from core.client_protocol import TaskMessage, ResultMessage, TestResult, ProtocolError
from core.security_patterns import MAX_AI_PROMPT_CHARS
from core.logger import log
from core.jarvis_paths import JARVIS_ROOT

PYTHON_EXE          = sys.executable
MAX_FILE_WRITE_SIZE = 512_000
MAX_FILES_PER_TASK  = 20
SAFE_FILENAME_RE    = re.compile(r'^[\w\-\./ ]+$')
PYTEST_TIMEOUT      = 60


# ── Abstract interface ────────────────────────────────────────────────────────

class CodingClient(abc.ABC):
    """Generic coding client interface. Implementations must not use UI automation."""

    @abc.abstractmethod
    def connect(self) -> bool: ...

    @abc.abstractmethod
    def disconnect(self) -> None: ...

    @abc.abstractmethod
    def submit_task(self, task: TaskMessage) -> bool: ...

    @abc.abstractmethod
    def get_result(self, timeout: float = 60.0) -> Optional[ResultMessage]: ...

    @abc.abstractmethod
    def cancel_task(self, project_id: str) -> bool: ...

    @abc.abstractmethod
    def get_status(self) -> dict: ...


# ── Standalone implementation — part 1 ───────────────────────────────────────

class StandaloneCoderClient(CodingClient):
    """
    Real coding client using JARVIS AI engine.
    Generates code, writes real files, runs real pytest.
    NO UI automation. NO Cline. NO clipboard.
    """

    def __init__(self, workspace_root: Optional[str] = None,
                 python_exe: Optional[str] = None):
        self._workspace_root = pathlib.Path(
            workspace_root or (JARVIS_ROOT / "workspace")
        )
        self._python = python_exe or PYTHON_EXE
        self._connected = False
        self._lock = threading.RLock()
        self._pending: Optional[TaskMessage] = None
        self._result_queue: queue.Queue = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()

    def connect(self) -> bool:
        with self._lock:
            self._connected = True
            self._stop_evt.clear()
        log(action="standalone_coder.connect", category="CODE", risk="LOW", result="OK")
        return True

    def disconnect(self) -> None:
        with self._lock:
            self._connected = False
            self._stop_evt.set()
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=3)
        log(action="standalone_coder.disconnect", category="CODE", risk="LOW", result="OK")

    def submit_task(self, task: TaskMessage) -> bool:
        if not isinstance(task, TaskMessage):
            raise ProtocolError("task must be TaskMessage")
        with self._lock:
            if not self._connected:
                return False
            self._pending = task
        self._worker = threading.Thread(target=self._execute, args=(task,), daemon=True)
        self._worker.start()
        log(action=f"standalone_coder.submit:{task.project_id}:{task.iteration}",
            category="CODE", risk="LOW", result="OK")
        return True

    def get_result(self, timeout: float = 60.0) -> Optional[ResultMessage]:
        try:
            return self._result_queue.get(timeout=timeout)
        except Exception:
            return None

    def cancel_task(self, project_id: str) -> bool:
        self._stop_evt.set()
        log(action=f"standalone_coder.cancel:{project_id}",
            category="CODE", risk="LOW", result="OK")
        return True

    def get_status(self) -> dict:
        with self._lock:
            return {
                "connected": self._connected,
                "pending": self._pending.project_id if self._pending else None,
                "worker_alive": self._worker.is_alive() if self._worker else False,
            }

    # ── Worker ───────────────────────────────────────────────────────────────

    def _execute(self, task: TaskMessage) -> None:
        pid = task.project_id
        itr = task.iteration
        ws  = self._workspace_root / pid
        ws.mkdir(parents=True, exist_ok=True)
        try:
            files, ai_error = self._ai_generate(task, ws)
            if ai_error and not files:
                self._result_queue.put(self._make_failure(
                    pid, itr, f"AI_ERROR: {ai_error}", ai_error))
                return
            write_error = self._write_files(files, ws)
            if write_error:
                self._result_queue.put(self._make_failure(
                    pid, itr, write_error, write_error))
                return
            self._maybe_install(ws)
            test_result = self._run_pytest(ws)
            changed = [str(f.relative_to(ws)) for f in ws.rglob("*.py")
                       if f.is_file()][:MAX_FILES_PER_TASK]
            status = "success" if (test_result.failed == 0 and test_result.passed > 0) \
                     else "failure"
            error = None if status == "success" else \
                    f"Tests: {test_result.passed}p/{test_result.failed}f"
            result = ResultMessage.from_dict({
                "type": "result", "project_id": pid, "iteration": itr,
                "status": status,
                "summary": f"iter={itr} {status}: {test_result.passed}p/{test_result.failed}f",
                "changed_files": changed,
                "tests": {"passed": test_result.passed, "failed": test_result.failed,
                          "command": test_result.command,
                          "output": test_result.output[-2000:]},
                "error": error,
            })
            self._result_queue.put(result)
            log(action=f"standalone_coder.done:{pid}:{itr}:{status}",
                category="CODE", risk="LOW", result="OK")
        except Exception as exc:
            log(action=f"standalone_coder.error:{pid}:{exc}",
                category="CODE", risk="HIGH", result="ERROR")
            self._result_queue.put(self._make_failure(
                pid, itr, f"UNEXPECTED: {exc}", str(exc)))

    # ── AI generation ─────────────────────────────────────────────────────────

    def _ai_generate(self, task: TaskMessage, ws: pathlib.Path):
        from core.ai_bridge import generate_code as ai_gen
        existing = self._read_existing(ws)
        prompt = self._build_prompt(task, existing)
        resp = ai_gen(prompt)
        if not resp.get("success"):
            return [], resp.get("error", "AI_UNAVAILABLE")
        return self._parse_files(resp.get("response", "")), None

    def _build_prompt(self, task: TaskMessage, existing: dict) -> str:
        ex_section = ""
        if existing:
            parts = [f"--- {n} ---\n{c[:600]}" for n, c in list(existing.items())[:3]]
            ex_section = "EXISTING FILES:\n" + "\n".join(parts) + "\n\n"
        reqs = "\n".join(f"- {r}" for r in (task.requirements or []))
        prompt = (
            f"You are a coding assistant. Generate Python code for this task.\n\n"
            f"TASK: {task.instruction}\n\n"
            f"REQUIREMENTS:\n{reqs or '(none)'}\n\n"
            f"{ex_section}"
            f'Respond ONLY with a JSON array: [{{"filename":"app.py","content":"..."}}]\n'
            f"Rules: test files must use pytest. No markdown fences.\n"
        )
        return prompt[:MAX_AI_PROMPT_CHARS]

    def _parse_files(self, raw: str) -> list:
        raw = raw.strip()
        for pattern in [r"```(?:json)?\s*(\[.*?\])\s*```", r"(\[.*?\])"]:
            m = re.search(pattern, raw, re.DOTALL)
            if m:
                try:
                    return self._validate_files(json.loads(m.group(1)))
                except json.JSONDecodeError:
                    pass
        try:
            items = json.loads(raw)
            if isinstance(items, list):
                return self._validate_files(items)
        except Exception:
            pass
        return []

    def _validate_files(self, items: list) -> list:
        valid = []
        for item in items[:MAX_FILES_PER_TASK]:
            if not isinstance(item, dict):
                continue
            fname   = str(item.get("filename", "")).strip()
            content = str(item.get("content", ""))
            if not fname or not SAFE_FILENAME_RE.match(fname):
                continue
            if ".." in fname or fname.startswith("/") or ":" in fname:
                continue
            valid.append({"filename": fname, "content": content[:MAX_FILE_WRITE_SIZE]})
        return valid

    # ── File I/O ──────────────────────────────────────────────────────────────

    def _write_files(self, files: list, ws: pathlib.Path) -> Optional[str]:
        if not files:
            return "NO_FILES_GENERATED"
        for f in files:
            target = (ws / f["filename"]).resolve()
            try:
                target.relative_to(ws.resolve())
            except ValueError:
                return f"PATH_TRAVERSAL: {f['filename']}"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f["content"], encoding="utf-8")
        return None

    def _read_existing(self, ws: pathlib.Path) -> dict:
        result = {}
        for p in ws.rglob("*.py"):
            if p.is_file() and len(result) < 5:
                try:
                    result[str(p.relative_to(ws))] = \
                        p.read_text(encoding="utf-8", errors="replace")[:800]
                except Exception:
                    pass
        return result

    # ── Install / Test ────────────────────────────────────────────────────────

    def _maybe_install(self, ws: pathlib.Path) -> None:
        try:
            r = subprocess.run([self._python, "-m", "pytest", "--version"],
                               capture_output=True, timeout=10)
            if r.returncode == 0:
                return
        except Exception:
            pass
        try:
            subprocess.run([self._python, "-m", "pip", "install", "pytest", "-q"],
                           capture_output=True, timeout=60)
        except Exception:
            pass

    def _run_pytest(self, ws: pathlib.Path) -> TestResult:
        cmd = [self._python, "-m", "pytest", str(ws),
               "--tb=short", "-q", "--no-header"]
        try:
            r = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8",
                errors="replace", cwd=str(ws), timeout=PYTEST_TIMEOUT,
                env={**os.environ, "PYTHONPATH": str(ws)}
            )
            combined = r.stdout + r.stderr
            passed = failed = 0
            for ln in combined.splitlines():
                m = re.search(r"(\d+) passed", ln)
                if m: passed = int(m.group(1))
                m2 = re.search(r"(\d+) failed", ln)
                if m2: failed = int(m2.group(1))
            return TestResult(passed=passed, failed=failed,
                              command=" ".join(cmd), output=combined[-3000:])
        except subprocess.TimeoutExpired:
            return TestResult(passed=0, failed=0,
                              command=" ".join(cmd), output="PYTEST_TIMEOUT")
        except Exception as exc:
            return TestResult(passed=0, failed=0,
                              command=" ".join(cmd), output=f"PYTEST_ERROR: {exc}")

    def _make_failure(self, pid, itr, summary, error) -> ResultMessage:
        return ResultMessage.from_dict({
            "type": "result", "project_id": pid, "iteration": itr,
            "status": "failure", "summary": summary, "changed_files": [],
            "tests": {"passed": 0, "failed": 0, "command": "", "output": ""},
            "error": error,
        })
