from __future__ import annotations
import threading, time, uuid
from enum import Enum
from typing import Optional

from core.client_protocol import (
    TaskMessage, ResultMessage, TestResult, MsgType, ProtocolError,
)
from core.client_bridge import LocalTransport
from core.logger import log


class Scenario(str, Enum):
    SUCCESS_FIRST  = "SUCCESS_FIRST_ATTEMPT"
    FAIL_THEN_FIX  = "FAIL_THEN_FIX"
    MAX_ITERATIONS = "MAX_ITERATIONS"
    CLIENT_ERROR   = "CLIENT_ERROR"
    CLIENT_CANCEL  = "CLIENT_CANCEL"


class FakeCodingClient:
    def __init__(self, transport: LocalTransport, scenario: Scenario = Scenario.SUCCESS_FIRST,
                 fail_until_iter: int = 2):
        self._transport     = transport
        self._scenario      = scenario
        self._fail_until    = fail_until_iter
        self._lock          = threading.RLock()
        self._seen_tasks:   set = set()
        self._iter_counts:  dict = {}
        self._running       = False
        self._thread: Optional[threading.Thread] = None

    def start(self):
        with self._lock:
            if self._running: return
            self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        with self._lock: self._running = False
        if self._thread: self._thread.join(timeout=1.5)

    def _loop(self):
        while True:
            with self._lock:
                if not self._running: break
            msg = self._transport.get_sent_message(timeout=0.3)
            if msg is None: continue
            try:
                self._handle(msg)
            except Exception as exc:
                log(action=f"fake_client.error:{exc}", category="CODE", risk="HIGH", result="ERROR")

    def _handle(self, msg: dict):
        t = msg.get("type")
        if t != MsgType.TASK.value: return
        task = TaskMessage.from_dict(msg)
        pid  = task.project_id
        itr  = task.iteration
        task_key = f"{pid}:{itr}"

        with self._lock:
            if task_key in self._seen_tasks:
                log(action=f"fake_client.duplicate_rejected:{task_key}",
                    category="CODE", risk="HIGH", result="ERROR")
                return
            self._seen_tasks.add(task_key)
            self._iter_counts[pid] = self._iter_counts.get(pid, 0) + 1

        result = self._make_result(task)
        self._transport.inject_client_message(result.to_dict())

    def _make_result(self, task: TaskMessage) -> ResultMessage:
        pid = task.project_id; itr = task.iteration
        scen = self._scenario

        if scen == Scenario.SUCCESS_FIRST:
            return self._success(pid, itr, "Code generated successfully.")

        if scen == Scenario.FAIL_THEN_FIX:
            if itr < self._fail_until:
                return self._failure(pid, itr, "Tests failed: assertion error",
                                     "FAILED: test_main AssertionError")
            return self._success(pid, itr, "Fixed and tests pass.")

        if scen == Scenario.MAX_ITERATIONS:
            return self._failure(pid, itr, "Always failing", "FAILED: persistent error")

        if scen == Scenario.CLIENT_ERROR:
            return ResultMessage.from_dict({
                "type": MsgType.RESULT.value, "project_id": pid, "iteration": itr,
                "status": "failure", "summary": "Client internal error",
                "changed_files": [], "tests": {"passed": 0, "failed": 0, "command": "", "output": ""},
                "error": "CLIENT_INTERNAL_ERROR",
            })

        if scen == Scenario.CLIENT_CANCEL:
            return self._failure(pid, itr, "Client cancelled", "CANCELLED")

        return self._success(pid, itr, "Default success.")

    def _success(self, pid, itr, summary) -> ResultMessage:
        return ResultMessage.from_dict({
            "type": MsgType.RESULT.value, "project_id": pid, "iteration": itr,
            "status": "success", "summary": summary,
            "changed_files": ["app.py", "test_app.py"],
            "tests": {"passed": 3, "failed": 0, "command": "pytest", "output": "3 passed"},
            "error": None,
        })

    def _failure(self, pid, itr, summary, output) -> ResultMessage:
        return ResultMessage.from_dict({
            "type": MsgType.RESULT.value, "project_id": pid, "iteration": itr,
            "status": "failure", "summary": summary,
            "changed_files": ["app.py"],
            "tests": {"passed": 0, "failed": 1, "command": "pytest", "output": output},
            "error": summary,
        })


def make_bridge_with_fake_client(scenario=Scenario.SUCCESS_FIRST, fail_until=2,
                                  state_dir=None):
    import tempfile, pathlib
    from core.client_bridge import ClientBridge, LocalTransport as LT
    transport = LT()
    sd = state_dir or pathlib.Path(tempfile.mkdtemp())
    bridge    = ClientBridge(transport=transport, state_dir=sd)
    bridge.register_client("fake_client")
    client = FakeCodingClient(transport=transport, scenario=scenario, fail_until_iter=fail_until)
    client.start()
    return bridge, client
