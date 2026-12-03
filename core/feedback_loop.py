from __future__ import annotations
import json, time, threading, uuid, re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional, List, Dict

from core.client_protocol import (
    TaskMessage, ResultMessage, ProtocolError,
    TaskState, MsgType, MAX_INSTRUCTION_LEN,
)
from core.client_bridge import ClientBridge, LocalTransport
from core.ai_bridge import generate_code as ai_generate
from core.logger import log
from core.jarvis_paths import JARVIS_ROOT
from core.security_patterns import check_input_length

LOOP_STATE_DIR   = JARVIS_ROOT / "loop_state"
MAX_ITER_DEFAULT = 10
MAX_REVIEW_LEN   = 4000
VALID_DECISIONS  = frozenset({"COMPLETE", "FIX", "CANCEL"})


class LoopStatus(str, Enum):
    IDLE      = "IDLE"
    RUNNING   = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED    = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass
class ReviewResult:
    decision:         str
    summary:          str
    next_instruction: str = ""
    issues:           List[str] = field(default_factory=list)

    def to_dict(self):
        return {"decision": self.decision, "summary": self.summary,
                "next_instruction": self.next_instruction, "issues": self.issues}

    @classmethod
    def from_dict(cls, d) -> "ReviewResult":
        if not isinstance(d, dict): raise ProtocolError("review dict olmali")
        dec = d.get("decision", "")
        if dec not in VALID_DECISIONS:
            raise ProtocolError(f"Gecersiz decision: {dec!r}")
        summ = str(d.get("summary", ""))[:MAX_REVIEW_LEN]
        ni   = str(d.get("next_instruction", ""))[:MAX_INSTRUCTION_LEN]
        issues = [str(i)[:512] for i in d.get("issues", []) if isinstance(i, str)][:20]
        return cls(decision=dec, summary=summ, next_instruction=ni, issues=issues)


@dataclass
class IterationRecord:
    iteration:     int
    instruction:   str
    client_result: Optional[dict]
    review:        Optional[dict]
    timestamp:     float = field(default_factory=time.time)

    def to_dict(self):
        return {"iteration": self.iteration, "instruction": self.instruction,
                "client_result": self.client_result, "review": self.review,
                "timestamp": self.timestamp}

    @classmethod
    def from_dict(cls, d):
        return cls(iteration=d["iteration"], instruction=d["instruction"],
                   client_result=d.get("client_result"),
                   review=d.get("review"), timestamp=d.get("timestamp", time.time()))


class FeedbackLoopError(RuntimeError): pass


