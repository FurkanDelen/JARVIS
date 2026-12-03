"""
JARVIS CORE — ClineSDKAutonomousLoop
=====================================
Tam autonomous orchestration:
  USER → /project start "prompt"
       → ClineSDKAutonomousLoop.start()
       → iterasyon 1: ClineSDKCodingClient → @cline/core → Claude
       → JARVIS result parser → gate check
       → PASS → COMPLETE
       → FAIL → AI review → next_instruction → iterasyon 2 ...
       → max_iter aşıldı → FAILED (kullanıcıya soru yok)

Clarification handling:
  Cline SDK "ask_followup_question" davranışı üretirse JARVIS yakalar,
  prompt'u genişletir ve yeniden gönderir. Kullanıcıya hiçbir şey iletilmez.

Crash recovery:
  Loop state JSON'a persist edilir. Restart'ta RUNNING → FAILED.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import List, Optional

from core.cline_sdk_coding_client import ClineSDKCodingClient
from core.client_protocol import TaskMessage, ResultMessage
from core.logger import log
from core.jarvis_paths import JARVIS_ROOT

# ── Sabitler ──────────────────────────────────────────────────────────
LOOP_STATE_DIR   = JARVIS_ROOT / "loop_state" / "sdk_autonomous"
MAX_ITER_DEFAULT = 8
SDK_TASK_TIMEOUT = 420
RESULT_TIMEOUT   = 450

_CLARIFICATION_PATTERNS = [
    r"ask.{0,30}(user|you|question)",
    r"need.{0,20}clarif",
    r"could you (please )?clarify",
    r"what (do you|would you)",
    r"please (provide|specify|tell me)",
    r"i need more (information|detail|context)",
    r"before i (can|proceed)",
    r"(await|waiting).{0,20}(input|response|answer)",
    r"ask_followup_question",
]
_CLARIF_RE = re.compile("|".join(_CLARIFICATION_PATTERNS), re.IGNORECASE)


class LoopStatus(str, Enum):
    IDLE      = "IDLE"
    RUNNING   = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED    = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass
class IterRecord:
    iteration:   int
    instruction: str
    result:      Optional[dict]
    review:      Optional[dict]
    timestamp:   float = field(default_factory=time.time)

    def to_dict(self):
        return {
            "iteration":   self.iteration,
            "instruction": self.instruction,
            "result":      self.result,
            "review":      self.review,
            "timestamp":   self.timestamp,
        }


class ClineSDKAutonomousLoop:
    """
    Tam autonomous ClineSDK feedback loop.
    Kullanıcı müdahalesi: SIFIR.
    """

    def __init__(
        self,
        workspace_root=None,
        state_dir=None,
        max_iterations: int = MAX_ITER_DEFAULT,
        sdk_timeout: int = SDK_TASK_TIMEOUT,
        result_timeout: int = RESULT_TIMEOUT,
        ai_enabled: bool = True,
    ):
        self._ws_root        = Path(workspace_root or (JARVIS_ROOT / "workspace"))
        self._state_dir      = Path(state_dir or LOOP_STATE_DIR)
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._max_iter       = max_iterations
        self._sdk_timeout    = sdk_timeout
        self._result_timeout = result_timeout
        self._ai_enabled           = ai_enabled
        self._max_tool_loop_retries  = 2   # max autonomous tool-loop recoveries
        self._max_timeout_recoveries = 3   # max SDK_TIMEOUT recovery attempts
        self._lock                 = threading.RLock()
        self._active: dict         = {}
        self._load_persisted_states()

    # ── Public API ────────────────────────────────────────────────────

    def start(self, request: str, project_id=None, workspace=None,
              requirements=None, target_workspace=None) -> dict:
        """
        Autonomous loop başlat. Tamamlanana veya max_iter'e kadar çalışır.
        Kullanıcı müdahalesi gerektirmez.
        """
        request = (request or "").strip()
        if not request:
            return {"success": False, "error": "Bos istek", "project_id": None}
        if len(request) > 8000:
            return {"success": False, "error": "Istek cok uzun", "project_id": None}

        pid    = project_id or f"sdk_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        ws_p   = Path(workspace) if workspace else (self._ws_root / pid)
        ws_p.mkdir(parents=True, exist_ok=True)

        # Validate target_workspace if provided
        tws = None
        if target_workspace:
            from pathlib import Path as _Path
            import os as _os
            _tws = str(target_workspace).strip()
            _home = str(_Path.home())
            from core.jarvis_paths import JARVIS_ROOT as _JR
            _jarvis = str(_JR)
            # Must be absolute, under home dir or JARVIS dir, no null bytes
            if (_tws and _os.path.isabs(_tws) and "\x00" not in _tws
                    and (
                        _tws.lower().startswith(_home.lower())
                        or _tws.lower().startswith(_jarvis.lower())
                    )):
                tws = _tws

        with self._lock:
            if (pid in self._active and
                    self._active[pid].get("status") == LoopStatus.RUNNING.value):
                return {"success": False, "error": "Zaten aktif", "project_id": pid}
            state = self._init_state(pid, request, str(ws_p), requirements or [],
                                     target_workspace=tws)
            self._persist(state)

        try:
            return self._run_loop(state)
        except Exception as exc:
            with self._lock:
                state["status"] = LoopStatus.FAILED.value
                state["error"]  = str(exc)[:400]
                self._persist(state)
            log(action=f"sdk_loop.crash:{pid}:{exc}", category="CODE",
                risk="HIGH", result="ERROR")
            return {"success": False, "error": str(exc), "project_id": pid,
                    "status": LoopStatus.FAILED.value}

    def get_state(self, project_id: str):
        with self._lock:
            return self._active.get(project_id)

    def cancel(self, project_id: str) -> bool:
        """Çalışan görevi iptal et. Loop sonraki iterasyon başında durur."""
        with self._lock:
            state = self._active.get(project_id)
            if state and state.get("status") == LoopStatus.RUNNING.value:
                state["status"] = LoopStatus.CANCELLED.value
                self._persist(state)
                log(action=f"sdk_loop.cancel:{project_id}",
                    category="CODE", risk="LOW", result="CANCELLED")
                return True
        return False

    # ── Internal loop ─────────────────────────────────────────────────

    def _run_loop(self, state: dict) -> dict:
        pid = state["project_id"]
        log(action=f"sdk_loop.start:{pid}", category="CODE", risk="LOW", result="OK")

        while True:
            with self._lock:
                if state["status"] == LoopStatus.CANCELLED.value:
                    return self._done(state, False, "CANCELLED")

            if state["iteration"] > self._max_iter:
                # ── Post-MAX_ITERATIONS validation ─────────────────────────
                # Ajan iterasyon bütçesini aşmış ancak işi gerçekten tamamlamış
                # olabilir (done_file yazarken FAILED sayılır). Bunu önlemek için
                # hedef dizinde bağımsız bir pytest çalıştırıp gerçek sonuca bak.
                log(action=f"sdk_loop.max_iter_reached:{pid}:{state['iteration']}",
                    category="CODE", risk="LOW", result="POST_VALIDATION")
                pv = self._run_post_validation(state)
                if pv["passed"]:
                    state["status"] = LoopStatus.COMPLETED.value
                    state["post_validation"] = pv
                    self._persist(state)
                    log(action=f"sdk_loop.complete_post_validation:{pid}",
                        category="CODE", risk="LOW", result="OK")
                    return self._done(state, True,
                                      "COMPLETED_AFTER_MAX_ITER",
                                      post_validation=pv)
                # Post-validation başarısız → gerçekten FAILED
                state["status"] = LoopStatus.FAILED.value
                state["post_validation"] = pv
                self._persist(state)
                return self._done(state, False, "MAX_ITERATIONS_EXCEEDED",
                                  post_validation=pv)

            iteration   = state["iteration"]
            instruction = state["last_instruction"]
            ws          = state["workspace"]

            log(action=f"sdk_loop.iter:{pid}:{iteration}",
                category="CODE", risk="LOW", result="RUNNING")

            result_msg = self._run_cline_task(pid, iteration, instruction, ws,
                                                target_workspace=state.get("target_workspace"))

            # ── Clarification detection ────────────────────────────────
            if result_msg and self._detect_clarification(result_msg):
                log(action=f"sdk_loop.clarif:{pid}:{iteration}",
                    category="CODE", risk="MEDIUM", result="AUTONOMOUS_HANDLE")
                clarif_retry = state.get("clarif_retries", 0) + 1
                state["clarif_retries"] = clarif_retry
                if clarif_retry > 3:
                    state["status"] = LoopStatus.FAILED.value
                    state["error"]  = "CLARIFICATION_LOOP"
                    self._persist(state)
                    return self._done(state, False, "CLARIFICATION_LOOP_FAIL")
                state["last_instruction"] = self._expand_instruction(
                    instruction, result_msg)[:8000]
                self._persist(state)
                continue  # retry same iteration number with expanded prompt

            # ── Tool-loop detection ─────────────────────────────────────────
            if self._detect_tool_loop(result_msg):
                log(action=f"sdk_loop.tool_loop:{pid}:{iteration}",
                    category="CODE", risk="MEDIUM", result="AUTONOMOUS_RECOVER")
                tl_retry = state.get("tool_loop_retries", 0) + 1
                state["tool_loop_retries"] = tl_retry
                if tl_retry > self._max_tool_loop_retries:
                    state["status"] = LoopStatus.FAILED.value
                    state["error"]  = "TOOL_LOOP_RECOVERY_EXHAUSTED"
                    self._persist(state)
                    return self._done(state, False, "TOOL_LOOP_RECOVERY_EXHAUSTED")
                state["last_instruction"] = self._build_tool_loop_recovery(
                    instruction, result_msg, tl_retry)[:8000]
                state["iteration"] += 1
                self._persist(state)
                log(action=f"sdk_loop.tool_loop_recovery:{pid}:retry={tl_retry}",
                    category="CODE", risk="LOW", result="RETRY")
                continue


            # ── SDK Timeout recovery ─────────────────────────────────────────
            if self._is_sdk_timeout(result_msg):
                to_retry = state.get("timeout_recoveries", 0) + 1
                state["timeout_recoveries"] = to_retry
                log(action=f"sdk_loop.sdk_timeout:{pid}:{iteration}:recovery={to_retry}",
                    category="CODE", risk="MEDIUM", result="AUTONOMOUS_RECOVER")
                if to_retry > self._max_timeout_recoveries:
                    state["status"] = LoopStatus.FAILED.value
                    state["error"]  = "SDK_TIMEOUT_RETRIES_EXCEEDED"
                    self._persist(state)
                    return self._done(state, False, "SDK_TIMEOUT_RETRIES_EXCEEDED")
                state["last_instruction"] = self._build_timeout_recovery(
                    state["request"], state["workspace"], iteration, to_retry)[:8000]
                state["iteration"] += 1
                self._persist(state)
                log(action=f"sdk_loop.timeout_recovery_start:{pid}:iter={iteration+1}",
                    category="CODE", risk="LOW", result="RETRY")
                continue


            # ── Record ────────────────────────────────────────────────
            result_dict = result_msg.to_dict() if result_msg else None
            rec = IterRecord(iteration=iteration, instruction=instruction,
                             result=result_dict, review=None)

            # ── Completion gate ────────────────────────────────────────
            if result_msg and self._passes_gate(result_msg):
                rec.review = {"decision": "COMPLETE", "summary": "All tests passed"}
                state["history"].append(rec.to_dict())
                state["last_result"] = result_dict
                state["last_review"] = rec.review
                state["status"]      = LoopStatus.COMPLETED.value
                self._persist(state)
                log(action=f"sdk_loop.complete:{pid}:{iteration}",
                    category="CODE", risk="LOW", result="OK")
                return self._done(state, True, "COMPLETED")

            # ── AI Review ─────────────────────────────────────────────
            review = self._ai_review(state, result_msg)
            rec.review = review
            state["history"].append(rec.to_dict())
            state["last_result"] = result_dict
            state["last_review"] = review
            self._persist(state)

            decision = (review or {}).get("decision", "FIX")
            if decision == "COMPLETE":
                # AI review COMPLETE diyse bile _passes_gate() zorunlu.
                # Gate False ise AI review bypass edilemez — FIX olarak devam et.
                if result_msg and self._passes_gate(result_msg):
                    state["status"] = LoopStatus.COMPLETED.value
                    self._persist(state)
                    log(action=f"sdk_loop.complete_by_review:{pid}:{iteration}",
                        category="CODE", risk="LOW", result="OK")
                    return self._done(state, True, "COMPLETED_BY_REVIEW")
                else:
                    # Gate failed — AI review override reddedildi
                    log(action=f"sdk_loop.review_complete_gate_failed:{pid}:{iteration}",
                        category="CODE", risk="LOW", result="GATE_BLOCKED")
                    decision = "FIX"  # next iteration olarak devam et
            if decision == "CANCEL":
                state["status"] = LoopStatus.CANCELLED.value
                self._persist(state)
                return self._done(state, False, "CANCELLED_BY_AI")

            # FIX → next iteration
            next_instr = (review or {}).get("next_instruction", "").strip()
            new_instruction = (next_instr or instruction)[:8000]

            # ── Repeated-instruction guard ─────────────────────────────────────
            # If the FIX instruction is identical to the previous one AND the
            # result/error has not changed, we are stuck in an infinite FIX loop.
            # Allow at most MAX_IDENTICAL_FIX_RETRIES consecutive identical fixes
            # before stopping with a controlled failure.
            MAX_IDENTICAL_FIX_RETRIES = 3
            prev_instr = state.get("last_instruction", "")
            prev_error = state.get("_last_fix_error", None)
            cur_error  = (getattr(result_msg, "error", None) or "") if result_msg else ""
            if (new_instruction == prev_instr and cur_error == prev_error):
                dup_count = state.get("_identical_fix_count", 0) + 1
                state["_identical_fix_count"] = dup_count
                log(action=f"sdk_loop.identical_fix:{pid}:{iteration}:count={dup_count}",
                    category="CODE", risk="MEDIUM", result="WARN")
                if dup_count >= MAX_IDENTICAL_FIX_RETRIES:
                    state["status"] = LoopStatus.FAILED.value
                    state["error"]  = (
                        f"IDENTICAL_FIX_LOOP: {dup_count} consecutive identical FIX "
                        f"instructions produced — infinite loop aborted. "
                        f"Last error: '{cur_error[:200] or 'none'}'. "
                        f"Likely cause: Ollama unavailable or pytest never run."
                    )
                    self._persist(state)
                    log(action=f"sdk_loop.infinite_fix_abort:{pid}:{iteration}",
                        category="CODE", risk="HIGH", result="FAIL")
                    return self._done(state, False, "IDENTICAL_FIX_LOOP_ABORT")
            else:
                state["_identical_fix_count"] = 0

            state["_last_fix_error"]   = cur_error
            state["last_instruction"]  = new_instruction
            state["iteration"] += 1
            state["clarif_retries"] = 0
            self._persist(state)

    # ── ClineSDK task yürütme ────────────────────────────────────────

    def _run_cline_task(self, pid, iteration, instruction, workspace,
                        target_workspace=None):
        """Fresh ClineSDKCodingClient ile task gönder, result bekle."""
        client = ClineSDKCodingClient(
            workspace_root=str(Path(workspace).parent),
            timeout=self._sdk_timeout,
        )
        if not client.connect():
            log(action=f"sdk_loop.connect_fail:{pid}:{iteration}",
                category="CODE", risk="HIGH", result="FAIL")
            return None

        task = TaskMessage(
            type="task",
            project_id=pid,
            iteration=iteration,
            instruction=self._wrap_autonomous(instruction),
            workspace=workspace,
            requirements=[],
            target_workspace=target_workspace,
        )
        if not client.submit_task(task):
            log(action=f"sdk_loop.submit_fail:{pid}:{iteration}",
                category="CODE", risk="HIGH", result="FAIL")
            return None

        log(action=f"sdk_loop.submitted:{pid}:{iteration}",
            category="CODE", risk="LOW", result="WAITING")
        return client.get_result(timeout=float(self._result_timeout))

    @staticmethod
    def _wrap_autonomous(instruction: str) -> str:
        header = (
            "AUTONOMOUS MODE — NO USER INTERACTION ALLOWED.\n"
            "Do NOT ask the user any questions.\n"
            "Do NOT wait for user input or confirmation.\n"
            "Do NOT use ask_followup_question tool.\n"
            "Make all decisions autonomously. Use the most reasonable default.\n"
            "Complete the task fully, then call submit_and_exit.\n"
            "─────────────────────────────────\n"
        )
        return header + instruction

    # ── Clarification detection / handling ──────────────────────────

    # ── Tool-loop detection & recovery ──────────────────────────────────

    _TOOL_LOOP_PATTERNS = [
        "consecutive identical calls",
        "repeated tool",
        "tool loop detected",
        "same tool call",
        "identical tool calls",
        "TOOL_LOOP:",
        "detected 5 consecutive",
        "detected 3 consecutive",
        "stopping to avoid a loop",
    ]

    @staticmethod
    def _detect_tool_loop(result: "ResultMessage | None") -> bool:
        """Return True if result indicates Cline SDK detected a repeated tool-call loop."""
        if result is None:
            return False
        from core.cline_sdk_coding_client import ClineSDKCodingClient
        err = (result.error or "").lower()
        summary = (result.summary or "").lower()
        if ClineSDKCodingClient._is_tool_loop_error(err):
            return True
        if ClineSDKCodingClient._is_tool_loop_error(summary):
            return True
        return False

    @staticmethod
    def _build_tool_loop_recovery(instruction: str, result: "ResultMessage | None",
                                   retry_n: int) -> str:
        """Build a recovery instruction that forces a different tool strategy."""
        prev_err = (result.error or result.summary or "") if result else ""
        header = (
            "AUTONOMOUS RECOVERY — TOOL LOOP DETECTED.\n"
            f"Attempt {retry_n} of recovery.\n\n"
            "The previous iteration entered a repeated tool-call loop "
            f"({prev_err[:200]}).\n\n"
            "CRITICAL RULES FOR THIS ATTEMPT:\n"
            "1. Do NOT repeat the same tool call you used last time.\n"
            "2. If you already read a file, use the content from memory — "
            "do NOT read it again.\n"
            "3. Use a different approach/tool/query than the previous attempt.\n"
            "4. If you have enough information, proceed to writing/editing files "
            "directly without additional reads.\n"
            "5. Complete the task and call submit_and_exit.\n\n"
            "ORIGINAL TASK:\n"
        )
        return header + instruction

    @staticmethod
    def _detect_clarification(result: ResultMessage) -> bool:
        if result.status == "success":
            return False
        text = " ".join([
            result.summary or "", result.error or "", result.tests.output or ""])
        return bool(_CLARIF_RE.search(text))

    @staticmethod
    def _expand_instruction(instruction: str, result: ResultMessage) -> str:
        ctx = f"\n\nNote: {(result.summary or '')[:200]}"
        addition = (
            "\n\nCRITICAL: Do NOT ask questions. Do NOT use ask_followup_question. "
            "Choose the simplest approach, implement it fully with pytest tests, "
            "run them, call submit_and_exit."
        )
        return instruction + ctx + addition

    # ── Gate & Review ────────────────────────────────────────────────

    @staticmethod
    def _passes_gate(result: ResultMessage) -> bool:
        """
        Gerçek başarı kriteri:
        - status == "success" (done_file.success=True)
        - hata yok
        - başarısız test yok
        - pytest gerçekten çalıştırılmış (pytest_rc != -1, VEYA passed > 0)

        NOT: pytest_rc==-1 VE passed==0 → test hiç çalıştırılmamış.
             Sadece rapor.md veya analiz_raporu.md yazan görevler bu gate'i geçemez.
             Bu, false-positive COMPLETED bildirimleri önler.
        """
        if result.status != "success":
            return False
        if result.error is not None:
            return False
        # Resolve passed/failed counts — support both real ResultMessage (.tests)
        # and lightweight mock objects that expose _parsed_passed/_parsed_failed
        import re as _re
        _parsed_failed  = getattr(result, "_parsed_failed",  None)
        _parsed_passed  = getattr(result, "_parsed_passed",  None)
        if _parsed_failed is None:
            tests_obj = getattr(result, "tests", None)
            _parsed_failed = getattr(tests_obj, "failed", 0) if tests_obj is not None else 0
        if _parsed_passed is None:
            tests_obj = getattr(result, "tests", None)
            _parsed_passed = getattr(tests_obj, "passed", 0) if tests_obj is not None else 0
        if _parsed_failed != 0:
            return False
        # summary formatı: "Cline SDK: N files, pytest Xp/Yf rc=Z"
        # pytest_rc == -1 means pytest was never run
        pytest_rc = getattr(result, "pytest_rc", None)
        if pytest_rc is None:
            m = _re.search(r"rc=(-?\d+)", result.summary or "")
            if m:
                try:
                    pytest_rc = int(m.group(1))
                except ValueError:
                    pytest_rc = -1
            else:
                pytest_rc = -1
        # No tests run at all (rc=-1, 0 passed) → not a real success
        if pytest_rc == -1 and _parsed_passed == 0:
            return False
        return True

    def _ai_review(self, state: dict, result) -> dict:
        if result is None:
            return {"decision": "FIX", "summary": "No result (timeout/crash)",
                    "next_instruction": self._build_fix(
                        state["last_instruction"], "No result -- retry.", ""),
                    "issues": ["NO_RESULT"]}
        if not self._ai_enabled:
            return self._gate_review(state, result)
        try:
            from core.ai_bridge import generate_code as ai_gen
            test_out = (result.tests.output or "")[-1500:]
            prompt = (
                f"Review autonomous coding task.\n"
                f"Project: {state['project_id']} Iter: {state['iteration']}\n"
                f"Status: {result.status}  Tests: "
                f"{result.tests.passed}p/{result.tests.failed}f\n"
                f"Error: {(result.error or '')[:300]}\nOutput:\n{test_out}\n\n"
                f"Request: {state['request'][:400]}\n\n"
                'JSON only: {"decision":"COMPLETE|FIX|CANCEL",'
                '"summary":"...","next_instruction":"...","issues":[]}'
            )
            resp = ai_gen(prompt)
            if not resp.get("success"):
                return self._gate_review(state, result)
            return self._parse_review_json(resp.get("response", ""), state, result)
        except Exception as e:
            log(action=f"sdk_loop.ai_err:{e}", category="CODE",
                risk="LOW", result="WARN")
            return self._gate_review(state, result)

    def _gate_review(self, state: dict, result: ResultMessage) -> dict:
        if self._passes_gate(result):
            return {"decision": "COMPLETE", "summary": "Gate: tests passed",
                    "next_instruction": "", "issues": []}
        test_out  = (result.tests.output or "")[-800:]
        error_out = (result.error or "")[:300]
        return {
            "decision": "FIX",
            "summary": f"Tests: {result.tests.failed}f/{result.tests.passed}p",
            "next_instruction": self._build_fix(
                state["last_instruction"], error_out, test_out),
            "issues": [f"failed={result.tests.failed}"],
        }

    @staticmethod
    def _build_fix(original: str, error: str, test_output: str) -> str:
        # FIX: empty error+output → produce concrete recovery guidance instead of
        # an empty/useless FIX instruction (happens when Ollama is down or pytest
        # was never run).  This prevents the infinite identical-FIX-instruction loop.
        error_trimmed  = (error or "").strip()
        output_trimmed = (test_output or "").strip()

        if not error_trimmed and not output_trimmed:
            # No concrete failure information available — give explicit guidance.
            diagnostic = (
                "DIAGNOSTIC: No error message and no test output were captured.\n"
                "Possible causes:\n"
                "  1. pytest was never executed — ensure you run 'python -m pytest' "
                "before calling submit_and_exit.\n"
                "  2. The AI review provider (Ollama) is unavailable — the loop will "
                "retry without AI guidance.\n"
                "  3. The task produced no output files at all.\n\n"
                "RECOVERY ACTIONS:\n"
                "  - Check that pytest is installed and runnable in the workspace.\n"
                "  - Run 'python -m pytest -v' and capture the output.\n"
                "  - If no test files exist, create at least one test file and run it.\n"
                "  - Do NOT call submit_and_exit until pytest exits with rc=0.\n"
            )
        else:
            diagnostic = (
                f"Error: {error_trimmed[:300]}\n\n"
                f"Test output:\n{output_trimmed[:600]}\n"
            )

        return (
            f"Previous attempt failed. Fix the issues.\n\n"
            f"{diagnostic}\n"
            f"Original task:\n{original[:1000]}\n\n"
            "Do NOT ask questions. Fix autonomously, run tests, "
            "call submit_and_exit when tests pass."
        )
    @staticmethod
    def _is_sdk_timeout(result) -> bool:
        """Return True if the result represents a real SDK_TIMEOUT (not tool-loop, not crash)."""
        if result is None:
            return False
        err = (result.error or "").upper()
        return "SDK_TIMEOUT" in err and "TOOL_LOOP" not in err

    @staticmethod
    def _build_timeout_recovery(original_request: str, workspace: str,
                                  timed_out_iter: int, retry_n: int) -> str:
        """Build a recovery instruction for the new session after SDK_TIMEOUT."""
        import os
        # List existing files in workspace for context
        ws_files = []
        try:
            ws_p = Path(workspace)
            ws_files = [f.name for f in ws_p.iterdir()
                        if f.is_file() and not f.name.startswith(".")]
        except Exception:
            pass
        files_ctx = (f"Existing files in workspace: {ws_files}"
                     if ws_files else "Workspace appears empty.")
        return (
            f"TIMEOUT RECOVERY — Attempt {retry_n}\n\n"
            f"The previous SDK session (iteration {timed_out_iter}) timed out "
            f"before completing the task.\n\n"
            f"Workspace: {workspace}\n"
            f"{files_ctx}\n\n"
            "INSTRUCTIONS:\n"
            "1. DO NOT restart from scratch if files already exist.\n"
            "2. First inspect the workspace with read_files or run_commands.\n"
            "3. Understand what was already done.\n"
            "4. Continue from where the previous session left off.\n"
            "5. Complete ALL remaining steps.\n"
            "6. Run pytest to verify correctness.\n"
            "7. Call submit_and_exit when tests pass.\n\n"
            f"Original task:\n{original_request[:1500]}\n\n"
            "Do NOT ask questions. Work autonomously. Complete the task fully."
        )



    # ── Post-MAX_ITERATIONS validation ───────────────────────────────────
    #
    # Hedef dizinde bağımsız pytest çalıştır. Bu metod ClineSDK çağırmaz,
    # sonsuz döngüye girmez — tek seferlik subprocess + zaman aşımı.

    def _run_post_validation(self, state: dict) -> dict:
        """
        MAX_ITERATIONS_EXCEEDED sonrası hedef dizinde bağımsız pytest çalıştırır.

        Dönüş sözlüğü:
          passed   : bool   — tüm testler geçti mi
          outcome  : str    — "tests_passed" | "tests_failed" | "no_tests" |
                              "no_infra" | "wrong_dir" | "error" | "timeout"
          pytest_rc: int    — pytest çıkış kodu (-1 çalışmadıysa)
          passed_n : int    — geçen test sayısı
          failed_n : int    — başarısız test sayısı
          output   : str    — son 2000 karakter pytest çıktısı
          dir_used : str    — pytest'in çalıştırıldığı dizin
        """
        import subprocess
        import sys as _sys

        pid = state["project_id"]

        # Doğrulama dizinini belirle: önce target_workspace, sonra workspace
        tws = state.get("target_workspace") or ""
        ws  = state.get("workspace") or ""
        _check_dir = (tws if tws else ws).strip()

        result_base = {
            "passed":    False,
            "outcome":   "error",
            "pytest_rc": -1,
            "passed_n":  0,
            "failed_n":  0,
            "output":    "",
            "dir_used":  _check_dir,
        }

        if not _check_dir:
            log(action=f"sdk_loop.post_val.no_dir:{pid}",
                category="CODE", risk="MEDIUM", result="NO_DIR")
            return {**result_base, "outcome": "wrong_dir"}

        check_p = Path(_check_dir)

        # Dizin var mı?
        if not check_p.exists() or not check_p.is_dir():
            log(action=f"sdk_loop.post_val.dir_missing:{pid}:{_check_dir}",
                category="CODE", risk="MEDIUM", result="DIR_MISSING")
            return {**result_base, "outcome": "wrong_dir"}

        # Güvenlik: path sadece home veya JARVIS altında olmalı
        _home   = str(Path.home()).lower()
        _jarvis = str(JARVIS_ROOT).lower()
        _cp     = str(check_p.resolve()).lower()
        if not (_cp.startswith(_home) or _cp.startswith(_jarvis)):
            log(action=f"sdk_loop.post_val.unsafe_dir:{pid}:{_check_dir}",
                category="CODE", risk="HIGH", result="UNSAFE_DIR")
            return {**result_base, "outcome": "wrong_dir"}

        # Test dosyası var mı? (recursive glob)
        test_files = list(check_p.rglob("test_*.py")) + list(check_p.rglob("*_test.py"))
        if not test_files:
            log(action=f"sdk_loop.post_val.no_tests:{pid}",
                category="CODE", risk="LOW", result="NO_TESTS")
            return {**result_base, "outcome": "no_tests"}

        # pytest çalıştır — max 90 saniye, ana bütçeyi aşmaz
        _TIMEOUT = 90
        try:
            proc = subprocess.run(
                [_sys.executable, "-m", "pytest", str(check_p), "-q",
                 "--tb=short", "--no-header"],
                capture_output=True,
                text=True,
                timeout=_TIMEOUT,
                cwd=str(check_p),
            )
        except FileNotFoundError:
            log(action=f"sdk_loop.post_val.no_pytest:{pid}",
                category="CODE", risk="MEDIUM", result="NO_INFRA")
            return {**result_base, "outcome": "no_infra"}
        except subprocess.TimeoutExpired:
            log(action=f"sdk_loop.post_val.timeout:{pid}",
                category="CODE", risk="MEDIUM", result="TIMEOUT")
            return {**result_base, "outcome": "timeout"}
        except Exception as exc:
            log(action=f"sdk_loop.post_val.error:{pid}:{exc}",
                category="CODE", risk="MEDIUM", result="ERROR")
            return {**result_base, "outcome": "error",
                    "output": str(exc)[:500]}

        rc  = proc.returncode
        out = (proc.stdout or "") + (proc.stderr or "")
        out = out[-2000:]

        # Geçen/başarısız test sayılarını parse et
        import re as _re
        passed_n = 0
        failed_n = 0
        m_pass = _re.search(r"(\d+) passed", out)
        m_fail = _re.search(r"(\d+) failed", out)
        if m_pass:
            try: passed_n = int(m_pass.group(1))
            except ValueError: pass
        if m_fail:
            try: failed_n = int(m_fail.group(1))
            except ValueError: pass

        # Başarı kriterleri (mevcut _passes_gate ile aynı mantık):
        #   rc == 0 VE failed == 0 VE passed > 0
        passed = (rc == 0 and failed_n == 0 and passed_n > 0)
        outcome = "tests_passed" if passed else (
            "tests_failed" if failed_n > 0 or rc != 0 else "no_tests")

        log(action=(f"sdk_loop.post_val.result:{pid}:"
                    f"rc={rc}:p={passed_n}:f={failed_n}:passed={passed}"),
            category="CODE", risk="LOW", result="OK" if passed else "FAIL")

        return {
            "passed":    passed,
            "outcome":   outcome,
            "pytest_rc": rc,
            "passed_n":  passed_n,
            "failed_n":  failed_n,
            "output":    out,
            "dir_used":  str(check_p.resolve()),
        }

    def _parse_review_json(self, raw: str, state: dict, result) -> dict:
        raw = raw.strip()
        m = re.search(r"```(?:json)?\s*({.*?})\s*```", raw, re.DOTALL)
        if not m:
            m = re.search(r"({[^{}]*})", raw, re.DOTALL)
        if m:
            try:
                d = json.loads(m.group(1))
                dec = d.get("decision", "")
                if dec in ("COMPLETE", "FIX", "CANCEL"):
                    return {
                        "decision": dec,
                        "summary": str(d.get("summary", ""))[:400],
                        "next_instruction": str(
                            d.get("next_instruction", ""))[:8000],
                        "issues": [str(i) for i in d.get("issues", [])][:10],
                    }
            except Exception:
                pass
        return self._gate_review(state, result)

    # ── State management ────────────────────────────────────────────

    def _init_state(self, pid, request, workspace, requirements,
                    target_workspace=None) -> dict:
        state = {
            "project_id":       pid,
            "request":          request,
            "workspace":        workspace,
            "target_workspace": target_workspace,
            "requirements":     requirements,
            "iteration":        1,
            "max_iterations":   self._max_iter,
            "status":           LoopStatus.RUNNING.value,
            "last_instruction": request,
            "last_result":      None,
            "last_review":      None,
            "history":          [],
            "error":            None,
            "clarif_retries":    0,
            "tool_loop_retries": 0,
            "timeout_recoveries": 0,
            "created_at":        time.time(),
        }
        with self._lock:
            self._active[pid] = state
        return state

    def _done(self, state: dict, success: bool, reason: str,
              post_validation: dict = None) -> dict:
        result = {
            "success":             success,
            "project_id":          state["project_id"],
            "status":              state["status"],
            "iterations":          state["iteration"],
            "reason":              reason,
            "history":             state["history"],
            "last_review":         state.get("last_review"),
            "workspace":           state.get("workspace"),
            "target_workspace":    state.get("target_workspace"),
            "timeout_recoveries":  state.get("timeout_recoveries", 0),
            "tool_loop_retries":   state.get("tool_loop_retries", 0),
        }
        if post_validation is not None:
            result["post_validation"] = post_validation
        elif state.get("post_validation"):
            result["post_validation"] = state["post_validation"]
        return result

    def _state_file(self, pid: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_\-]", "_", pid)
        return self._state_dir / f"sdkloop_{safe}.json"

    def _persist(self, state: dict) -> None:
        path = self._state_file(state["project_id"])
        tmp  = path.with_suffix(".tmp")
        try:
            tmp.write_text(
                json.dumps(state, ensure_ascii=False, default=str),
                encoding="utf-8",
            )
            tmp.replace(path)
        except Exception as exc:
            log(action=f"sdk_loop.persist_err:{exc}",
                category="CODE", risk="HIGH", result="ERROR")

    def _load_persisted_states(self) -> None:
        for f in self._state_dir.glob("sdkloop_*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                if d.get("status") == LoopStatus.RUNNING.value:
                    d["status"] = LoopStatus.FAILED.value
                    d["error"]  = "CRASH_RECOVERY"
                    tmp = f.with_suffix(".tmp")
                    tmp.write_text(
                        json.dumps(d, ensure_ascii=False, default=str),
                        encoding="utf-8")
                    tmp.replace(f)
                    log(action=f"sdk_loop.crash_recovery:{d.get('project_id','?')}",
                        category="CODE", risk="MEDIUM", result="RECOVERED")
                self._active[d["project_id"]] = d
            except Exception as exc:
                log(action=f"sdk_loop.load_err:{f.name}:{exc}",
                    category="CODE", risk="HIGH", result="ERROR")


# ── Singleton factory ─────────────────────────────────────────────────
_loop_instance: Optional[ClineSDKAutonomousLoop] = None


def get_autonomous_loop(
    workspace_root=None,
    max_iterations: int = MAX_ITER_DEFAULT,
    ai_enabled: bool = True,
) -> ClineSDKAutonomousLoop:
    global _loop_instance
    if _loop_instance is None:
        _loop_instance = ClineSDKAutonomousLoop(
            workspace_root=workspace_root,
            max_iterations=max_iterations,
            ai_enabled=ai_enabled,
        )
    return _loop_instance

