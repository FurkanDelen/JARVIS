from __future__ import annotations
import json, queue, threading, time
from pathlib import Path
from typing import Callable, Dict, Optional

from core.client_protocol import (
    TaskMessage, ResultMessage, HeartbeatMessage,
    CancelMessage, ErrorMessage, ProtocolError,
    TaskState, MsgType, parse_message,
)
from core.logger import log
from core.jarvis_paths import JARVIS_ROOT

BRIDGE_STATE_DIR = JARVIS_ROOT / "bridge_state"
MAX_CLIENTS = 32; MAX_TASKS = 256; HEARTBEAT_TTL = 60


class TransportError(RuntimeError): pass


class BaseTransport:
    def send(self, client_id: str, message: dict) -> bool: raise NotImplementedError
    def recv(self, timeout: float = 5.0) -> Optional[dict]: raise NotImplementedError
    def close(self) -> None: pass


class LocalTransport(BaseTransport):
    def __init__(self):
        self._out: queue.Queue = queue.Queue()
        self._in:  queue.Queue = queue.Queue()

    def send(self, client_id: str, message: dict) -> bool:
        try:
            self._out.put_nowait(message); return True
        except Exception as exc:
            log(action=f"transport.send.error:{exc}", category="CODE", risk="HIGH", result="ERROR")
            return False

    def recv(self, timeout: float = 5.0) -> Optional[dict]:
        try: return self._in.get(timeout=timeout)
        except Exception: return None

    def inject_client_message(self, message: dict) -> None:
        self._in.put_nowait(message)

    def get_sent_message(self, timeout: float = 5.0) -> Optional[dict]:
        try: return self._out.get(timeout=timeout)
        except Exception: return None

    def close(self) -> None: pass


class ClientRecord:
    def __init__(self, client_id: str, transport: BaseTransport):
        self.client_id = client_id; self.transport = transport
        self.registered = time.time(); self.last_seen = time.time()
        self.active_task: Optional[str] = None

    def touch(self): self.last_seen = time.time()
    def is_alive(self) -> bool: return (time.time() - self.last_seen) < HEARTBEAT_TTL


class TaskRecord:
    def __init__(self, project_id: str, client_id: str, task: TaskMessage):
        self.project_id = project_id; self.client_id = client_id; self.task = task
        self.state = TaskState.QUEUED; self.created_at = time.time()
        self.updated_at = time.time(); self.result: Optional[ResultMessage] = None
        self.error: Optional[str] = None

    def transition(self, new_state: TaskState) -> None:
        old = self.state; self.state = new_state; self.updated_at = time.time()
        log(action=f"bridge.task:{self.project_id} {old}->{new_state}",
            category="CODE", risk="LOW", result="OK")

    def to_dict(self) -> dict:
        return {"project_id": self.project_id, "client_id": self.client_id,
                "state": self.state.value, "created_at": self.created_at,
                "updated_at": self.updated_at, "task": self.task.to_dict(),
                "result": self.result.to_dict() if self.result else None,
                "error": self.error}

    @classmethod
    def from_dict(cls, d: dict) -> "TaskRecord":
        task = TaskMessage.from_dict(d["task"])
        rec = cls(project_id=d["project_id"], client_id=d["client_id"], task=task)
        rec.state = TaskState(d.get("state", TaskState.QUEUED.value))
        rec.created_at = d.get("created_at", time.time())
        rec.updated_at = d.get("updated_at", time.time())
        rec.error = d.get("error")
        result_d = d.get("result")
        if result_d:
            try: rec.result = ResultMessage.from_dict(result_d)
            except Exception: rec.result = None
        return rec


