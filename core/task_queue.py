"""
JARVIS — TaskQueue
==================
Kalıcı, tek-worker görev kuyruğu.

Özellikler:
- Görev durumu: QUEUED -> RUNNING -> COMPLETED | FAILED | TIMED_OUT | CANCELLED
- Her görev benzersiz task_id (req_hash + uuid[:8])
- Atomik JSON yazimi (.tmp -> .replace)
- Crash sonrasi kurtarma: RUNNING gorevi INTERRUPTED olarak isaretle
- Eszamanli erisim icin threading.Lock
- Gizli bilgi logu yok
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from core.jarvis_paths import JARVIS_ROOT

# ── Sabitler ─────────────────────────────────────────────────────────────────
_QUEUE_DIR   = JARVIS_ROOT / "workspace" / "task_queue"
_QUEUE_FILE  = _QUEUE_DIR / "queue.json"
_ACTIVE_FILE = JARVIS_ROOT / "workspace" / "active_task.json"

_STALE_RUNNING_S = 7200   # 2 saat — stale RUNNING gorevi INTERRUPTED say
_MAX_QUEUE_SIZE  = 20


class TaskStatus:
    QUEUED      = "QUEUED"
    RUNNING     = "RUNNING"
    COMPLETED   = "COMPLETED"
    FAILED      = "FAILED"
    TIMED_OUT   = "TIMED_OUT"
    CANCELLED   = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"


TERMINAL_STATUSES = {
    TaskStatus.COMPLETED, TaskStatus.FAILED,
    TaskStatus.TIMED_OUT, TaskStatus.CANCELLED,
    TaskStatus.INTERRUPTED,
}


def _now_iso() -> str:
    return datetime.now().isoformat()


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _safe_read(path: Path) -> Optional[dict]:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None
class TaskRecord:
    """Tek bir gorevin tum metadata'si."""

    def __init__(
        self, task_id: str, req_hash: str, prompt: str, target_dir: str,
        chat_id: str = "", created_at: str = "",
        status: str = TaskStatus.QUEUED,
        started_at: str = "", ended_at: str = "",
        error: str = "", outcome: str = "",
        exit_code: int = -1, pytest_rc: int = -1,
        passed_n: int = 0, failed_n: int = 0,
        duration_s: float = 0.0, iterations: int = 0,
        cline_session_id: str = "", say_summary_len: int = 0,
        report_pages: int = 0, checkpoint: dict = None,
    ):
        self.task_id    = task_id
        self.req_hash   = req_hash
        self.prompt     = prompt[:500]
        self.target_dir = target_dir
        self.chat_id    = chat_id
        self.created_at = created_at or _now_iso()
        self.status     = status
        self.started_at = started_at
        self.ended_at   = ended_at
        self.error      = error[:500] if error else ""
        self.outcome    = outcome
        self.exit_code  = exit_code
        self.pytest_rc  = pytest_rc
        self.passed_n   = passed_n
        self.failed_n   = failed_n
        self.duration_s = duration_s
        self.iterations = iterations
        self.cline_session_id = cline_session_id
        self.say_summary_len  = say_summary_len
        self.report_pages     = report_pages
        self.checkpoint       = checkpoint or {}

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id, "req_hash": self.req_hash,
            "prompt": self.prompt, "target_dir": self.target_dir,
            "chat_id": self.chat_id, "created_at": self.created_at,
            "status": self.status, "started_at": self.started_at,
            "ended_at": self.ended_at, "error": self.error,
            "outcome": self.outcome, "exit_code": self.exit_code,
            "pytest_rc": self.pytest_rc, "passed_n": self.passed_n,
            "failed_n": self.failed_n, "duration_s": self.duration_s,
            "iterations": self.iterations,
            "cline_session_id": self.cline_session_id,
            "say_summary_len": self.say_summary_len,
            "report_pages": self.report_pages,
            "checkpoint": self.checkpoint,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TaskRecord":
        return cls(
            task_id    = d.get("task_id", ""),
            req_hash   = d.get("req_hash", ""),
            prompt     = d.get("prompt", ""),
            target_dir = d.get("target_dir", ""),
            chat_id    = d.get("chat_id", ""),
            created_at = d.get("created_at", ""),
            status     = d.get("status", TaskStatus.QUEUED),
            started_at = d.get("started_at", ""),
            ended_at   = d.get("ended_at", ""),
            error      = d.get("error", ""),
            outcome    = d.get("outcome", ""),
            exit_code  = d.get("exit_code", -1),
            pytest_rc  = d.get("pytest_rc", -1),
            passed_n   = d.get("passed_n", 0),
            failed_n   = d.get("failed_n", 0),
            duration_s = d.get("duration_s", 0.0),
            iterations = d.get("iterations", 0),
            cline_session_id = d.get("cline_session_id", ""),
            say_summary_len  = d.get("say_summary_len", 0),
            report_pages     = d.get("report_pages", 0),
            checkpoint       = d.get("checkpoint", {}),
        )

    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    def elapsed_s(self) -> float:
        if not self.started_at:
            return 0.0
        try:
            t0 = datetime.fromisoformat(self.started_at)
            t1 = datetime.fromisoformat(self.ended_at) if self.ended_at else datetime.now()
            return (t1 - t0).total_seconds()
        except Exception:
            return 0.0



