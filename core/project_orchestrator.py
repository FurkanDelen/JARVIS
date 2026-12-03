"""
JARVIS CORE v2.3-FINAL — Project Orchestrator
AI <-> JARVIS <-> Client dongusu state machine.

GERCEK SINIRLAR (Phase 4A):
- AI: Ollama local (offline ise NOT_AVAILABLE)
- Client: Cline file-based PARTIAL (inject API yok)
- Mod: SEMI_AUTOMATIC
"""
import json, uuid
from pathlib import Path
from datetime import datetime
from core.logger import log, log_blocked
from core.jarvis_paths import WORKSPACE_DIR
from core.security_patterns import check_input_length

class State:
    IDLE="IDLE"; PLANNING="PLANNING"; PROMPT_READY="PROMPT_READY"
    CLIENT_EXECUTION="CLIENT_EXECUTION"; CLIENT_RESULT="CLIENT_RESULT"
    AI_REVIEW="AI_REVIEW"; FIX_REQUIRED="FIX_REQUIRED"
    TESTING="TESTING"; VALIDATION="VALIDATION"
    COMPLETED="COMPLETED"; FAILED="FAILED"; CANCELLED="CANCELLED"

COMPLETION_CRITERIA = [
    "requirements_complete","source_files_valid",
    "tests_pass","critical_errors_zero","requested_features_implemented",
]
MAX_ITERATIONS = 20


class ProjectOrchestrator:
    def __init__(self, project_id: str = ""):
        self.project_id = project_id or str(uuid.uuid4())[:8]
        self.state      = State.IDLE
        self.iteration  = 0
        self.history    = []
        WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
        (WORKSPACE_DIR / "drafts").mkdir(parents=True, exist_ok=True)
        self.state_file = WORKSPACE_DIR / "drafts" / f"orch_{self.project_id}.json"

    def _save(self) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "project_id": self.project_id, "state": self.state,
            "iteration": self.iteration, "history": self.history[-20:],
            "saved_at": datetime.now().isoformat(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def _load(self) -> bool:
        if not self.state_file.exists(): return False
        try:
            d = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.state = d.get("state", State.IDLE)
            self.iteration = d.get("iteration", 0)
            self.history = d.get("history", [])
            return True
        except Exception: return False

    def _record(self, action: str, detail: str = "", success: bool = True) -> None:
        self.history.append({
            "iteration": self.iteration, "state": self.state,
            "action": action[:200], "detail": detail[:200],
            "success": success, "timestamp": datetime.now().isoformat(),
        })
        self._save()
        log(action=f"orch.{action}", category="GENERAL",
            risk="LOW", result="OK" if success else "ERROR", detail=detail[:80])

    def _transition(self, new_state: str) -> None:
        old = self.state; self.state = new_state
        self._record(f"transition:{old}->{new_state}")

    def get_status(self) -> dict:
        return {
            "project_id": self.project_id, "state": self.state,
            "iteration": self.iteration, "history_count": len(self.history),
            "state_file": str(self.state_file),
        }

    def cancel(self) -> dict:
        self._transition(State.CANCELLED)
        return {"success": True, "state": State.CANCELLED}

    def mark_client_complete(self, result_summary: str = "") -> dict:
        self._transition(State.CLIENT_RESULT)
        self._record("client_complete", result_summary[:200])
        self._transition(State.VALIDATION)
        return {
            "success": True, "state": self.state,
            "message": "Client tamamladi. /project validate ile dogrulayin.",
        }

    def validate(self, checks: dict) -> dict:
        passed = [k for k in COMPLETION_CRITERIA if checks.get(k)]
        failed = [k for k in COMPLETION_CRITERIA if not checks.get(k)]
        all_ok = len(failed) == 0
        if all_ok:
            self._transition(State.COMPLETED)
            self._record("validation_passed", f"{len(passed)} kriter PASS")
        else:
            self._transition(State.FIX_REQUIRED)
            self._record("validation_failed", f"eksik: {failed}", success=False)
        return {
            "success": all_ok, "state": self.state,
            "passed": passed, "failed": failed,
            "message": "TAMAMLANDI" if all_ok else f"Duzeltme gerekli: {failed}",
        }

    def start(self, user_request: str) -> dict:
        too_long, reason = check_input_length(user_request)
        if too_long:
            log_blocked("orchestrator.start", reason)
            return {"success": False, "error": reason, "state": State.FAILED}
        if not user_request.strip():
            return {"success": False, "error": "Bos istek", "state": State.FAILED}
        if self.iteration >= MAX_ITERATIONS:
            self._transition(State.FAILED)
            return {"success": False,
                    "error": f"Max iteration ({MAX_ITERATIONS}) asild",
                    "state": State.FAILED}
        self.iteration += 1
        self._transition(State.PLANNING)

        from core.ai_bridge import check_status as ai_st, generate
        from core.client_bridge import check_status as cl_st, write_prompt_file
        ai_info = ai_st(); cl_info = cl_st()

        self._transition(State.PROMPT_READY)
        if ai_info["status"] != "NOT_AVAILABLE":
            ai_result = generate(
                prompt=f"Kullanici istegi: {user_request}\n\nGereksinimler ve ilk adimlar:",
                system=(
                    "Sen bir yazilim gelistirme asistanisin. "
                    "Kullanicinin istegini analiz et, gereksinimler listesi cikar. "
                    "Sadece Turkce yaz. Secret/API key yazma."
                )
            )
        else:
            ai_result = {"success": False, "response": "", "error": "Ollama offline"}

        prompt_content = (
            f"## Kullanici Istegi\n{user_request}\n\n"
            f"## AI Analizi\n"
            f"{ai_result.get('response','[AI offline — manuel analiz gerekli]')}\n\n"
            f"## Talimatlar\nGelistirme yap. Test yaz. Sonucu raporla."
        )
        prompt_result = write_prompt_file(prompt_content, self.project_id)
        self._transition(State.CLIENT_EXECUTION)
        self._record("prompt_ready", f"file={prompt_result.get('file','?')[:60]}")

        return {
            "success":       True,
            "state":         self.state,
            "project_id":    self.project_id,
            "iteration":     self.iteration,
            "ai_status":     ai_info["status"],
            "client_status": cl_info["status"],
            "ai_response":   ai_result.get("response", "")[:500],
            "prompt_file":   prompt_result.get("file", ""),
            "automation":    "SEMI_AUTOMATIC",
            "next_step": (
                "Prompt dosyasini ac ve Cline'a yapistir. "
                "Cline tamamlayinca /project result komutunu kullan."
            ),
        }


# ── GLOBAL REGISTRY ──────────────────────────────────────────────────
_active: dict = {}

def get_or_create(project_id: str = "") -> ProjectOrchestrator:
    pid = project_id or str(uuid.uuid4())[:8]
    if pid not in _active:
        orch = ProjectOrchestrator(pid)
        orch._load()
        _active[pid] = orch
    return _active[pid]

def list_active() -> list:
    return [o.get_status() for o in _active.values()]