class ClientBridge:
    def __init__(self, transport=None, state_dir=None):
        self._transport = transport or LocalTransport()
        self._state_dir = Path(state_dir or BRIDGE_STATE_DIR)
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._clients: Dict[str, ClientRecord] = {}
        self._tasks:   Dict[str, TaskRecord]   = {}
        self._result_cbs: Dict[str, Callable]  = {}
        self._load_state()
        log(action="bridge.init", category="CODE", risk="LOW", result="OK")

    def register_client(self, client_id: str, transport=None) -> bool:
        with self._lock:
            if len(self._clients) >= MAX_CLIENTS: return False
            if client_id in self._clients:
                self._clients[client_id].touch(); return True
            self._clients[client_id] = ClientRecord(client_id, transport or self._transport)
            log(action=f"bridge.register:{client_id}", category="CODE", risk="LOW", result="OK")
            return True

    def unregister_client(self, client_id: str) -> bool:
        with self._lock:
            if client_id not in self._clients: return False
            del self._clients[client_id]
            log(action=f"bridge.unregister:{client_id}", category="CODE", risk="LOW", result="OK")
            return True

    def list_clients(self) -> list:
        with self._lock: return list(self._clients.keys())

    def submit_task(self, task: TaskMessage, client_id=None) -> bool:
        if not isinstance(task, TaskMessage): raise ProtocolError("task TaskMessage olmali")
        with self._lock:
            pid = task.project_id
            if pid in self._tasks:
                ex = self._tasks[pid]
                if ex.state not in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
                    raise ProtocolError(f"Gorev zaten aktif: {pid}")
            if len(self._tasks) >= MAX_TASKS: raise ProtocolError("Max gorev sayisi")
            cid = client_id or (list(self._clients.keys())[0] if self._clients else "__local__")
            rec = TaskRecord(project_id=pid, client_id=cid, task=task)
            self._tasks[pid] = rec; rec.transition(TaskState.RUNNING); self._persist_task(rec)
        ok = self._transport.send(cid, task.to_dict())
        with self._lock:
            if ok: self._tasks[pid].transition(TaskState.WAITING_RESULT)
            else:
                self._tasks[pid].transition(TaskState.FAILED)
                self._tasks[pid].error = "TRANSPORT_SEND_FAILED"
            self._persist_task(self._tasks[pid])
        return ok

    def receive_result(self, timeout: float = 30.0):
        raw = self._transport.recv(timeout=timeout)
        if raw is None: return None
        try: msg = parse_message(raw)
        except ProtocolError as exc:
            log(action=f"bridge.recv.error:{exc}", category="CODE", risk="HIGH", result="ERROR")
            return None
        if isinstance(msg, ResultMessage):
            with self._lock:
                pid = msg.project_id
                if pid in self._tasks:
                    rec = self._tasks[pid]; rec.result = msg
                    st = TaskState.COMPLETED if msg.status == "success" else TaskState.FAILED
                    rec.transition(st); self._persist_task(rec)
                cb = self._result_cbs.get(pid)
            if cb:
                try: cb(msg)
                except Exception as exc:
                    log(action=f"bridge.cb.error:{exc}", category="CODE", risk="HIGH", result="ERROR")
            return msg
        if isinstance(msg, HeartbeatMessage):
            with self._lock:
                if msg.client_id in self._clients: self._clients[msg.client_id].touch()
        if isinstance(msg, CancelMessage): self._handle_cancel(msg)
        return None

    def send_instruction(self, project_id: str, instruction: str, iteration: int) -> bool:
        with self._lock:
            if project_id not in self._tasks: return False
            rec = self._tasks[project_id]
        task = TaskMessage.create(project_id=project_id, iteration=iteration,
                                  instruction=instruction, workspace=rec.task.workspace,
                                  requirements=rec.task.requirements)
        ok = self._transport.send(rec.client_id, task.to_dict())
        if ok:
            with self._lock:
                if project_id in self._tasks:
                    self._tasks[project_id].transition(TaskState.WAITING_RESULT)
                    self._persist_task(self._tasks[project_id])
        return ok

    def cancel_task(self, project_id: str, reason: str = "") -> bool:
        with self._lock:
            if project_id not in self._tasks: return False
            rec = self._tasks[project_id]
            if rec.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
                return False
            cid = rec.client_id; rec.transition(TaskState.CANCELLED); self._persist_task(rec)
        self._transport.send(cid, CancelMessage(type=MsgType.CANCEL.value,
                             project_id=project_id, reason=reason).to_dict())
        return True

    def get_status(self, project_id: str):
        with self._lock:
            if project_id not in self._tasks: return None
            return self._tasks[project_id].state.value

    def get_task(self, project_id: str):
        with self._lock: return self._tasks.get(project_id)

    def on_result(self, project_id: str, cb) -> None:
        with self._lock: self._result_cbs[project_id] = cb

    def _handle_cancel(self, msg) -> None:
        with self._lock:
            if msg.project_id in self._tasks:
                self._tasks[msg.project_id].transition(TaskState.CANCELLED)
                self._persist_task(self._tasks[msg.project_id])

    def _state_file(self, project_id: str) -> Path:
        safe = project_id.replace("/", "_").replace("\\", "_")
        return self._state_dir / f"task_{safe}.json"

    def _persist_task(self, rec: TaskRecord) -> None:
        path = self._state_file(rec.project_id); tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(rec.to_dict(), ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except Exception as exc:
            log(action=f"bridge.persist.error:{exc}", category="CODE", risk="HIGH", result="ERROR")

    def _load_state(self) -> None:
        loaded = 0
        for f in self._state_dir.glob("task_*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                rec = TaskRecord.from_dict(d)
                if rec.state in (TaskState.RUNNING, TaskState.WAITING_RESULT):
                    rec.state = TaskState.FAILED; rec.error = "CRASH_RECOVERY"
                self._tasks[rec.project_id] = rec; loaded += 1
            except Exception as exc:
                log(action=f"bridge.load.error:{f.name}:{exc}",
                    category="CODE", risk="HIGH", result="ERROR")
        if loaded:
            log(action=f"bridge.load:{loaded} tasks recovered",
                category="CODE", risk="LOW", result="OK")


# ── BACKWARD COMPAT SHIM (Phase 4A legacy API) ─────────────────────────────
import os as _os, shutil as _shutil
from core.jarvis_paths import JARVIS_ROOT as _JR

class ClientStatus:
    AVAILABLE     = "AVAILABLE"
    PARTIAL       = "PARTIAL"
    NOT_AVAILABLE = "NOT_AVAILABLE"

_code_path = _shutil.which("code")
VSCODE_CLI    = Path(_code_path) if _code_path else Path("code")
CLINE_TASKS_DIR = _JR / "cline_tasks"


def check_status() -> dict:
    tasks_dir = CLINE_TASKS_DIR
    task_storage = tasks_dir.exists()
    if not task_storage:
        try: tasks_dir.mkdir(parents=True, exist_ok=True); task_storage = True
        except Exception: pass
    vscode_cli = _shutil.which("code") is not None
    status = ClientStatus.PARTIAL if task_storage else ClientStatus.NOT_AVAILABLE
    return {"status": status, "reachable": task_storage, "vscode_cli": vscode_cli,
            "task_storage": task_storage, "programmatic_inject": False, "models": []}


def is_available() -> bool:
    st = check_status()
    return st["status"] in (ClientStatus.AVAILABLE, ClientStatus.PARTIAL)


def write_prompt_file(prompt: str, task_id: str = "") -> dict:
    from core.security_patterns import check_input_length
    if not prompt: return {"success": False, "error": "empty prompt"}
    too_long, msg = check_input_length(prompt)
    if too_long: return {"success": False, "error": msg}
    tasks_dir = CLINE_TASKS_DIR
    try:
        tasks_dir.mkdir(parents=True, exist_ok=True)
        import time as _t
        tid = task_id or str(int(_t.time()))
        fpath = tasks_dir / f"task_{tid}.txt"
        fpath.write_text(prompt, encoding="utf-8")
        return {"success": True, "file": str(fpath), "task_id": tid}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def read_latest_task() -> dict:
    tasks_dir = CLINE_TASKS_DIR
    if not tasks_dir.exists(): return {"success": False, "error": "tasks_dir missing"}
    files = sorted(tasks_dir.glob("task_*.txt"),
                   key=lambda f: f.stat().st_mtime, reverse=True)
    if not files: return {"success": False, "error": "no task files"}
    try:
        content = files[0].read_text(encoding="utf-8")
        return {"success": True, "task": {"task_id": files[0].stem,
                                           "content": content, "model_usage": {}}}
    except Exception as exc:
        return {"success": False, "error": str(exc)}
