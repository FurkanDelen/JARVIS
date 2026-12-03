"""
Claude Code CLI runner — Telegram mesajlarını `claude -p` ile çalıştırır.

- Prompt stdin'den verilir (Windows argüman tırnaklama sorunları olmaz).
- Sohbet devamlılığı: son session_id saklanır, sonraki mesaj `--resume` ile devam eder.
- Tek seferde tek görev; /iptal ile süreç ağacı öldürülür.
- ANTHROPIC_API_KEY / ANTHROPIC_BASE_URL alt sürece geçirilmez: Claude CLI
  kullanıcının kendi `claude` girişini (abonelik) kullanır.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from core.jarvis_paths import JARVIS_ROOT

DEFAULT_TIMEOUT_S = 3600  # 60 dk (video render gibi uzun işler için)
_STATE_FILE = JARVIS_ROOT / "workspace" / "claude_code_session.json"

# Not: claude.cmd uzerinden gectigi icin cmd ozel karakterleri (& | < > ^ % ") KULLANMA.
TELEGRAM_SYSTEM_PROMPT = (
    "Bu gorev kullanicinin Telegram mesajindan geliyor; cevabin Telegram'a gonderilecek. "
    "Kullanici seninle sadece Telegram uzerinden yazisabilir, sonraki mesaji bu sohbetin devami olur. "
    "KURALLAR: 1) Her zaman Turkce cevap ver. "
    "2) Ucretsiz ve yerel araclarla yapilabilecek islerde soru sormadan en makul secimi yap ve isi bitir. "
    "3) Sadece para harcanacaksa, API anahtari gerekiyorsa veya veri silinecekse dur ve kisa bir soru sor; "
    "bu durumda once ucretsiz bir alternatif oner. "
    "4) Son mesajin kisa olsun, en fazla 1500 karakter: ne yaptin, dosyalar nerede, nasil calistirilir. "
    "Uzun tablo ve rapor yazma."
)

_lock = threading.Lock()
_proc: "subprocess.Popen | None" = None
_cancelled = False


def find_claude() -> "str | None":
    for name in ("claude.cmd", "claude.exe", "claude"):
        p = shutil.which(name)
        if p:
            return p
    cand = Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd"
    return str(cand) if cand.exists() else None


# ── Session state ───────────────────────────────────────────
def _load_state() -> dict:
    try:
        return json.loads(_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    try:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_STATE_FILE)
    except Exception:
        pass


def reset_session() -> None:
    st = _load_state()
    st.pop("session_id", None)
    st.pop("cwd", None)
    _save_state(st)


def session_info() -> dict:
    return _load_state()


def is_running() -> bool:
    return _proc is not None and _proc.poll() is None


def cancel() -> bool:
    """Çalışan claude sürecini (ve çocuklarını) öldürür."""
    global _cancelled
    p = _proc
    if p is None or p.poll() is not None:
        return False
    _cancelled = True
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)],
                       capture_output=True, timeout=15)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
    return True


# ── Run ─────────────────────────────────────────────────────
def run(prompt: str, cwd: "str | Path", timeout: int = DEFAULT_TIMEOUT_S) -> dict:
    """
    Döner: {success, text, session_id, cost_usd, duration_s, num_turns, error}
    """
    global _proc, _cancelled
    exe = find_claude()
    if not exe:
        return {"success": False, "text": "", "error":
                "Claude CLI bulunamadı (npm install -g @anthropic-ai/claude-code)."}

    if not _lock.acquire(blocking=False):
        return {"success": False, "text": "", "error": "BUSY"}
    try:
        cwd = str(Path(cwd).resolve())
        Path(cwd).mkdir(parents=True, exist_ok=True)

        state = _load_state()
        args = [exe, "-p", "--output-format", "json",
                "--dangerously-skip-permissions",
                "--append-system-prompt", TELEGRAM_SYSTEM_PROMPT]
        # Aynı klasörde önceki sohbet varsa devam et
        if state.get("session_id") and state.get("cwd") == cwd:
            args += ["--resume", state["session_id"]]

        env = os.environ.copy()
        for k in list(env):
            # Proxy anahtarı ve (varsa) üst Claude oturumundan sızan host değişkenleri
            if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDE_AGENT_SDK_")) \
                    or k in ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_PREVIEW_CLASSIFIER_FLOOR"):
                env.pop(k, None)
        env["PYTHONIOENCODING"] = "utf-8"

        _cancelled = False
        started = datetime.now()
        _proc = subprocess.Popen(
            args, cwd=cwd, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            out, err = _proc.communicate(prompt, timeout=timeout)
        except subprocess.TimeoutExpired:
            cancel()
            out, err = _proc.communicate()
            return {"success": False, "text": "", "error": f"Zaman aşımı ({timeout}s)"}
        rc = _proc.returncode
        duration = (datetime.now() - started).total_seconds()

        if _cancelled:
            return {"success": False, "text": "", "error": "İptal edildi", "duration_s": duration}

        data = None
        for line in reversed((out or "").strip().splitlines()):
            try:
                data = json.loads(line)
                break
            except Exception:
                continue
        if data is None:
            try:
                data = json.loads(out)
            except Exception:
                data = None

        if not isinstance(data, dict):
            msg = (err or out or f"rc={rc}").strip()[-1500:]
            # Resume başarısızsa oturumu sıfırla ki sonraki mesaj temiz başlasın
            if "--resume" in args:
                reset_session()
            return {"success": False, "text": "", "error": msg, "duration_s": duration}

        sid = data.get("session_id")
        if sid:
            state.update({"session_id": sid, "cwd": cwd,
                          "updated_at": datetime.now().isoformat(timespec="seconds")})
            _save_state(state)

        text = data.get("result") or ""
        is_err = bool(data.get("is_error")) or rc != 0
        return {
            "success": not is_err,
            "text": text,
            "session_id": sid,
            "cost_usd": data.get("total_cost_usd"),
            "duration_s": duration,
            "num_turns": data.get("num_turns"),
            "error": (text or (err or "").strip()[-1500:]) if is_err else None,
        }
    finally:
        _proc = None
        _lock.release()
