"""
core/cline_acp_coding_client.py — Phase 6C+ Production Adapter

ClineACPCodingClient: wraps ClineACPClient in the CodingClient interface
so FeedbackLoop can use real Cline ACP as its coding worker.

Security: shell=True NO, eval/exec/os.system NO.
"""
from __future__ import annotations

import re, subprocess, sys, threading, time, queue
from pathlib import Path
from typing import Optional

from core.coding_client import CodingClient
from core.client_protocol import TaskMessage, ResultMessage, TestResult, ProtocolError
from core.cline_acp_client import ClineACPClient, ACPError
from core.logger import log
from core.jarvis_paths import JARVIS_ROOT

PYTEST_TIMEOUT = 120
PYTHON_EXE     = sys.executable
_FATAL_ERRORS  = frozenset({ACPError.CLI_NOT_FOUND, ACPError.START_FAILED,
                             ACPError.INIT_FAILED})


class ClineACPCodingClient(CodingClient):
    """
    Production CodingClient backed by real Cline ACP.
    FeedbackLoop → ClineACPCodingClient → ClineACPClient → cline.cmd --acp
    → Real Claude → Real files → Real pytest → ResultMessage
    """

    def __init__(self, cli_path=None, timeout=600, base_workspace_dir=None):
        self._acp      = ClineACPClient(cli_path=cli_path, timeout=timeout,
                                        base_workspace_dir=base_workspace_dir)
        self._ws_root  = Path(base_workspace_dir or (JARVIS_ROOT / "workspace"))
        self._connected = False
        self._lock      = threading.RLock()
        self._result_q: queue.Queue = queue.Queue()
        self._worker:   Optional[threading.Thread] = None
        self._current:  Optional[TaskMessage] = None

    def connect(self) -> bool:
        if not self._acp.is_available():
            log(action="cline_acp_coding.connect: CLI not found",
                category="CODE", risk="HIGH", result="FAIL")
            return False
        with self._lock:
            self._connected = True
        log(action="cline_acp_coding.connect", category="CODE",
            risk="LOW", result="OK")
        return True

    def disconnect(self) -> None:
        with self._lock:
            self._connected = False
        self._acp.cancel()
        log(action="cline_acp_coding.disconnect", category="CODE",
            risk="LOW", result="OK")

    def submit_task(self, task: TaskMessage) -> bool:
        if not isinstance(task, TaskMessage):
            raise ProtocolError("task must be TaskMessage")
        with self._lock:
            if not self._connected:
                return False
            self._current = task
        self._worker = threading.Thread(
            target=self._execute, args=(task,), daemon=True)
        self._worker.start()
        log(action=f"cline_acp_coding.submit:{task.project_id}:{task.iteration}",
            category="CODE", risk="LOW", result="QUEUED")
        return True

    def get_result(self, timeout: float = 300.0) -> Optional[ResultMessage]:
        try:
            return self._result_q.get(timeout=timeout)
        except Exception:
            return None

    def cancel_task(self, project_id: str) -> bool:
        self._acp.cancel()
        log(action=f"cline_acp_coding.cancel:{project_id}",
            category="CODE", risk="MEDIUM", result="OK")
        return True

    def get_status(self) -> dict:
        with self._lock:
            return {
                "connected":       self._connected,
                "cline_available": self._acp.is_available(),
                "cline_running":   self._acp.is_running(),
                "pending": (self._current.project_id if self._current else None),
                "worker_alive": (self._worker.is_alive() if self._worker else False),
            }

    # ── Worker ────────────────────────────────────────────────────────────────

    def _execute(self, task: TaskMessage) -> None:
        pid, itr = task.project_id, task.iteration
        ws = self._ws_root / pid
        ws.mkdir(parents=True, exist_ok=True)
        log(action=f"cline_acp_coding.execute:{pid}:{itr}",
            category="CODE", risk="LOW", result="RUNNING")

        acp_result = self._acp.run_task(
            prompt=self._build_prompt(task), workspace=str(ws))

        if not acp_result.success and acp_result.error_type in _FATAL_ERRORS:
            self._result_q.put(self._make_failure(
                pid, itr,
                f"CLINE_ACP_FATAL: {acp_result.error}",
                acp_result.error or "ACP fatal error"))
            return

        test_result = self._run_pytest(ws)
        changed = [
            str(f.relative_to(ws))
            for f in ws.rglob("*")
            if f.is_file() and not any(p.startswith(".") for p in f.parts)
        ][:50]

        success = (test_result.passed > 0 and test_result.failed == 0)
        status  = "success" if success else "failure"
        summary = (f"iter={itr} {status}: "
                   f"{test_result.passed}p/{test_result.failed}f "
                   f"files={len(changed)}")
        error   = None if success else (
            acp_result.error or
            f"Tests: {test_result.passed}p/{test_result.failed}f")

        result = ResultMessage.from_dict({
            "type": "result", "project_id": pid, "iteration": itr,
            "status": status, "summary": summary[:500],
            "changed_files": changed,
            "tests": {"passed": test_result.passed, "failed": test_result.failed,
                      "command": test_result.command,
                      "output": test_result.output[-3000:]},
            "error": error,
        })
        self._result_q.put(result)
        log(action=f"cline_acp_coding.done:{pid}:{itr}:{status}",
            category="CODE", risk="LOW",
            result="OK" if success else "FAIL")

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _build_prompt(self, task: TaskMessage) -> str:
        lines = [
            f"Project: {task.project_id}",
            f"Iteration: {task.iteration}",
            "",
            "INSTRUCTION:",
            task.instruction,
        ]
        if task.requirements:
            lines += ["", "REQUIREMENTS:"]
            lines += [f"- {r}" for r in task.requirements[:20]]
        lines += [
            "",
            "RULES:",
            "- Create all files in the current workspace directory.",
            "- Do NOT ask the user questions.",
            "- Run pytest after creating files and fix any failures.",
            "- Ensure all tests pass before finishing.",
        ]
        return "\n".join(lines)

    def _run_pytest(self, ws: Path) -> TestResult:
        test_files = list(ws.glob("test_*.py")) + list(ws.glob("*_test.py"))
        if not test_files:
            return TestResult(passed=0, failed=0,
                              command="pytest (no test files)",
                              output="No test files found")
        cmd = [PYTHON_EXE, "-m", "pytest", "-q", "--tb=short", str(ws)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=PYTEST_TIMEOUT, cwd=str(ws), shell=False)
            output = (r.stdout + r.stderr)[-3000:]
            passed = failed = 0
            for line in r.stdout.splitlines():
                m = re.search(r"(\d+) passed", line)
                if m: passed = int(m.group(1))
                m = re.search(r"(\d+) failed", line)
                if m: failed = int(m.group(1))
            return TestResult(passed=passed, failed=failed,
                              command=" ".join(cmd), output=output)
        except subprocess.TimeoutExpired:
            return TestResult(passed=0, failed=1,
                              command=" ".join(cmd), output="pytest TIMEOUT")
        except Exception as e:
            return TestResult(passed=0, failed=1,
                              command=" ".join(cmd), output=str(e))

    def _make_failure(self, pid, itr, summary, error) -> ResultMessage:
        return ResultMessage.from_dict({
            "type": "result", "project_id": pid, "iteration": itr,
            "status": "failure", "summary": summary[:500],
            "changed_files": [], "error": error,
            "tests": {"passed": 0, "failed": 0, "command": "", "output": ""},
        })
