"""
JARVIS CORE — Phase 5C: Project Runner
CLI /project start|status|pause|resume|cancel komutlarini yoneten
thread-safe state manager. Native Code Engine ile entegre calisir.
"""
import json, threading, time, uuid
from pathlib import Path
from datetime import datetime
from core.logger import log
from core.jarvis_paths import WORKSPACE_DIR
from core.security_patterns import check_input_length, normalize_input

# Telegram notifier — lazy import to avoid circular deps; graceful if missing
def _telegram_notify_final_handoff(runner) -> None:
    """
    Tüm acceptance gate'ler geçtikten sonra FINAL HANDOFF bildirimi gönder.
    Bu genel bir mekanizmadır — Silver Bullet'a özgü değildir.
    gate_status içindeki 'all_gates_passed' True ise tetiklenir.
    """
    try:
        from core.telegram_notifier import send_final_handoff
        gate = runner.gate_status or {}
        # Only send if all gates passed
        if not gate.get("all_gates_passed", False):
            return
        name = (runner.request or "")[:60].replace("\n", " ")
        # Extract backtest metrics from gate_status if present
        metrics = gate.get("metrics", {})
        ok = send_final_handoff(
            project_id=runner.project_id,
            project_name=name,
            oos_wr=str(metrics.get("oos_wr", "")),
            oos_pf=str(metrics.get("oos_pf", "")),
            oos_trades=str(metrics.get("oos_trades", "")),
            max_dd=str(metrics.get("max_dd", "")),
            walk_forward=str(metrics.get("walk_forward", "")),
            robustness=str(metrics.get("robustness", "")),
            human_intervention=0,
            extra_note=metrics.get("extra_note", ""),
        )
        if ok:
            # Persist READY_FOR_USE state
            ms = _load_mission_state()
            ms[runner.project_id] = {
                "mission_status": "COMPLETE",
                "handoff_status": "READY",
                "human_intervention": 0,
                "project_name": name,
                "completed_at": datetime.now().isoformat(),
                "gate_status": gate,
            }
            _save_mission_state(ms)
            with runner._lock:
                runner.state = PState.READY_FOR_USE
                runner._save_state()
            log(action=f"project_runner.final_handoff_sent:{runner.project_id}",
                category="GENERAL", risk="LOW", result="OK")
    except Exception as exc:
        log(action=f"project_runner.final_handoff_error:{type(exc).__name__}",
            category="GENERAL", risk="LOW", result="WARN")


def _enqueue_notification(event_id: str, text: str) -> None:
    """Notification queue'ya ekle. Hata olursa sessizce geç."""
    try:
        from core.notification_queue import enqueue
        enqueue(event_id, text)
    except Exception:
        pass


def _telegram_notify_completion(runner) -> None:
    """COMPLETED sonrası Telegram bildirimi gönder. Hata olursa sessizce geç."""
    try:
        from core.telegram_notifier import send_completion
        duration = ""
        if runner.started_at:
            try:
                delta = datetime.now() - datetime.fromisoformat(runner.started_at)
                m, s = divmod(int(delta.total_seconds()), 60)
                h, m = divmod(m, 60)
                duration = f"{h}h {m}m {s}s" if h else f"{m}m {s}s"
            except Exception:
                pass
        name = (runner.request or "")[:60].replace("\n", " ")
        report = ""
        if runner.project_dir:
            rp = runner.project_dir / "experiments" / "FINAL_REPORT_V3.md"
            if not rp.exists():
                rp = runner.project_dir / "FINAL_REPORT.md"
            if rp.exists():
                report = str(rp)
        send_completion(
            project_id=runner.project_id,
            project_name=name,
            duration=duration,
            iterations=runner.iteration,
            gate_status=runner.gate_status,
            report_path=report,
        )
    except Exception:
        pass  # Telegram hata versele JARVIS devam eder


def _telegram_notify_failure(runner) -> None:
    """FAILED sonrası Telegram bildirimi gönder. Hata olursa sessizce geç."""
    try:
        from core.telegram_notifier import send_failure
        name = (runner.request or "")[:60].replace("\n", " ")
        send_failure(
            project_id=runner.project_id,
            project_name=name,
            iteration=runner.iteration,
            error=runner.last_error or "Unknown error",
            final_state="FAILED",
        )
    except Exception:
        pass