class FeedbackLoop:
    def __init__(self, bridge=None, client_id="__local__",
                 state_dir=None, max_iterations=MAX_ITER_DEFAULT, result_timeout=60.0,
                 ai_enabled=True):
        self._bridge   = bridge or ClientBridge()
        self._client_id = client_id
        self._state_dir = Path(state_dir or LOOP_STATE_DIR)
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._max_iter = max_iterations
        self._result_timeout = result_timeout
        self._ai_enabled = ai_enabled
        self._lock = threading.RLock()
        self._active: Dict[str, dict] = {}
        self._load_all_states()

    def start(self, request, workspace="workspace", project_id=None, requirements=None):
        too_long, msg = check_input_length(request)
        if too_long: return {"success": False, "error": msg, "project_id": None}
        if not request.strip(): return {"success": False, "error": "Bos istek", "project_id": None}
        pid = project_id or f"fl_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        with self._lock:
            if pid in self._active and self._active[pid].get("status") == LoopStatus.RUNNING.value:
                return {"success": False, "error": "Zaten aktif", "project_id": pid}
        state = self._init_state(pid, request, workspace, requirements or [])
        self._persist(state)
        try:
            return self._run_loop(state)
        except Exception as exc:
            state["status"] = LoopStatus.FAILED.value
            state["error"] = str(exc)
            self._persist(state)
            return {"success": False, "error": str(exc), "project_id": pid,
                    "status": LoopStatus.FAILED.value}

    def cancel(self, project_id):
        with self._lock:
            if project_id not in self._active: return False
            state = self._active[project_id]
            if state["status"] != LoopStatus.RUNNING.value: return False
            state["status"] = LoopStatus.CANCELLED.value
            self._persist(state)
            self._bridge.cancel_task(project_id, "user cancel")
            return True

    def get_state(self, project_id):
        with self._lock: return self._active.get(project_id)

    def _run_loop(self, state):
        pid = state["project_id"]
        while True:
            with self._lock:
                if state["status"] == LoopStatus.CANCELLED.value:
                    return self._done(state, False, "CANCELLED")
            if state["iteration"] > self._max_iter:
                state["status"] = LoopStatus.FAILED.value
                self._persist(state)
                return self._done(state, False, "MAX_ITERATIONS")
            iteration = state["iteration"]
            instruction = state["last_instruction"]
            task = TaskMessage.create(project_id=pid, iteration=iteration,
                                      instruction=instruction, workspace=state["workspace"],
                                      requirements=state["requirements"])
            ok = self._bridge.submit_task(task, self._client_id)
            if not ok:
                state["status"] = LoopStatus.FAILED.value
                self._persist(state)
                return self._done(state, False, "TRANSPORT_SEND_FAILED")
            result_msg = self._bridge.receive_result(timeout=self._result_timeout)
            if result_msg is None:
                state["status"] = LoopStatus.FAILED.value
                self._persist(state)
                return self._done(state, False, "RESULT_TIMEOUT")
            rec = IterationRecord(iteration=iteration, instruction=instruction,
                                  client_result=result_msg.to_dict(), review=None)
            if self._passes_gate(result_msg):
                rec.review = ReviewResult("COMPLETE", "Tests passed").to_dict()
                state["history"].append(rec.to_dict())
                state["last_result"] = result_msg.to_dict()
                state["last_review"] = rec.review
                state["status"] = LoopStatus.COMPLETED.value
                self._persist(state)
                return self._done(state, True, "COMPLETED")
            review = self._ai_review(state, result_msg)
            rec.review = review.to_dict()
            state["history"].append(rec.to_dict())
            state["last_result"] = result_msg.to_dict()
            state["last_review"] = review.to_dict()
            if review.decision == "COMPLETE" and self._passes_gate(result_msg):
                state["status"] = LoopStatus.COMPLETED.value
                self._persist(state)
                return self._done(state, True, "COMPLETED")
            if review.decision == "CANCEL":
                state["status"] = LoopStatus.CANCELLED.value
                self._persist(state)
                return self._done(state, False, "CANCELLED_BY_AI")
            state["iteration"] += 1
            ni = review.next_instruction.strip() or instruction
            state["last_instruction"] = ni[:MAX_INSTRUCTION_LEN]
            self._persist(state)

    def _passes_gate(self, r):
        return r.status == "success" and r.tests.failed == 0 and r.error is None

    def _ai_review(self, state, result):
        # ai_enabled=False: skip real AI call, use gate-based decision (fast for tests)
        if not self._ai_enabled:
            if self._passes_gate(result):
                return ReviewResult("COMPLETE", "AI disabled - gate passed")
            return ReviewResult("FIX", "AI disabled - tests failed",
                                next_instruction=state["last_instruction"])
        test_out = (result.tests.output or "")[-1500:]
        prompt = (
            f"Review coding task result.\n"
            f"Request: {state['request'][:400]}\n"
            f"Iteration: {state['iteration']}\n"
            f"Status: {result.status}\n"
            f"Tests: passed={result.tests.passed} failed={result.tests.failed}\n"
            f"Error: {result.error or ''}\n"
            f"Output:\n{test_out}\n\n"
            f'Respond ONLY with JSON: {{"decision":"COMPLETE|FIX|CANCEL",'
            f'"summary":"...","next_instruction":"...","issues":[]}}\n'
            f"COMPLETE if tests pass, FIX if tests fail, CANCEL if unfixable."
        )
        ai_resp = ai_generate(prompt)
        if not ai_resp.get("success"):
            if self._passes_gate(result):
                return ReviewResult("COMPLETE", "AI unavailable - gate passed")
            return ReviewResult("FIX", "AI unavailable",
                                next_instruction=state["last_instruction"])
        return self._parse_review(ai_resp.get("response", ""), state, result)

    def _parse_review(self, raw, state, result):
        raw = raw.strip()
        m = re.search(r"```(?:json)?\s*({.*?})\s*```", raw, re.DOTALL)
        if not m: m = re.search(r"({[^{}]*})", raw, re.DOTALL)
        if m:
            try: return ReviewResult.from_dict(json.loads(m.group(1)))
            except Exception: pass
        if self._passes_gate(result):
            return ReviewResult("COMPLETE", "Parse fallback - gate passed")
        return ReviewResult("FIX", "Parse failed",
                            next_instruction=state["last_instruction"])

    def _init_state(self, pid, request, workspace, requirements):
        state = {"project_id": pid, "request": request, "workspace": workspace,
                 "requirements": requirements, "iteration": 1,
                 "max_iterations": self._max_iter, "status": LoopStatus.RUNNING.value,
                 "last_instruction": request, "last_result": None,
                 "last_review": None, "history": [], "error": None,
                 "created_at": time.time()}
        with self._lock: self._active[pid] = state
        return state

    def _done(self, state, success, reason):
        return {"success": success, "project_id": state["project_id"],
                "status": state["status"], "iterations": state["iteration"],
                "reason": reason, "history": state["history"],
                "last_review": state.get("last_review")}

    def _state_file(self, pid):
        safe = re.sub(r"[^a-zA-Z0-9_\-]", "_", pid)
        return self._state_dir / f"loop_{safe}.json"

    def _persist(self, state):
        path = self._state_file(state["project_id"])
        tmp  = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(state, ensure_ascii=False, default=str),
                           encoding="utf-8")
            tmp.replace(path)
        except Exception as exc:
            log(action=f"loop.persist.error:{exc}",
                category="CODE", risk="HIGH", result="ERROR")

    def _load_all_states(self):
        for f in self._state_dir.glob("loop_*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                if d.get("status") == LoopStatus.RUNNING.value:
                    d["status"] = LoopStatus.FAILED.value
                    d["error"]  = "CRASH_RECOVERY"
                    tmp = f.with_suffix(".tmp")
                    tmp.write_text(json.dumps(d, ensure_ascii=False, default=str),
                                   encoding="utf-8")
                    tmp.replace(f)
                self._active[d["project_id"]] = d
            except Exception as exc:
                log(action=f"loop.load.error:{f.name}:{exc}",
                    category="CODE", risk="HIGH", result="ERROR")


class ClineFeedbackLoop:
    """Cline CLI real coding worker feedback loop."""

    def __init__(self, cline_client=None, state_dir=None,
                 max_iterations=MAX_ITER_DEFAULT, ai_enabled=True):
        from core.cline_cli_client import ClineCLIClient
        self._cline     = cline_client or ClineCLIClient()
        self._state_dir = Path(state_dir or (LOOP_STATE_DIR / "cline"))
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._max_iter  = max_iterations
        self._ai_enabled= ai_enabled
        self._lock      = threading.RLock()
        self._active: Dict[str, dict] = {}
        self._cancelled_pids: set = set()
        self._load_all_states()

    def start(self, request: str, workspace: str, project_id: str = None) -> dict:
        too_long, msg = check_input_length(request)
        if too_long: return {"success": False, "error": msg, "project_id": None}
        if not request.strip(): return {"success": False, "error": "Bos istek", "project_id": None}
        if not self._cline.is_available():
            return {"success": False, "error": "Cline CLI bulunamadi", "project_id": None}
        pid = project_id or f"cfl_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        with self._lock:
            if pid in self._active and self._active[pid].get("status") == LoopStatus.RUNNING.value:
                return {"success": False, "error": "Zaten aktif", "project_id": pid}
            state = self._init_state(pid, request, workspace)
            self._persist(state)
        try:
            return self._run(state)
        except Exception as exc:
            with self._lock:
                state["status"] = LoopStatus.FAILED.value; state["error"] = str(exc)
                self._persist(state)
            return {"success": False, "error": str(exc), "project_id": pid,
                    "status": LoopStatus.FAILED.value}

    def cancel(self, project_id: str) -> bool:
        with self._lock:
            self._cancelled_pids.add(project_id)
            if project_id in self._active:
                self._active[project_id]["status"] = LoopStatus.CANCELLED.value
                self._persist(self._active[project_id])
        self._cline.cancel(); return True

    def get_state(self, project_id: str):
        with self._lock: return self._active.get(project_id)

    def _run(self, state: dict) -> dict:
        pid = state["project_id"]
        while True:
            with self._lock:
                if pid in self._cancelled_pids or state["status"] == LoopStatus.CANCELLED.value:
                    state["status"] = LoopStatus.CANCELLED.value
                    self._persist(state)
                    return self._done(state, False, "CANCELLED")
            itr = state["iteration"]
            if itr > self._max_iter:
                state["status"] = LoopStatus.FAILED.value; self._persist(state)
                return self._done(state, False, "MAX_ITERATIONS")
            instruction = state["last_instruction"]
            log(action=f"cline_loop.iter:{pid}:{itr}", category="CODE", risk="LOW", result="OK")
            cr = self._cline.run_task(instruction, state["workspace"])
            rec = {"iteration": itr, "instruction": instruction,
                   "cline_result": cr.to_dict(), "review": None, "timestamp": time.time()}
            if self._passes_gate(cr):
                rec["review"] = {"decision": "COMPLETE", "summary": "Cline basarili"}
                state["history"].append(rec); state["last_cline_result"] = cr.to_dict()
                state["status"] = LoopStatus.COMPLETED.value; self._persist(state)
                return self._done(state, True, "COMPLETED")
            review = self._ai_review(state, cr) if self._ai_enabled else self._fallback(cr)
            rec["review"] = review.to_dict(); state["history"].append(rec)
            state["last_cline_result"] = cr.to_dict(); state["last_review"] = review.to_dict()
            if review.decision == "COMPLETE" and self._passes_gate(cr):
                state["status"] = LoopStatus.COMPLETED.value; self._persist(state)
                return self._done(state, True, "COMPLETED")
            if review.decision == "CANCEL":
                state["status"] = LoopStatus.CANCELLED.value; self._persist(state)
                return self._done(state, False, "CANCELLED_BY_AI")
            ni = review.next_instruction.strip() or instruction
            state["last_instruction"] = ni[:MAX_INSTRUCTION_LEN]
            state["iteration"] += 1; self._persist(state)

    def _passes_gate(self, cr) -> bool:
        return cr.success and cr.exit_code == 0

    def _ai_review(self, state: dict, cr) -> ReviewResult:
        out = (cr.stdout or "")[-1500:]
        err = (cr.stderr or "")[-500:]
        files_str = str(cr.files_changed[:10])
        prompt = (
            f"Review Cline CLI coding task result.\n"
            f"Request: {state['request'][:400]}\n"
            f"Iteration: {state['iteration']}\n"
            f"Exit code: {cr.exit_code}\n"
            f"Files created: {files_str}\n"
            f"Error type: {cr.error_type}\n"
            f"Stderr: {err}\n"
            f"Output tail:\n{out}\n\n"
            f"Respond ONLY with JSON: "
            + '{"decision":"COMPLETE|FIX|CANCEL","summary":"...","next_instruction":"...","issues":[]}'
            + "\nCOMPLETE=exit 0 and task done, FIX=failed, CANCEL=unfixable."
        )
        ai_resp = ai_generate(prompt)
        if not ai_resp.get("success"):
            return self._fallback(cr)
        return self._parse_review(ai_resp.get("response", ""), state, cr)

    def _fallback(self, cr) -> ReviewResult:
        if self._passes_gate(cr): return ReviewResult("COMPLETE", "Gate passed")
        return ReviewResult("FIX", f"exit={cr.exit_code} err={cr.error_type}")

    def _parse_review(self, raw: str, state: dict, cr) -> ReviewResult:
        raw = raw.strip()
        m = re.search(r"```(?:json)?\s*({.*?})\s*```", raw, re.DOTALL)
        if not m: m = re.search(r"({[^{}]*})", raw, re.DOTALL)
        if m:
            try: return ReviewResult.from_dict(json.loads(m.group(1)))
            except Exception: pass
        return self._fallback(cr)

    def _init_state(self, pid, request, workspace):
        state = {"project_id": pid, "request": request, "workspace": workspace,
                 "iteration": 1, "max_iterations": self._max_iter,
                 "status": LoopStatus.RUNNING.value,
                 "last_instruction": request, "last_cline_result": None,
                 "last_review": None, "history": [], "error": None,
                 "created_at": time.time()}
        with self._lock: self._active[pid] = state
        return state

    def _done(self, state, success, reason):
        return {"success": success, "project_id": state["project_id"],
                "status": state["status"], "iterations": state["iteration"],
                "reason": reason, "history": state["history"],
                "last_review": state.get("last_review"),
                "last_cline_result": state.get("last_cline_result")}

    def _state_file(self, pid):
        safe = re.sub(r"[^a-zA-Z0-9_\-]", "_", pid)
        return self._state_dir / f"cfl_{safe}.json"

    def _persist(self, state):
        path = self._state_file(state["project_id"]); tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(state, ensure_ascii=False, default=str), encoding="utf-8")
            tmp.replace(path)
        except Exception as exc:
            log(action=f"cline_loop.persist.error:{exc}", category="CODE",
                risk="HIGH", result="ERROR")

    def _load_all_states(self):
        for f in self._state_dir.glob("cfl_*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                if d.get("status") == LoopStatus.RUNNING.value:
                    d["status"] = LoopStatus.FAILED.value; d["error"] = "CRASH_RECOVERY"
                    tmp = f.with_suffix(".tmp")
                    tmp.write_text(json.dumps(d, ensure_ascii=False, default=str), encoding="utf-8")
                    tmp.replace(f)
                self._active[d["project_id"]] = d
            except Exception as exc:
                log(action=f"cline_loop.load.error:{f.name}:{exc}",
                    category="CODE", risk="HIGH", result="ERROR")
