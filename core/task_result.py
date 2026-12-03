"""
JARVIS CORE v2.3 - TaskResult
Her task adımının sonucunu ve genel task durumunu tutar.
"""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class StepResult:
    """Tek bir task adımının sonucu."""
    step_index: int
    action: str
    agent: str
    success: bool
    output: dict = field(default_factory=dict)
    error: str = ""
    duration_ms: float = 0.0
    blocked: bool = False
    block_reason: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def to_dict(self) -> dict:
        return {
            "step": self.step_index,
            "action": self.action,
            "agent": self.agent,
            "success": self.success,
            "blocked": self.blocked,
            "block_reason": self.block_reason,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 2),
            "timestamp": self.timestamp,
            # output anahtarlarını güvenli şekilde özetle — secret maskeleme
            "output_keys": list(self.output.keys()) if self.output else [],
        }


@dataclass
class TaskResult:
    """Tüm task zincirinin sonucu."""
    task_id: str
    original_request: str
    success: bool
    steps: list = field(default_factory=list)          # list[StepResult]
    final_output: dict = field(default_factory=dict)
    error: str = ""
    blocked: bool = False
    block_reason: str = ""
    total_steps: int = 0
    completed_steps: int = 0
    start_time: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    end_time: str = ""

    def add_step(self, step: StepResult) -> None:
        self.steps.append(step)
        self.total_steps = len(self.steps)
        if step.success:
            self.completed_steps += 1

    def finish(self, success: bool, final_output: dict = None,
               error: str = "", blocked: bool = False, block_reason: str = "") -> None:
        self.success = success
        self.final_output = final_output or {}
        self.error = error
        self.blocked = blocked
        self.block_reason = block_reason
        self.end_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "request": self.original_request[:80],
            "success": self.success,
            "blocked": self.blocked,
            "block_reason": self.block_reason,
            "error": self.error,
            "total_steps": self.total_steps,
            "completed_steps": self.completed_steps,
            "steps": [s.to_dict() for s in self.steps],
            "start_time": self.start_time,
            "end_time": self.end_time,
        }

    def summary(self) -> str:
        """Kısa özet string."""
        status = "OK" if self.success else ("BLOCKED" if self.blocked else "FAIL")
        return (f"Task[{self.task_id}] {status} | "
                f"{self.completed_steps}/{self.total_steps} adım | "
                f"{self.original_request[:40]}")