MAX_PROMPT_LEN = 8000
STATE_FILE     = WORKSPACE_DIR / "drafts" / "active_project.json"

# Terminal state guard — imported lazily to avoid circular deps
def _guard_transition(from_state: str, to_state: str) -> str:
    """Return allowed new state, silently blocking illegal transitions."""
    try:
        from core.terminal_state_guard import safe_transition
        return safe_transition(from_state, to_state)
    except Exception:
        return to_state  # permissive fallback

class PState:
    IDLE="IDLE"; RUNNING="RUNNING"; PAUSED="PAUSED"
    COMPLETED="COMPLETED"; FAILED="FAILED"; CANCELLED="CANCELLED"
    READY_FOR_USE="READY_FOR_USE"  # Final handoff complete — mission done

# ── Mission state file ─────────────────────────────────────────────────────
_MISSION_STATE_FILE = WORKSPACE_DIR / "drafts" / "mission_state.json"

def _load_mission_state() -> dict:
    """Mission state dosyasını yükle."""
    try:
        if _MISSION_STATE_FILE.exists():
            return json.loads(_MISSION_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}

def _save_mission_state(state: dict) -> None:
    """Mission state'i atomik olarak kaydet."""
    try:
        _MISSION_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _MISSION_STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_MISSION_STATE_FILE)
    except Exception:
        pass