class PersistentTaskQueue:
    """Kalici gorev kuyrugu — tek worker, atomik yazim, crash kurtarma."""

    def __init__(self):
        self._lock = threading.Lock()
        _QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        self._recover_stale()

    def _load(self) -> dict:
        d = _safe_read(_QUEUE_FILE)
        if d and isinstance(d.get("tasks"), list):
            return d
        return {"tasks": [], "history": []}

    def _save(self, data: dict) -> None:
        _atomic_write(_QUEUE_FILE, data)

    def _recover_stale(self) -> None:
        with self._lock:
            data    = self._load()
            changed = False
            now     = time.time()
            keep    = []
            hist    = data.get("history", [])
            for t in data["tasks"]:
                if t.get("status") == TaskStatus.RUNNING:
                    started = t.get("started_at", "")
                    try:
                        age = now - datetime.fromisoformat(started).timestamp()
                    except Exception:
                        age = _STALE_RUNNING_S + 1
                    if age > _STALE_RUNNING_S:
                        t["status"]   = TaskStatus.INTERRUPTED
                        t["ended_at"] = _now_iso()
                        t["error"]    = f"Stale RUNNING: {age:.0f}s"
                        hist.append(dict(t))
                        changed = True
                        continue  # tasks listesinden cikar
                keep.append(t)
            if changed:
                data["tasks"]   = keep
                data["history"] = hist[-50:]
                self._save(data)
                try:
                    _ACTIVE_FILE.unlink(missing_ok=True)
                except Exception:
                    pass

    def enqueue(self, req_hash: str, prompt: str,
                target_dir: str, chat_id: str = "") -> Optional[TaskRecord]:
        # Bos target_dir kuyruga alinamaz
        if not target_dir or not target_dir.strip():
            raise ValueError(
                "Hedef dizin belirtilmedi; gorev kuyruga alinamaz. "
                "--dir C:\\proje\\yolu ile hedef belirtin."
            )
        with self._lock:
            data  = self._load()
            tasks = data["tasks"]
            # Duplikasyon kontrolu: req_hash + target_dir cifti eslesiyorsa reddet
            # Farkli target_dir ile ayni prompt -> yeni gorev sayilir
            for t in tasks:
                if (t.get("req_hash") == req_hash and
                        t.get("target_dir", "") == target_dir and
                        t.get("status") not in TERMINAL_STATUSES):
                    return None
            if len(tasks) >= _MAX_QUEUE_SIZE:
                raise RuntimeError(f"Kuyruk dolu: {_MAX_QUEUE_SIZE}")
            task_id = req_hash + "_" + uuid.uuid4().hex[:8]
            rec     = TaskRecord(task_id=task_id, req_hash=req_hash,
                                 prompt=prompt, target_dir=target_dir,
                                 chat_id=chat_id, status=TaskStatus.QUEUED)
            tasks.append(rec.to_dict())
            self._save(data)
            return rec

    def start_next(self) -> Optional[TaskRecord]:
        with self._lock:
            data  = self._load()
            tasks = data["tasks"]
            for t in tasks:
                if t.get("status") == TaskStatus.RUNNING:
                    return None
            for t in tasks:
                if t.get("status") == TaskStatus.QUEUED:
                    t["status"]     = TaskStatus.RUNNING
                    t["started_at"] = _now_iso()
                    self._save(data)
                    rec = TaskRecord.from_dict(t)
                    self._write_active(rec)
                    return rec
            return None

    def _write_active(self, rec: TaskRecord) -> None:
        try:
            _atomic_write(_ACTIVE_FILE, {
                "task_id":    rec.task_id,
                "req_hash":   rec.req_hash,
                "request":    rec.prompt[:200],
                "target_dir": rec.target_dir,
                "started_at": rec.started_at or _now_iso(),
                "status":     TaskStatus.RUNNING,
            })
        except Exception:
            pass

    def finish(self, task_id: str, status: str, **fields) -> bool:
        if status not in TERMINAL_STATUSES:
            raise ValueError(f"Terminal olmayan durum: {status}")
        with self._lock:
            data  = self._load()
            tasks = data["tasks"]
            hist  = data.get("history", [])
            found = False
            for t in tasks:
                if t.get("task_id") == task_id:
                    t["status"]   = status
                    t["ended_at"] = _now_iso()
                    for k, v in fields.items():
                        t[k] = v
                    hist.append(dict(t))
                    data["history"] = hist[-50:]
                    found = True
                    break
            if found:
                data["tasks"] = [t for t in tasks
                                  if t.get("task_id") != task_id]
                self._save(data)
                try:
                    _ACTIVE_FILE.unlink(missing_ok=True)
                except Exception:
                    pass
            return found

    def cancel(self, task_id: str) -> bool:
        return self.finish(task_id, TaskStatus.CANCELLED,
                           error="Kullanici tarafindan iptal edildi")

    def save_checkpoint(self, task_id: str, checkpoint: dict) -> bool:
        with self._lock:
            data = self._load()
            for t in data["tasks"]:
                if t.get("task_id") == task_id:
                    t["checkpoint"] = checkpoint
                    self._save(data)
                    return True
            return False

    def get_active(self) -> Optional[TaskRecord]:
        with self._lock:
            for t in self._load()["tasks"]:
                if t.get("status") == TaskStatus.RUNNING:
                    return TaskRecord.from_dict(t)
            return None

    def get_queued(self) -> list:
        with self._lock:
            return [TaskRecord.from_dict(t)
                    for t in self._load()["tasks"]
                    if t.get("status") == TaskStatus.QUEUED]

    def get_last_completed(self) -> Optional[TaskRecord]:
        with self._lock:
            for t in reversed(self._load().get("history", [])):
                if t.get("status") == TaskStatus.COMPLETED:
                    return TaskRecord.from_dict(t)
            return None

    def get_last_failed(self) -> Optional[TaskRecord]:
        with self._lock:
            for t in reversed(self._load().get("history", [])):
                if t.get("status") in {
                    TaskStatus.FAILED, TaskStatus.TIMED_OUT,
                    TaskStatus.INTERRUPTED,
                }:
                    return TaskRecord.from_dict(t)
            return None

    def queue_length(self) -> int:
        with self._lock:
            return sum(1 for t in self._load()["tasks"]
                       if t.get("status") == TaskStatus.QUEUED)

    def get_by_id(self, task_id: str) -> Optional[TaskRecord]:
        with self._lock:
            data = self._load()
            for t in data["tasks"] + data.get("history", []):
                if t.get("task_id") == task_id:
                    return TaskRecord.from_dict(t)
            return None


# ── Singleton ─────────────────────────────────────────────────────────────────
_queue_instance: Optional[PersistentTaskQueue] = None
_queue_init_lock = threading.Lock()


def get_task_queue() -> PersistentTaskQueue:
    """Surec genelinde tek PersistentTaskQueue ornegi dondur."""
    global _queue_instance
    if _queue_instance is None:
        with _queue_init_lock:
            if _queue_instance is None:
                _queue_instance = PersistentTaskQueue()
    return _queue_instance

