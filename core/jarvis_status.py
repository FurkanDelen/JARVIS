"""
JARVIS CORE — Status Reader
===========================
/durum Telegram komutu için JARVIS'in mevcut durumunu okur.
Gerçek state dosyalarından okur — tahmin yapmaz.
"""
from __future__ import annotations
import json, re, time
from datetime import datetime
from pathlib import Path
from typing import Optional
from core.jarvis_paths import JARVIS_ROOT
from core.logger import log

_ACTIVE_PROJECT_FILE = JARVIS_ROOT / "workspace" / "drafts" / "active_project.json"
_LOOP_STATE_DIR      = JARVIS_ROOT / "loop_state"
_SDK_STATE_DIR       = _LOOP_STATE_DIR / "sdk_autonomous"

_SECRET_RE = re.compile(
    r"(token|api[_\-]?key|apikey|password|passwd|secret|credential|bearer|"
    r"authorization|chat[_\-]?id)\s*[=:]\s*\S+", re.IGNORECASE)

def _redact(text: str) -> str:
    return _SECRET_RE.sub(r"\1=***", str(text))

def _fmt_duration(seconds: float) -> str:
    s = int(seconds)
    if s < 60:     return f"{s}s"
    if s < 3600:   m,sec=divmod(s,60); return f"{m}dk {sec}s" if sec else f"{m}dk"
    if s < 86400:  h,rem=divmod(s,3600); m=rem//60; return f"{h}sa {m}dk" if m else f"{h}sa"
    d,rem=divmod(s,86400); h=rem//3600; return f"{d}g {h}sa" if h else f"{d}g"

_STATE_EMOJI = {"RUNNING":"🟢","COMPLETED":"✅","FAILED":"❌",
                "PAUSED":"⏸","CANCELLED":"🚫","UNKNOWN":"❓",
                "READY_FOR_USE":"🏆"}

def _state_icon(s: str) -> str:
    return _STATE_EMOJI.get((s or "").upper(), "❓")

_MEANINGFUL_PATTERNS = [
    (r"Running experiment E(\d+)", "🧪 Experiment E{} çalışıyor"),
    (r"Running pytest",             "🧪 pytest çalışıyor"),
    (r"pytest PASS",                "✅ pytest PASS"),
    (r"pytest FAIL",                "❌ pytest FAIL"),
    (r"TF\[(\d+)\]:done",          "✅ Tool T[{}] tamamlandı"),
    (r"T\[(\d+)\]:tool-started",   "🔧 Tool T[{}] başlatıldı"),
    (r"DONE ok=true",               "✅ Görev tamamlandı"),
    (r"DONE ok=false",              "❌ Görev başarısız"),
    (r"EV:run-started",             "🚀 SDK session başlatıldı"),
    (r"TIMEOUT_DONE_WRITTEN",       "⏱ SDK timeout — recovery"),
]

def _parse_last_activity(log_path: Optional[Path]) -> str:
    if not log_path or not log_path.exists():
        return "Bilinmiyor"
    try:
        tail  = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
        lines = [l.strip() for l in tail.splitlines() if l.strip()]
        for line in reversed(lines):
            for pattern, tmpl in _MEANINGFUL_PATTERNS:
                m = re.search(pattern, line, re.IGNORECASE)
                if m:
                    return tmpl.format(*m.groups()) if m.groups() else tmpl
        for line in reversed(lines):
            ts_m = re.match(r"\[(\d{2}:\d{2}:\d{2})\]", line)
            if ts_m:
                rest = line[len(ts_m.group(0)):].strip()[:80]
                return f"{ts_m.group(1)} — {_redact(rest)}"
        return lines[-1][:80] if lines else "Bilinmiyor"
    except Exception:
        return "Log okunamadı"

def _parse_experiments(workspace: Optional[Path]) -> Optional[dict]:
    if not workspace or not workspace.exists():
        return None
    for candidate in [workspace/"experiments"/"results.json", workspace/"results.json"]:
        if candidate.exists():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                exps = data if isinstance(data, list) else data.get("experiments", [])
                if not exps:
                    return None
                done = [e for e in exps if e.get("status") in (None,"done","completed","DONE")]
                best, best_score = None, -1.0
                for e in done:
                    wr = float(e.get("win_rate", e.get("WR", 0)) or 0)
                    pf = float(e.get("profit_factor", e.get("PF", 0)) or 0)
                    if wr + pf * 0.5 > best_score:
                        best_score = wr + pf * 0.5
                        best = e
                return {"total": len(exps), "done": len(done), "best": best}
            except Exception:
                pass
    return None