class ProjectRunner:
    """Thread-safe proje run yoneticisi. Tek aktif run destekler."""

    def __init__(self):
        self._lock      = threading.Lock()
        self._thread: threading.Thread | None = None
        self._pause_ev  = threading.Event()
        self._cancel_ev = threading.Event()
        self._pause_ev.set()          # baslangiçta pause yok

        self.state        = PState.IDLE
        self.project_id   = ""
        self.request      = ""
        self.iteration    = 0
        self.max_iter     = 20
        self.started_at: str  = ""
        self.last_test    = ""
        self.last_error   = ""
        self.gate_status: dict = {}
        self.project_dir: Path | None = None
        self._load_state()

    # ── PUBLIC COMMANDS ────────────────────────────────────────────────

    def start(self, prompt: str) -> dict:
        with self._lock:
            if self.state == PState.RUNNING:
                return {"ok": False,
                        "msg": "Zaten calisan bir proje var. /project status veya /project cancel kullanin."}
            if self.state == PState.PAUSED:
                return {"ok": False,
                        "msg": "Duraklatilmis proje var. /project resume veya /project cancel kullanin."}
            prompt = prompt.strip()
            if not prompt:
                return {"ok": False, "msg": "Bos prompt reddedildi."}
            if len(prompt) > MAX_PROMPT_LEN:
                return {"ok": False, "msg": f"Prompt cok uzun (max {MAX_PROMPT_LEN} karakter)."}
            if len(normalize_input(prompt)) > MAX_PROMPT_LEN:
                return {"ok": False, "msg": "Normalize edilmis prompt cok uzun."}

            self.project_id  = str(uuid.uuid4())[:8]
            self.request     = prompt
            self.iteration   = 0
            self.last_test   = ""
            self.last_error  = ""
            self.gate_status = {}
            self.started_at  = datetime.now().isoformat()
            self.state       = PState.RUNNING
            safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in prompt[:30])
            self.project_dir = WORKSPACE_DIR / f"proj_{self.project_id}_{safe_name}"
            self.project_dir.mkdir(parents=True, exist_ok=True)
            self._pause_ev.set()
            self._cancel_ev.clear()
            self._save_state()

        self._thread = threading.Thread(
            target=self._run_loop, daemon=True,
            name=f"jarvis-project-{self.project_id}")
        self._thread.start()
        return {"ok": True, "msg": f"Proje baslatildi. ID: {self.project_id}"}

    def status(self) -> dict:
        with self._lock:
            elapsed = ""
            if self.started_at:
                try:
                    delta = datetime.now() - datetime.fromisoformat(self.started_at)
                    m, s = divmod(int(delta.total_seconds()), 60)
                    elapsed = f"{m:02d}:{s:02d}"
                except Exception:
                    elapsed = "?"
            return {
                "state": self.state, "project_id": self.project_id,
                "request": self.request[:80] + ("..." if len(self.request) > 80 else ""),
                "iteration": self.iteration, "max_iter": self.max_iter,
                "last_test": self.last_test,
                "last_error": self.last_error[:120] if self.last_error else "",
                "gate_status": self.gate_status, "elapsed": elapsed,
                "project_dir": str(self.project_dir) if self.project_dir else "",
            }

    def pause(self) -> dict:
        with self._lock:
            if self.state != PState.RUNNING:
                return {"ok": False, "msg": f"Duraklatilamaz: state={self.state}"}
            self._pause_ev.clear()
            self.state = PState.PAUSED
            self._save_state()
        return {"ok": True, "msg": "Proje duraklatildi."}

    def resume(self) -> dict:
        with self._lock:
            if self.state != PState.PAUSED:
                return {"ok": False, "msg": f"Devam ettirilemez: state={self.state}"}
            self.state = PState.RUNNING
            self._save_state()
            self._pause_ev.set()
        return {"ok": True, "msg": f"Proje devam ediyor. Iteration: {self.iteration}"}

    def cancel(self) -> dict:
        with self._lock:
            if self.state not in (PState.RUNNING, PState.PAUSED):
                return {"ok": False, "msg": f"Iptal edilecek aktif proje yok. state={self.state}"}
            self._cancel_ev.set()
            self._pause_ev.set()
            self.state = PState.CANCELLED
            self._save_state()
        return {"ok": True, "msg": "Proje iptal edildi."}

    def reset(self) -> None:
        with self._lock:
            if self.state in (PState.RUNNING, PState.PAUSED):
                return
            self.state = PState.IDLE; self.project_id = ""; self.request = ""
            self.iteration = 0; self.project_dir = None; self.gate_status = {}
            self._save_state()

    # ── INTERNAL LOOP ──────────────────────────────────────────────────

    def _run_loop(self) -> None:
        try:
            # ── Engine secimi: SDK varsa autonomous, yoksa Ollama fallback ──
            from core.cline_sdk_coding_client import _sdk_available, _read_api_key, _find_node
            use_sdk = _sdk_available() and bool(_read_api_key()) and bool(_find_node())
            if use_sdk:
                self._run_loop_sdk()
            else:
                self._run_loop_native()
        except Exception as exc:
            with self._lock:
                self.state = PState.FAILED
                self.last_error = str(exc)[:200]
                self._save_state()
            log(action="project_runner.error", category="GENERAL",
                risk="HIGH", result="ERROR", detail=str(exc)[:80])
            print(f"\n  [JARVIS] Hata: {exc}\n  jarvis> ", end="", flush=True)

    def _run_loop_sdk(self) -> None:
        """ClineSDKAutonomousLoop ile tam autonomous calisma (Claude API)."""
        import threading as _th
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop

        print(f"\n  [JARVIS] Otonom gelistirme basliyor (Cline SDK + Claude)...")
        print(f"  [REQUEST] {self.request}")
        print(f"  [ENGINE] ClineSDK Autonomous Loop | max {self.max_iter} iteration\n")

        loop = ClineSDKAutonomousLoop(
            workspace_root=str(self.project_dir.parent),
            max_iterations=self.max_iter,
            ai_enabled=True,
        )

        # Cancel watcher thread — cancel_ev set olunca flag'i isaretle
        _stop = [False]
        def _watch():
            while not _stop[0]:
                if self._cancel_ev.is_set():
                    _stop[0] = True
                    break
                time.sleep(0.5)
        _th.Thread(target=_watch, daemon=True).start()

        try:
            result = loop.start(
                request=self.request,
                workspace=str(self.project_dir),
            )
        finally:
            _stop[0] = True

        with self._lock:
            if self._cancel_ev.is_set():
                self.state = _guard_transition(self.state, PState.CANCELLED)
            elif result.get("success"):
                self.state       = _guard_transition(self.state, PState.COMPLETED)
                self.gate_status = result.get("last_review") or {}
                self.iteration   = result.get("iterations", self.iteration)
            else:
                self.state      = _guard_transition(self.state, PState.FAILED)
                self.last_error = result.get("reason", "") or "SDK loop basarisiz"
                self.iteration  = result.get("iterations", self.iteration)
            self._save_state()

        if self.state == PState.COMPLETED:
            iters = result.get("iterations", "?")
            print(f"\n  [JARVIS] Proje tamamlandi! ({iters} iterasyon) -> {self.project_dir}")
            _telegram_notify_completion(self)
            # Final handoff — only if all_gates_passed in gate_status
            _telegram_notify_final_handoff(self)
        elif self.state == PState.FAILED:
            print(f"\n  [JARVIS] Proje basarisiz: {self.last_error}")
            _telegram_notify_failure(self)
        else:
            print(f"\n  [JARVIS] Proje iptal edildi.")
        print("  jarvis> ", end="", flush=True)

    def _run_loop_native(self) -> None:
        """NativeCodeEngine (Ollama) fallback — SDK yokken kullanilir."""
        from core.native_code_engine import NativeCodeEngine
        print(f"\n  [JARVIS] Otonom gelistirme basliyor (Native/Ollama fallback)...")
        print(f"  [REQUEST] {self.request}")
        print(f"  [ENGINE] Native Code Engine | max {self.max_iter} iteration\n")
        engine = NativeCodeEngine(project_dir=self.project_dir)
        result = engine.run(
            user_request=self.request, max_iterations=self.max_iter,
            pause_event=self._pause_ev, cancel_event=self._cancel_ev,
            progress_cb=self._progress_callback,
        )
        with self._lock:
            if self._cancel_ev.is_set():
                self.state = _guard_transition(self.state, PState.CANCELLED)
            elif result.get("success"):
                self.state = _guard_transition(self.state, PState.COMPLETED)
                self.gate_status = result.get("gate", {})
            else:
                self.state = _guard_transition(self.state, PState.FAILED)
                self.last_error = result.get("error", "Bilinmeyen hata")
            self._save_state()
        if self.state == PState.COMPLETED:
            print(f"\n  [JARVIS] Proje tamamlandi! ({self.project_dir})")
            _telegram_notify_completion(self)
            # Final handoff — only if all_gates_passed in gate_status
            _telegram_notify_final_handoff(self)
        elif self.state == PState.FAILED:
            print(f"\n  [JARVIS] Proje basarisiz: {self.last_error}")
            _telegram_notify_failure(self)
        else:
            print(f"\n  [JARVIS] Proje iptal edildi.")
        print("  jarvis> ", end="", flush=True)

    def _progress_callback(self, iteration: int, action: str,
                           test_result: str = "", error: str = "") -> bool:
        with self._lock:
            self.iteration = iteration
            if test_result: self.last_test = test_result
            if error:       self.last_error = error[:200]
            self._save_state()
        self._pause_ev.wait()          # pause bloklar
        return not self._cancel_ev.is_set()

    # ── STATE PERSISTENCE ──────────────────────────────────────────────

    def _save_state(self) -> None:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = STATE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "state": self.state, "project_id": self.project_id,
                "request": self.request, "iteration": self.iteration,
                "started_at": self.started_at, "last_test": self.last_test,
                "last_error": self.last_error, "gate_status": self.gate_status,
                "project_dir": str(self.project_dir) if self.project_dir else "",
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(STATE_FILE)
        except Exception:
            pass

    def _load_state(self) -> None:
        try:
            if not STATE_FILE.exists(): return
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            saved = d.get("state", PState.IDLE)
            # RUNNING/PAUSED => crash recovery => FAILED
            self.state = PState.FAILED if saved in (PState.RUNNING, PState.PAUSED) else saved
            if saved in (PState.RUNNING, PState.PAUSED):
                self.last_error = "JARVIS yeniden baslatildi — onceki run kesildi"
            self.project_id  = d.get("project_id", "")
            self.request     = d.get("request", "")
            self.iteration   = d.get("iteration", 0)
            self.started_at  = d.get("started_at", "")
            self.last_test   = d.get("last_test", "")
            self.last_error  = d.get("last_error", self.last_error)
            self.gate_status = d.get("gate_status", {})
            pd = d.get("project_dir", "")
            self.project_dir = Path(pd) if pd else None
        except Exception:
            pass


# ── Singleton ──────────────────────────────────────────────────────────
_runner: ProjectRunner | None = None

def get_runner() -> ProjectRunner:
    global _runner
    if _runner is None:
        _runner = ProjectRunner()
    return _runner