def _read_active_project() -> Optional[dict]:
    if not _ACTIVE_PROJECT_FILE.exists():
        return None
    try:
        return json.loads(_ACTIVE_PROJECT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None

def _is_stale_sdk_running(d: dict, f: Path) -> bool:
    """
    SDK loop state'in stale olup olmadığını kontrol eder.
    Log dosyası son 20 dakikada güncellenmemişse stale.
    """
    if d.get("status") != "RUNNING":
        return False
    ws_path = d.get("workspace")
    if ws_path:
        log_file = Path(ws_path) / ".jarvis_agent.log"
        if log_file.exists():
            try:
                log_age = time.time() - log_file.stat().st_mtime
                if log_age > _STALE_RUNNING_THRESHOLD_S:
                    return True
            except Exception:
                pass
    # State dosyası da kontrol et
    try:
        mtime_age = time.time() - f.stat().st_mtime
        if mtime_age > _STALE_RUNNING_THRESHOLD_S:
            return True
    except Exception:
        pass
    return False

def _read_sdk_states() -> list:
    if not _SDK_STATE_DIR.exists():
        return []
    out = []
    for f in _SDK_STATE_DIR.glob("sdkloop_*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            # SDK stale RUNNING tespiti
            if _is_stale_sdk_running(d, f):
                d["status"] = "FAILED"
                d["error"] = d.get("error") or "STALE_RUNNING: Node.js agent yanıt vermedi (>20dk)"
                log(action=f"jarvis_status.sdk_stale_running:{d.get('project_id','?')[:24]}",
                    category="GENERAL", risk="LOW", result="WARN")
            d["_file"] = f
            out.append(d)
        except Exception:
            pass
    return sorted(out, key=lambda d: d.get("created_at", 0), reverse=True)

_STALE_RUNNING_THRESHOLD_S = 20 * 60  # 20 dakika güncellenmemiş RUNNING → stale

def _is_stale_running(d: dict, f: Path) -> bool:
    """
    Bir loop state dosyasının gerçekten çalışıp çalışmadığını kontrol eder.
    Dosya son 4 saatten uzun süredir değişmediyse ve status=RUNNING ise → stale.
    """
    if d.get("status") != "RUNNING":
        return False
    try:
        mtime = f.stat().st_mtime
        age_since_mtime = time.time() - mtime
        if age_since_mtime > _STALE_RUNNING_THRESHOLD_S:
            return True
    except Exception:
        pass
    # created_at kontrolü de yap
    created = d.get("created_at", 0)
    if created and (time.time() - created) > _STALE_RUNNING_THRESHOLD_S:
        return True
    return False

def _read_native_states() -> list:
    if not _LOOP_STATE_DIR.exists():
        return []
    out = []
    for f in _LOOP_STATE_DIR.rglob("loop_*.json"):
        if "sdk_autonomous" in str(f):
            continue
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            # Stale RUNNING tespiti: crash sonrası FAILED'a çevir
            if _is_stale_running(d, f):
                d["status"] = "FAILED"
                d["error"] = d.get("error") or "STALE_RUNNING: süreç kesilmiş olabilir"
                log(action=f"jarvis_status.stale_running_detected:{d.get('project_id','?')[:24]}",
                    category="GENERAL", risk="LOW", result="WARN")
            d["_file"] = f
            out.append(d)
        except Exception:
            pass
    return sorted(out, key=lambda d: d.get("created_at", 0), reverse=True)

def _ap_as_status(ap: dict) -> dict:
    """active_project.json'u standart status dict'e çevirir."""
    # request multi-line olabilir; sadece ilk satırı kullan (daha anlamlı başlık)
    raw_req = ap.get("request", "") or ""
    project_name = raw_req.split("\n")[0].strip()[:80]
    if not project_name:
        project_name = ap.get("project_id", "unknown")
    return {
        "has_project": True,
        "project_id":   ap.get("project_id", "unknown"),
        "project_name": project_name,
        "status":       ap.get("state", "UNKNOWN"),
        "engine":       "ProjectRunner",
        "iteration":    ap.get("iteration", 0),
        "timeout_recoveries": 0, "tool_loop_retries": 0,
        "human_intervention": 0, "duration_s": None,
        "last_activity": "Bilinmiyor", "workspace": None,
        "experiments": None, "error": ap.get("last_error"),
        "stage": "Analyzing project",
    }


_CLI_TASK_RESULTS_DIR  = JARVIS_ROOT / "workspace" / "task_results"
_ACTIVE_TASK_FILE      = JARVIS_ROOT / "workspace" / "active_task.json"


def _read_active_task() -> Optional[dict]:
    """Bot tarafından thread başlamadan yazılan aktif görev bilgisini okur.
    Dosya yoksa veya okunamazsa None döner.
    """
    if not _ACTIVE_TASK_FILE.exists():
        return None
    try:
        d = json.loads(_ACTIVE_TASK_FILE.read_text(encoding="utf-8"))
        # Dosya çok eskiyse (2 saatten fazla) stale say — bot muhtemelen çöktü
        mtime_age = time.time() - _ACTIVE_TASK_FILE.stat().st_mtime
        if mtime_age > 2 * 3600:
            return None
        return d
    except Exception:
        return None


def _active_task_as_status(d: dict) -> dict:
    """active_task.json'u standart status dict'e çevirir (RUNNING)."""
    target   = d.get("target_dir", "")
    req_hash = d.get("req_hash", "unknown")
    request  = d.get("request", req_hash)[:80]
    project_name = Path(target).name if target else request[:40]
    started  = d.get("started_at", "")
    # Süre: started_at → şimdi
    dur_s = 0.0
    try:
        from datetime import datetime as _dt
        dur_s = max(0.0, time.time() - _dt.fromisoformat(started).timestamp())
    except Exception:
        pass
    return {
        "has_project":         True,
        "project_id":          req_hash,
        "project_name":        project_name,
        "status":              "RUNNING",
        "engine":              "Cline CLI",
        "iteration":           1,
        "timeout_recoveries":  0,
        "tool_loop_retries":   0,
        "human_intervention":  0,
        "duration_s":          dur_s,
        "last_activity":       f"Başlatıldı: {started}",
        "workspace":           target or None,
        "experiments":         None,
        "error":               None,
        "stage":               "Çalışıyor…",
        "progress_pct":        None,
        "passed_n":            None,
        "failed_n":            None,
        "pytest_rc":           None,
        # Son tamamlanan görev bilgisi yok (henüz çalışıyor)
        "_is_active_running":  True,
    }


def _read_cli_task_results() -> list:
    """CLI runner'ın task_results/ dizininden görev kayıtlarını okur."""
    if not _CLI_TASK_RESULTS_DIR.exists():
        return []
    out = []
    for f in _CLI_TASK_RESULTS_DIR.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            d["_file"] = f
            d["_mtime"] = f.stat().st_mtime
            out.append(d)
        except Exception:
            pass
    return sorted(out, key=lambda x: x.get("_mtime", 0), reverse=True)


def _cli_result_as_status(d: dict) -> dict:
    """CLI task_result dict'ini standart status dict'e çevirir."""
    outcome  = d.get("outcome", "unknown")
    success  = d.get("success", False)
    passed_n = d.get("passed_n", 0)
    failed_n = d.get("failed_n", 0)
    pytest_rc = d.get("pytest_rc", -1)
    dur      = d.get("duration_s", 0.0) or 0.0
    target   = d.get("target_dir", "") or ""
    pid      = d.get("pid", d.get("task_id", "unknown"))
    model    = d.get("model_id", "")

    if outcome == "completed_tests_passed":
        status = "COMPLETED"
        stage  = f"✅ {passed_n} test geçti / {failed_n} başarısız (pytest_rc={pytest_rc})"
    elif outcome == "completed_no_tests":
        status = "COMPLETED"
        stage  = "Tamamlandı — test dosyası bulunamadı"
    elif outcome == "completed_validation_error":
        status = "COMPLETED"
        stage  = "Tamamlandı — test doğrulaması çalışamadı (pytest rc=2)"
    elif outcome == "killed":
        status = "FAILED"
        stage  = f"Timeout ile durduruldu ({dur:.0f}s)"
    elif not success:
        status = "FAILED"
        stage  = outcome or "Başarısız"
    else:
        status = "COMPLETED"
        stage  = outcome

    project_name = Path(target).name if target else pid
    last_activity = f"CLI Cline — {model}" if model else "CLI Cline"

    return {
        "has_project":         True,
        "project_id":          pid,
        "project_name":        project_name,
        "status":              status,
        "engine":              "Cline CLI",
        "iteration":           d.get("iterations", 1) or 1,
        "timeout_recoveries":  0,
        "tool_loop_retries":   0,
        "human_intervention":  0,
        "duration_s":          dur,
        "last_activity":       last_activity,
        "workspace":           target,
        "experiments":         None,
        "error":               None if success else (d.get("outcome") or "unknown"),
        "stage":               stage,
        "progress_pct":        None,
        # Ek CLI alanları
        "passed_n":            passed_n,
        "failed_n":            failed_n,
        "pytest_rc":           pytest_rc,
    }


def get_current_status() -> dict:
    """
    JARVIS mevcut durumunu dict olarak döndürür. Gerçek dosyalardan okur.
    Oncelik sirasi:
    1. PersistentTaskQueue RUNNING gorevi (en yuksek oncelik)
    2. active_task.json — fallback (eski bot surumleri icin)
    3. CLI task_results/ — en son tamamlanan CLI gorevi
    4. Aktif SDK/native RUNNING state
    5. active_project.json terminal state (daha yeniyse)
    6. En son SDK/native loop state
    """
    now = time.time()

    # ── 1. PersistentTaskQueue — aktif gorev (en guvenilir kaynak)
    try:
        from core.task_queue import get_task_queue, TaskStatus
        tq = get_task_queue()
        active_rec = tq.get_active()
        if active_rec:
            target   = active_rec.target_dir or ""
            pname    = Path(target).name if target else active_rec.req_hash[:12]
            dur_s    = active_rec.elapsed_s()
            queued   = tq.queue_length()

            # ── Stale detection ───────────────────────────────────────────
            # RUNNING ama active_task.json yok ve 10+ dakika geçmiş → STALE
            _stale = False
            _stale_reason = ""
            _active_file_exists = _ACTIVE_TASK_FILE.exists()
            if not _active_file_exists and dur_s > 600:
                _stale = True
                _stale_reason = (
                    f"active_task.json yok, {_fmt_duration(dur_s)} önce başlatıldı "
                    f"— Cline süreci çalışmıyor olabilir"
                )
            # target_dir boşsa kesinlikle Cline başlatılmamış
            if not target:
                _stale = True
                _stale_reason = "Hedef dizin boş — Cline hiç başlatılmadı"

            return {
                "has_project":        True,
                "project_id":         active_rec.task_id,
                "project_name":       pname,
                "status":             "STALE" if _stale else "RUNNING",
                "engine":             "Cline CLI",
                "iteration":          1,
                "timeout_recoveries": 0,
                "tool_loop_retries":  0,
                "human_intervention": 0,
                "duration_s":         dur_s,
                "last_activity":      f"Baslatildi: {active_rec.started_at}",
                "workspace":          target or None,
                "experiments":        None,
                "error":              _stale_reason if _stale else None,
                "stage":              f"⚠️ STALE: {_stale_reason}" if _stale else "Calisyor...",
                "progress_pct":       None,
                "passed_n":           None,
                "failed_n":           None,
                "pytest_rc":          None,
                "_is_active_running": not _stale,
                "_is_stale":          _stale,
                "_queue_length":      queued,
                "_task_id":           active_rec.task_id,
                "_req_hash":          active_rec.req_hash,
            }
        # Son tamamlanan ve son basarisiz
        last_ok  = tq.get_last_completed()
        last_err = tq.get_last_failed()
        queued   = tq.queue_length()
        if last_ok or last_err:
            # En yeni olani sec
            def _mtime(rec):
                try:
                    return rec.elapsed_s() if rec else 0
                except Exception:
                    return 0
            use_ok = False
            if last_ok and last_err:
                try:
                    t_ok  = last_ok.ended_at or ""
                    t_err = last_err.ended_at or ""
                    use_ok = t_ok >= t_err
                except Exception:
                    use_ok = True
            elif last_ok:
                use_ok = True
            rec = last_ok if use_ok else last_err
            if rec:
                target   = rec.target_dir or ""
                pname    = Path(target).name if target else rec.req_hash[:12]
                s_map    = {
                    "COMPLETED":   "COMPLETED",
                    "FAILED":      "FAILED",
                    "TIMED_OUT":   "FAILED",
                    "INTERRUPTED": "FAILED",
                    "CANCELLED":   "CANCELLED",
                }
                status = s_map.get(rec.status, rec.status)
                if rec.outcome == "completed_tests_passed":
                    stage = f"Testler: {rec.passed_n} gecti / {rec.failed_n} basarisiz (pytest_rc={rec.pytest_rc})"
                elif rec.outcome == "completed_no_tests":
                    stage = "Tamamlandi — test dosyasi bulunamadi"
                else:
                    stage = rec.outcome or rec.status
                return {
                    "has_project":        True,
                    "project_id":         rec.task_id,
                    "project_name":       pname,
                    "status":             status,
                    "engine":             "Cline CLI",
                    "iteration":          rec.iterations or 1,
                    "timeout_recoveries": 0,
                    "tool_loop_retries":  0,
                    "human_intervention": 0,
                    "duration_s":         rec.duration_s or 0.0,
                    "last_activity":      f"Bitti: {rec.ended_at}",
                    "workspace":          target or None,
                    "experiments":        None,
                    "error":              rec.error or None,
                    "stage":              stage,
                    "progress_pct":       None,
                    "passed_n":           rec.passed_n,
                    "failed_n":           rec.failed_n,
                    "pytest_rc":          rec.pytest_rc,
                    "_is_last_completed": True,
                    "_queue_length":      queued,
                    "_task_id":           rec.task_id,
                }
    except Exception:
        pass   # task_queue kullanilamazsa eski yola devam

    # ── 2. active_task.json: fallback RUNNING gorevi
    active_task = _read_active_task()
    if active_task:
        return _active_task_as_status(active_task)

    # ── 3. CLI task_results — en son tamamlanan gorev (RUNNING degil)
    cli_results = _read_cli_task_results()
    if cli_results:
        latest_cli = cli_results[0]
        cli_mtime  = latest_cli.get("_mtime", 0.0)

        # Eski degilse (30 gun) CLI sonucunu goster
        if (now - cli_mtime) < 30 * 24 * 3600:
            st = _cli_result_as_status(latest_cli)
            st["_is_last_completed"] = True
            return st

    sdk_states    = _read_sdk_states()
    native_states = _read_native_states()
    ap            = _read_active_project()

    # Gerçekten RUNNING olanlar (stale_running detection'dan sonra)
    active_sdk    = next((s for s in sdk_states    if s.get("status") == "RUNNING"), None)
    active_native = next((s for s in native_states if s.get("status") == "RUNNING"), None)

    # active_project.json terminal state mi?
    ap_state = (ap or {}).get("state", "UNKNOWN").upper()
    ap_is_terminal = ap_state in ("COMPLETED", "READY_FOR_USE", "FAILED", "CANCELLED")

    # active_project.json'un son güncelleme zamanı
    ap_mtime = 0.0
    if ap and _ACTIVE_PROJECT_FILE.exists():
        try:
            ap_mtime = _ACTIVE_PROJECT_FILE.stat().st_mtime
        except Exception:
            pass

    # En son loop state'in güncelleme zamanı
    all_loops = sdk_states + native_states
    loop_latest_mtime = 0.0
    for s in all_loops:
        f = s.get("_file")
        if f:
            try:
                loop_latest_mtime = max(loop_latest_mtime,
                                        Path(str(f)).stat().st_mtime)
            except Exception:
                pass

    primary, engine = None, "Unknown"
    if active_sdk:
        primary, engine = active_sdk, "Cline SDK"
    elif active_native:
        primary, engine = active_native, "Native"
    elif ap_is_terminal and ap_mtime >= loop_latest_mtime:
        # active_project.json terminal + daha yeni → onu kullan
        return _ap_as_status(ap)
    elif sdk_states:
        primary, engine = sdk_states[0], "Cline SDK"
    elif native_states:
        primary, engine = native_states[0], "Native"
    elif ap:
        return _ap_as_status(ap)

    if primary is None:
        return {"has_project": False}

    pid       = primary.get("project_id", "unknown")
    status    = primary.get("status", "UNKNOWN")
    iteration = primary.get("iteration", 1)
    created   = primary.get("created_at", now)
    # request multi-line olabilir; sadece ilk satırı al
    _raw_req  = primary.get("request", "") or ""
    request   = _raw_req.split("\n")[0].strip()[:80] or pid[:80]
    ws_path   = primary.get("workspace")
    ws        = Path(ws_path) if ws_path else None
    error     = primary.get("error")
    to_rec    = primary.get("timeout_recoveries", 0)
    tl_rec    = primary.get("tool_loop_retries", 0)

    last_activity = _parse_last_activity(ws / ".jarvis_agent.log" if ws else None)
    experiments   = _parse_experiments(ws)

    req_l = request.lower()
    if   "silver bullet" in req_l or "backtest" in req_l: stage = "Backtest / Optimization"
    elif "optimization"  in req_l or "experiment" in req_l: stage = "Optimization"
    elif "validation"    in req_l or "oos"         in req_l: stage = "OOS Validation"
    elif "baseline"      in req_l:                           stage = "Baseline"
    elif "fix"           in req_l or "bug"          in req_l: stage = "Bug Fix"
    elif "test"          in req_l or "pytest"       in req_l: stage = "Testing"
    elif "create"        in req_l or "build"        in req_l: stage = "Code Generation"
    else:                                                      stage = "Analyzing project"

    lr = primary.get("last_review")
    if isinstance(lr, dict):
        if lr.get("decision") == "FIX":  stage = "Fixing issues"
        elif lr.get("decision") == "PASS": stage = "Validation passed"

    # Duration: terminal state'lerde created→bitiş, running'de created→şimdi
    f_obj = primary.get("_file")
    if f_obj and status in ("FAILED", "COMPLETED", "READY_FOR_USE", "CANCELLED"):
        try:
            duration_s = max(0.0, Path(str(f_obj)).stat().st_mtime - float(created))
        except Exception:
            duration_s = max(0.0, now - float(created))
    else:
        duration_s = max(0.0, now - float(created))

    return {
        "has_project": True,
        "project_id":   pid,
        "project_name": request,
        "status":       status,
        "engine":       engine,
        "iteration":    iteration,
        "timeout_recoveries": to_rec,
        "tool_loop_retries":  tl_rec,
        "human_intervention": 0,
        "duration_s":   duration_s,
        "last_activity": last_activity,
        "workspace":    ws_path,
        "experiments":  experiments,
        "error":        _redact(str(error)) if error else None,
        "stage":        stage,
        "progress_pct": primary.get("progress_pct"),
    }


# ── Progress calculation ───────────────────────────────────────────────────────
# Stage → (min_pct, max_pct) — progress within each stage's range
_STAGE_PROGRESS: dict[str, tuple[int,int]] = {
    "Initialization":        ( 0,  5),
    "Analyzing project":     ( 5, 10),
    "Baseline":              (10, 15),
    "Code Generation":       (10, 30),
    "Bug Fix":               (15, 35),
    "Testing":               (30, 45),
    "Optimization":          (40, 70),
    "Backtest / Optimization":(40, 70),
    "Fixing issues":         (35, 50),
    "Validation passed":     (50, 55),
    "OOS Validation":        (55, 70),
    "Walk-Forward":          (70, 80),
    "Robustness":            (80, 88),
    "Execution Validation":  (88, 94),
    "Regression":            (94, 98),
    "Final Gate":            (98, 99),
}
_COMPLETED_PCT = 100

def _progress_bar(pct: int, width: int = 20) -> str:
    """Produce a simple block progress bar: █████░░░░░ 67%"""
    filled  = round(width * pct / 100)
    empty   = width - filled
    return "█" * filled + "░" * empty

def calculate_progress(st: dict) -> dict:
    """
    Returns {pct: int, bar: str, source: str} from real state data.
    Never invents a percentage — returns pct=None if unknown.
    """
    status = (st.get("status") or "UNKNOWN").upper()

    # COMPLETED / READY_FOR_USE → always 100%
    if status in ("COMPLETED", "READY_FOR_USE"):
        return {"pct": 100, "bar": _progress_bar(100), "source": f"status={status}"}

    # FAILED / CANCELLED / INCOMPLETE → no percentage (don't show fake progress)
    if status in ("FAILED", "CANCELLED", "INCOMPLETE"):
        return {"pct": None, "bar": "", "source": f"status={status}"}

    # No project → no progress
    if not st.get("has_project"):
        return {"pct": None, "bar": "", "source": "no_project"}

    # Use explicitly persisted progress if available
    if st.get("progress_pct") is not None:
        pct = int(st["progress_pct"])
        return {"pct": pct, "bar": _progress_bar(pct), "source": "persisted"}

    stage = st.get("stage") or "Analyzing project"
    exps  = st.get("experiments")

    # Look up stage range
    range_ = _STAGE_PROGRESS.get(stage)
    if range_ is None:
        # Unknown stage — do not invent
        return {"pct": None, "bar": "", "source": "unknown_stage"}

    lo, hi = range_

    # For optimization stages, refine using experiment progress
    if stage in ("Optimization", "Backtest / Optimization") and exps:
        total = exps.get("total") or 0
        done  = exps.get("done")  or 0
        if total > 0:
            exp_frac = done / total          # 0.0 – 1.0 within optimization stage
            pct = lo + round((hi - lo) * exp_frac)
            return {"pct": pct, "bar": _progress_bar(pct),
                    "source": f"experiments {done}/{total}"}

    # Mid-point of stage range as best estimate
    pct = (lo + hi) // 2
    return {"pct": pct, "bar": _progress_bar(pct), "source": f"stage:{stage}"}


def format_durum_message(st: dict) -> str:
    """get_current_status() sonucunu Telegram HTML mesajına çevirir."""
    if not st.get("has_project"):
        return ("🤖 <b>JARVIS DURUM</b>\n\n"
                "Şu anda aktif proje yok.\n\n"
                "Yeni proje başlatmak için /project start kullanın.")

    status    = (st.get("status") or "UNKNOWN").upper()
    icon      = _state_icon(status)
    pid       = st.get("project_id", "unknown")
    name      = _redact(st.get("project_name", pid))[:60]
    engine    = st.get("engine", "?")
    iteration = st.get("iteration", 0)
    dur_s     = st.get("duration_s")
    activity  = _redact(st.get("last_activity", "Bilinmiyor"))
    stage     = st.get("stage", "Analyzing project")
    to_rec    = st.get("timeout_recoveries", 0)
    tl_rec    = st.get("tool_loop_retries", 0)
    human     = st.get("human_intervention", 0)
    error     = st.get("error")
    exps      = st.get("experiments")
    dur_str   = _fmt_duration(dur_s) if dur_s else "?"

    # Progress
    prog = calculate_progress(st)
    pct  = prog.get("pct")
    bar  = prog.get("bar", "")

    # Türkçe durum etiketleri
    _STATUS_TR = {
        "RUNNING":      "ÇALIŞIYOR",
        "STALE":        "TAKILDI (STALE)",
        "COMPLETED":    "TAMAMLANDI",
        "READY_FOR_USE":"KULLANIMA HAZIR",
        "FAILED":       "BAŞARISIZ",
        "PAUSED":       "DURAKLATILDI",
        "CANCELLED":    "İPTAL EDİLDİ",
        "IDLE":         "BEKLEMEDE",
        "UNKNOWN":      "BİLİNMİYOR",
    }
    status_tr = _STATUS_TR.get(status, status)

    # Aktif RUNNING mu, STALE mi, son tamamlanan mı?
    is_active_running  = st.get("_is_active_running", False)
    is_stale           = st.get("_is_stale", False)
    is_last_completed  = st.get("_is_last_completed", False)

    header_label = ""
    if is_stale:
        header_label = "⚠️ <b>TAKILMIŞ GÖREV (STALE)</b>"
    elif is_active_running:
        header_label = "🟢 <b>AKTİF GÖREV</b>"
    elif is_last_completed:
        header_label = "📋 <b>Son Tamamlanan Görev</b>"

    lines = [f"{icon} <b>JARVIS DURUM</b>"]
    if header_label:
        lines += ["", header_label]
    lines += ["",
             f"📁 <b>Proje:</b> {name}",
             f"🆔 <code>{pid[:24]}</code>", "",
             f"{icon} <b>Durum:</b> {status_tr}", ""]

    # Progress block
    if pct is not None:
        if status in ("COMPLETED", "READY_FOR_USE"):
            lines += [f"📊 <b>İlerleme:</b> 100% ✅"]
        elif status == "FAILED":
            lines += [f"📊 <b>Son ilerleme:</b> {pct}%"]
        elif status == "PAUSED":
            lines += [f"⏸ <b>İlerleme:</b> {pct}%"]
        elif status == "CANCELLED":
            lines += [f"⛔ <b>İlerleme:</b> {pct}%"]
        else:
            lines += [f"📊 <b>İlerleme:</b> {pct}%"]
        if bar:
            lines.append(f"<code>{bar}</code>")
        lines.append("")
    else:
        lines += [f"📊 <b>İlerleme:</b> BİLİNMİYOR", ""]

    lines += [f"🔄 <b>İterasyon:</b> {iteration}",
              f"🎯 <b>Aşama:</b> {stage}",
              f"🧠 <b>Motor:</b> {engine}",
              f"⏱ <b>Süre:</b> {dur_str}"]

    if to_rec > 0: lines.append(f"♻️ <b>Timeout Kurtarma:</b> {to_rec}")
    if tl_rec > 0: lines.append(f"🔁 <b>Tool Loop Kurtarma:</b> {tl_rec}")
    lines += ["", f"👤 <b>İnsan müdahalesi:</b> {human}", ""]

    if exps:
        total = exps.get("total", 0)
        done  = exps.get("done",  0)
        best  = exps.get("best")
        lines.append(f"🧪 <b>Experiments:</b> {done}/{total}")
        if best:
            bid = best.get("id", best.get("name", "?"))
            bwr = best.get("win_rate",      best.get("WR",  "?"))
            bpf = best.get("profit_factor", best.get("PF",  "?"))
            bdd = best.get("max_dd",        best.get("MaxDD", best.get("max_drawdown","?")))
            bnp = best.get("net_profit",    best.get("NetProfit","?"))
            lines += ["", f"🏆 <b>Best:</b> {bid}"]
            if bwr != "?": lines.append(f"📈 WR: {bwr}%")
            if bpf != "?": lines.append(f"💰 PF: {bpf}")
            if bdd != "?": lines.append(f"📉 MaxDD: {bdd}")
            if bnp != "?": lines.append(f"💵 Net: {bnp}")
        lines.append("")

    lines += [f"🔧 <b>Son aktivite:</b>", f"  {activity}", ""]

    # CLI test sonuçları (varsa)
    passed_n  = st.get("passed_n")
    failed_n  = st.get("failed_n")
    pytest_rc = st.get("pytest_rc")
    if passed_n is not None and pytest_rc is not None and pytest_rc >= 0:
        if pytest_rc == 0 and passed_n > 0:
            lines += [f"🧪 <b>Test sonucu:</b> ✅ {passed_n} geçti / {failed_n} başarısız (pytest_rc={pytest_rc})", ""]
        elif pytest_rc == 1:
            lines += [f"🧪 <b>Test sonucu:</b> ❌ {passed_n} geçti / {failed_n} başarısız (pytest_rc={pytest_rc})", ""]
        elif pytest_rc == 2:
            lines += [f"🧪 <b>Test sonucu:</b> ⚠️ Collection/import hatası (pytest_rc=2)", ""]

    if status == "FAILED" and error:
        lines += [f"💥 <b>Hata:</b> {error[:200]}", ""]

    # Kuyruk uzunluğu (PersistentTaskQueue'dan)
    queue_len = st.get("_queue_length")
    if queue_len is not None and queue_len > 0:
        lines += [f"📥 <b>Kuyruk:</b> {queue_len} görev bekliyor", ""]

    ts = datetime.now().strftime("%H:%M:%S")
    lines.append(f"<i>Güncellendi: {ts}</i>")
    return "\n".join(lines)


def send_durum(send_fn) -> bool:
    """Durumu okur ve send_fn(text: str) -> bool ile gönderir."""
    try:
        st  = get_current_status()
        msg = format_durum_message(st)
        log(action="jarvis_status.durum_requested", category="GENERAL", risk="LOW", result="OK")
        return send_fn(msg)
    except Exception as exc:
        log(action=f"jarvis_status.durum_error:{exc}", category="GENERAL", risk="LOW", result="WARN")
        try:
            return send_fn("⚠️ JARVIS durum okunamadı.")
        except Exception:
            return False

