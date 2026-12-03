"""
JARVIS Telegram Bot Daemon
===========================
Long-running daemon process. Independent of JARVIS project runner.
- Long-polling for /durum, /status, /help, /start commands
- Processes pending notification queue (exactly-once delivery)
- Crash recovery with exponential backoff
- Health state persistence (no secrets stored)
- Graceful shutdown on Ctrl+C

Usage:
    python jarvis_telegram_bot.py

Env vars (required):
    JARVIS_TELEGRAM_BOT_TOKEN   — Bot API token
    JARVIS_TELEGRAM_CHAT_ID     — Authorized chat ID

To run as background daemon on Windows, use jarvis_telegram_start.bat
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from core.jarvis_paths import JARVIS_ROOT

# ── Config — env var'lar yoksa Windows registry'den oku
def _read_env_with_registry_fallback(key: str) -> str:
    """Env var'i once os.environ'dan, sonra Windows HKCU Environment'dan okur."""
    val = os.environ.get(key, "").strip()
    if val:
        return val
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val2, _ = winreg.QueryValueEx(k, key)
            return str(val2).strip()
    except Exception:
        pass
    return ""

_TOKEN         = _read_env_with_registry_fallback("JARVIS_TELEGRAM_BOT_TOKEN")
_CHAT_ID       = _read_env_with_registry_fallback("JARVIS_TELEGRAM_CHAT_ID")
_API_TIMEOUT   = 10
_POLL_TIMEOUT  = 0   # 0 = short-poll (anında dönür, Windows SSL hang'i önler)
_QUEUE_POLL_S  = 5
_HEALTH_FILE   = JARVIS_ROOT / "workspace" / "drafts" / "telegram_daemon_state.json"
_BACKOFF_STEPS = [2, 5, 15, 30, 60]

# ── Graceful shutdown
_RUNNING = True
def _shutdown(signum=None, frame=None):
    global _RUNNING
    _RUNNING = False
    print("\n[BOT] Telegram daemon stopping...")
signal.signal(signal.SIGINT,  _shutdown)
signal.signal(signal.SIGTERM, _shutdown)

# ── Health state
def _update_health(status: str, error: str = "", inc_restart: bool = False) -> None:
    try:
        _HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
        existing = {}
        if _HEALTH_FILE.exists():
            try: existing = json.loads(_HEALTH_FILE.read_text(encoding="utf-8"))
            except Exception: pass
        rc = existing.get("restart_count", 0)
        if inc_restart: rc += 1
        now = datetime.now().isoformat()
        data = {
            "status": status, "pid": os.getpid(),
            "started_at": existing.get("started_at", now),
            "last_poll_at": now if status == "POLLING" else existing.get("last_poll_at", ""),
            "last_successful_poll": now if status == "POLLING" else existing.get("last_successful_poll", ""),
            "last_error": error[:200] if error else "",
            "restart_count": rc,
        }
        tmp = _HEALTH_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_HEALTH_FILE)
    except Exception: pass

def _read_health() -> dict:
    try:
        if _HEALTH_FILE.exists():
            return json.loads(_HEALTH_FILE.read_text(encoding="utf-8"))
    except Exception: pass
    return {}

# ── Telegram API
# http.client / urllib Windows'ta SSL read() bloke oluyor.
# requests library (urllib3 backend) güvenilir timeout sağlıyor.
try:
    import requests as _requests
    _REQUESTS_SESSION = _requests.Session()
    _USE_REQUESTS = True
except ImportError:
    _USE_REQUESTS = False

def _api(method: str, _socket_timeout: float = None, **kwargs) -> dict:
    url          = f"https://api.telegram.org/bot{_TOKEN}/{method}"
    sock_timeout = _socket_timeout if _socket_timeout is not None else (_API_TIMEOUT + _POLL_TIMEOUT)
    connect_t    = min(5, sock_timeout)

    if _USE_REQUESTS:
        # Fresh session per call — Session reuse causes SSL read() hang on Windows
        with _requests.Session() as _sess:
            resp = _sess.post(
                url,
                json=kwargs,
                timeout=(connect_t, sock_timeout),
            )
        if resp.status_code >= 400:
            raise urllib.error.HTTPError(url, resp.status_code,
                                         resp.text[:200], {}, None)
        return resp.json()
    else:
        # Fallback: http.client (Windows'ta timeout çalışmayabilir)
        import http.client as _http
        conn = _http.HTTPSConnection("api.telegram.org", timeout=sock_timeout)
        try:
            body = json.dumps(kwargs).encode("utf-8")
            conn.request("POST", f"/bot{_TOKEN}/{method}",
                         body=body,
                         headers={"Content-Type": "application/json"})
            resp2  = conn.getresponse()
            raw    = resp2.read()
            result = json.loads(raw.decode("utf-8"))
            if not result.get("ok") and resp2.status >= 400:
                raise urllib.error.HTTPError(url, resp2.status,
                                             result.get("description", ""),
                                             {}, None)
            return result
        finally:
            conn.close()

def _strip_html(text: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", text)

def _send(chat_id: str, text: str) -> "int | None":
    try:
        res = _api("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML")
        if res.get("ok"):
            return res.get("result", {}).get("message_id")
    except urllib.error.HTTPError as e:
        try:
            res2 = _api("sendMessage", chat_id=chat_id, text=_strip_html(text)[:4000])
            if res2.get("ok"): return res2.get("result", {}).get("message_id")
        except Exception: pass
        print(f"[BOT] sendMessage HTTP {e.code}")
    except Exception as exc:
        print(f"[BOT] sendMessage error: {type(exc).__name__}")
    return None

def _poll_worker(token: str, offset: int, poll_timeout: int, api_timeout: int, q) -> None:
    """Subprocess worker — getUpdates yapıp sonucu queue'ya yazar."""
    try:
        import requests as _req
        resp = _req.post(
            f"https://api.telegram.org/bot{token}/getUpdates",
            json={"timeout": poll_timeout,
                  "allowed_updates": ["message"],
                  "offset": offset},
            timeout=(api_timeout, poll_timeout + api_timeout),
            headers={"Connection": "close"},
        )
        if resp.status_code < 400:
            q.put(("ok", resp.json().get("result", [])))
        else:
            q.put(("err", f"HTTP {resp.status_code}"))
    except Exception as exc:
        q.put(("err", f"{type(exc).__name__}: {str(exc)[:80]}"))


def _get_updates(offset: int) -> list:
    """
    getUpdates via multiprocessing — completely fresh TCP/SSL stack per call.
    Avoids Windows SSL read() hang that affects urllib, http.client and requests.
    """
    import multiprocessing as _mp
    ctx = _mp.get_context("spawn")
    q   = ctx.Queue()
    p   = ctx.Process(target=_poll_worker,
                      args=(_TOKEN, offset, _POLL_TIMEOUT, _API_TIMEOUT, q),
                      daemon=True)
    p.start()
    deadline = _POLL_TIMEOUT + _API_TIMEOUT + 5
    p.join(timeout=deadline)

    if p.is_alive():
        p.terminate()
        p.join(timeout=3)
        _log(f"[BOT] getUpdates worker timeout ({deadline}s)")
        return []

    try:
        status, payload = q.get_nowait()
        if status == "ok":
            return payload
        else:
            _log(f"[BOT] getUpdates worker error: {payload}")
            return []
    except Exception:
        return []

def _is_authorized(chat_id: str) -> bool:
    if not _CHAT_ID: return True
    return str(chat_id) == str(_CHAT_ID)

# ── Active mission tracker (duplicate protection)
import threading as _threading
_active_mission_lock = _threading.Lock()
_active_mission_id:   "str | None" = None   # project_id of running mission
_active_mission_loop: "object | None" = None  # ClineSDKAutonomousLoop instance

def _parse_target_dir(request: str):
    """Mesajdan --dir <yol> veya proje:<yol> hedef dizini parse et.
    Güvenlik: path traversal ve disk kökü engeli.
    Döner: (temizlenmiş_request, target_path_or_None)
    """
    import re as _re
    from pathlib import Path as _Path
    target = None
    # Format 1: --dir C:\path\to\project
    m = _re.search(r'--dir\s+([^\s"\']+|"[^"]+"|\'[^\']+\')', request)
    if m:
        raw = m.group(1).strip('"\'')
        request = request[:m.start()].strip() + " " + request[m.end():].strip()
        request = request.strip()
        target = raw
    # Format 2: proje: C:\path veya project: C:\path
    if not target:
        m2 = _re.search(r'(?:proje|project)\s*:\s*([^\s"\']+|"[^"]+"|\'[^\']+\')',
                        request, _re.IGNORECASE)
        if m2:
            raw = m2.group(1).strip('"\'')
            request = request[:m2.start()].strip() + " " + request[m2.end():].strip()
            request = request.strip()
            target = raw
    # Format 3: "Hedef klasör: C:\\path" veya "Hedef dizin: C:\\path"
    if not target:
        m3 = _re.search(r'[Hh]edef\s+(?:klas[öo]r|dizin)\s*:\s*([^\n"\']+)',
                        request, _re.IGNORECASE)
        if m3:
            raw = m3.group(1).strip().strip('"\'')
            request = request[:m3.start()].strip() + " " + request[m3.end():].strip()
            request = request.strip()
            target = raw
    if target:
        try:
            p = _Path(target).resolve()
            # Güvenlik: sadece var olan dizinlere izin ver
            if p.exists() and p.is_dir():
                return request, p
            # Ebeveyn varsa oluşturulabilir
            if p.parent.exists():
                return request, p
        except Exception:
            pass
    return request, None



def _build_context_prompt(target_dir: str, user_prompt: str) -> str:
    """
    Hedef dizindeki dosyaları tarayarak kullanıcı promptuna bağlam ekler.
    Cline her görevi sıfırdan başlatır — bu fonksiyon 'hafıza' sağlar.
    """
    import os
    from pathlib import Path
    try:
        tgt = Path(target_dir)
        if not tgt.exists():
            return user_prompt
        
        # Dosyaları tara (max 20 dosya, .py .js .ts .json .md .txt)
        exts = {'.py', '.js', '.ts', '.json', '.md', '.txt', '.html', '.css', '.env'}
        files = []
        for f in sorted(tgt.rglob('*')):
            if f.is_file() and f.suffix in exts and '.git' not in f.parts:
                files.append(f)
            if len(files) >= 20:
                break
        
        if not files:
            return user_prompt
        
        # Dosya listesi ve kisa icerik ozeti
        context_lines = [
            f"## Mevcut Proje Durumu ({target_dir})",
            f"Bu dizinde {len(files)} dosya var:",
        ]
        
        for f in files:
            rel = f.relative_to(tgt)
            size = f.stat().st_size
            context_lines.append(f"- {rel} ({size} byte)")
        
        # Son degistirilen 3 dosyanin ilk 30 satirini ekle
        recent = sorted(files, key=lambda x: x.stat().st_mtime, reverse=True)[:3]
        if recent:
            context_lines.append("\n## Son Değiştirilen Dosyalar:")
            for f in recent:
                rel = f.relative_to(tgt)
                try:
                    lines = f.read_text(encoding='utf-8', errors='replace').splitlines()[:30]
                    preview = '\n'.join(lines)
                    context_lines.append(f"\n### {rel}:\n```\n{preview}\n```")
                except Exception:
                    pass
        
        context_lines.append(f"\n## Görev:\n{user_prompt}")
        return '\n'.join(context_lines)
    except Exception:
        return user_prompt

def _start_mission_thread(chat_id: str, request: str) -> None:
    """Gorevi arka planda baslatir. Bot main loop'unu bloke etmez."""
    import hashlib, time as _time
    from pathlib import Path as _Path

    global _active_mission_id, _active_mission_loop

    # Hedef dizin parse et
    clean_request, target_dir = _parse_target_dir(request)
    if clean_request:
        request = clean_request

    req_hash = hashlib.sha1(request.encode()).hexdigest()[:12]

    # enqueue oncesi resolve_run_dir ile gercek dizini belirle (varsayilan dahil)
    from core.project_workspace import resolve_run_dir as _resolve_run_dir
    _resolved_dir, _dir_source = _resolve_run_dir(target_dir, req_hash)
    if _resolved_dir is not None:
        target_dir = _resolved_dir

    # ── PersistentTaskQueue entegrasyonu ──────────────────────────────────────
    try:
        from core.task_queue import get_task_queue, TaskStatus
        tq = get_task_queue()
        rec = tq.enqueue(
            req_hash   = req_hash,
            prompt     = request,
            target_dir = str(target_dir) if target_dir else "",
            chat_id    = chat_id,
        )
        if rec is None:
            # Duplicate — ayni req_hash + target_dir cifti zaten QUEUED/RUNNING
            _send(chat_id,
                  "⚠️ <b>Bu görev zaten çalışıyor veya kuyrukta.</b>\n\n"
                  "Mevcut görevin durumunu görmek için /durum yazın.")
            return
    except ValueError as _tq_val:
        # Bos target_dir veya gecersiz parametre — kullaniciya acik mesaj
        _send(chat_id,
              "❌ <b>Görev başlatılamadı:</b>\n\n"
              f"{_tq_val}\n\n"
              "Örnek: <code>hesap makinesi yaz --dir C:\\projeler\\my_app</code>")
        return
    except Exception as _tq_exc:
        print(f"[BOT] task_queue.enqueue skip: {_tq_exc}")
        rec = None

    with _active_mission_lock:
        if _active_mission_id is not None:
            # Eski mekanizma: kuyruğa alindi mesaji gonder
            if rec:
                _send(chat_id,
                      "📥 <b>Görev kuyruğa alındı.</b>\n\n"
                      "Çalışan görev bitince otomatik başlayacak.\n"
                      "/durum ile takip edebilirsiniz.")
            else:
                _send(chat_id,
                      "⚠️ <b>Zaten bir görev çalışıyor.</b>\n\n"
                      "Mevcut görevin durumunu görmek için /durum yazın.\n"
                      "İptal etmek için /iptal yazın.")
            return
        # Thread başlamadan önce aktif görev state'ini kaydet
        # Bu sayede /durum hemen RUNNING gösterir, eski task_results'a düşmez
        _active_mission_id = req_hash

    # active_task.json'u thread başlamadan yaz — /durum için gerçek zamanlı kaynak
    import time as _time_bot, json as _json_bot
    from core.jarvis_paths import JARVIS_ROOT as _JR
    _active_task_file = _JR / "workspace" / "active_task.json"
    try:
        _active_task_file.parent.mkdir(parents=True, exist_ok=True)
        _active_task_file.write_text(_json_bot.dumps({
            "req_hash":   req_hash,
            "request":    request[:200],
            "target_dir": str(target_dir) if target_dir else "",
            "started_at": _time_bot.strftime("%Y-%m-%dT%H:%M:%S"),
            "status":     "RUNNING",
        }, ensure_ascii=False), encoding="utf-8")
    except Exception as _e:
        print(f"[BOT] active_task.json yazılamadı: {_e}")

    dir_info = f"\n📂 <b>Hedef dizin:</b> {target_dir}" if target_dir else ""
    _send(chat_id,
          "🚀 <b>JARVIS Görevi Başlatıyor</b>\n\n"
          f"📋 <b>İstek:</b> {request[:150]}"
          f"{dir_info}\n\n"
          "⏳ Planlama ve uygulama başladı. İlerlemeyi görmek için /durum yazın.\n"
          "Görev tamamlandığında otomatik bildirim alacaksınız.")

    def _run():
        global _active_mission_id, _active_mission_loop
        # PersistentTaskQueue: QUEUED → RUNNING
        _tq_task_id = None
        try:
            from core.task_queue import get_task_queue, TaskStatus
            _tq = get_task_queue()
            _tq_rec = _tq.start_next()
            if _tq_rec:
                _tq_task_id = _tq_rec.task_id
        except Exception as _tq_e:
            print(f"[BOT] task_queue.start_next skip: {_tq_e}")

        def _tq_finish(status, **kw):
            if _tq_task_id:
                try:
                    from core.task_queue import get_task_queue
                    get_task_queue().finish(_tq_task_id, status, **kw)
                except Exception as _e:
                    print(f"[BOT] task_queue.finish skip: {_e}")

        try:
            import uuid as _uuid
            from core.cline_cli_runner import ClineCLIRunner
            from core.jarvis_paths import JARVIS_ROOT

            runner = ClineCLIRunner(timeout_s=1200)

            with _active_mission_lock:
                # req_hash zaten set edildi (thread oncesi), runner'i ekle
                _active_mission_loop = runner

            from core.project_workspace import resolve_run_dir
            run_path, run_dir_source = resolve_run_dir(target_dir, req_hash)

            if run_path is None:
                with _active_mission_lock:
                    _active_mission_id = None
                    _active_mission_loop = None
                try:
                    _active_task_file.unlink(missing_ok=True)
                except Exception:
                    pass
                # Görev FAILED olarak kaydet — RUNNING'de bırakma
                _tq_finish("FAILED",
                           error="Hedef dizin belirtilmedi; Cline başlatılmadı",
                           outcome="failed_no_target_dir",
                           exit_code=-1)
                _send(chat_id,
                      "⚠️ <b>Hedef dizin belirtilmedi</b>\n\n"
                      "Görev başlatmak için hedef dizini belirtin:\n\n"
                      "• <code>görev açıklaması --dir C:\\proje\\yolu</code>\n"
                      "• <code>Proje: C:\\proje\\yolu — görev açıklaması</code>\n\n"
                      "Veya varsayılan proje dizinini yapılandırın:\n"
                      "<code>/setproject C:\\Users\\kullanici\\projeler\\my_app</code>")
                return

            run_dir = str(run_path)
            if run_dir_source == "explicit":
                _Path(run_dir).mkdir(parents=True, exist_ok=True)

            # Her çalıştırma benzersiz pid — aynı metin iki kez gönderilince
            # duplicate prevention yanlışlıkla ikinci bildirimi engellemez.
            # req_hash yalnızca görev yinelemesini (aynı anda çift başlatma) engeller.
            pid = req_hash + "_" + _uuid.uuid4().hex[:8]

            # Proje hafizasi: hedef dizindeki dosyalari prompt'a ekle
            enriched_prompt = _build_context_prompt(run_dir, request)
            cli_result = runner.run(
                task_id    = req_hash,
                target_dir = run_dir,
                prompt     = enriched_prompt,
            )

            with _active_mission_lock:
                _active_mission_id = None
                _active_mission_loop = None

            # Görev bitti — active_task.json'u temizle
            try:
                _active_task_file.unlink(missing_ok=True)
            except Exception as _ate:
                print(f"[BOT] active_task.json silinemedi: {_ate}")

            success = cli_result.success
            reason  = cli_result.outcome
            dur_s   = cli_result.duration_s
            rc_cli  = cli_result.exit_code
            prc     = cli_result.pytest_rc
            # Proje adı: hedef dizinin adı, talimat metni değil
            project_name = _Path(run_dir).name or _Path(cli_result.target_dir).name or pid
            # Süre: gerçek ölçüm; sıfırsa bilinmiyor demektir
            duration_str = f"{dur_s:.0f}s" if dur_s > 0 else "-"

            if success:
                from core.telegram_notifier import send_completion
                extra_lines = []
                p       = cli_result.passed_n
                f_n     = cli_result.failed_n
                outcome = cli_result.outcome

                # ── Test sonucu (outcome'a göre; rc etiketleri ayrı) ─────────
                if outcome == "completed_tests_passed":
                    extra_lines.append(
                        f"✅ Testler: {p} geçti / {f_n} başarısız"
                        f" (pytest_rc={prc} | cli_exit={rc_cli})"
                    )
                elif outcome == "completed_no_tests":
                    extra_lines.append("ℹ️ Görev tamamlandı — test dosyası bulunamadı")
                elif outcome == "completed_validation_error":
                    extra_lines.append(
                        "⚠️ Görev tamamlandı — test doğrulaması çalışamadı\n"
                        "   (pytest_rc=2: collection/import hatası; "
                        "testler manuel kontrol gerektirir)"
                    )
                else:
                    if p > 0 or f_n > 0:
                        extra_lines.append(
                            f"✅ Testler: {p} geçti / {f_n} başarısız"
                            f" (pytest_rc={prc} | cli_exit={rc_cli})"
                        )
                    else:
                        extra_lines.append("ℹ️ Görev tamamlandı — test bilgisi yok")

                # ── Hedef dizin ──────────────────────────────────────────────
                extra_lines.append(f"🎯 Hedef: {cli_result.target_dir}")

                extra_info = "\n".join(extra_lines)

                # ── Cline raporu — ayrı parametre olarak gönderilir ──────────
                # Ham JSON, araç çıktıları ve token bilgisi dahil edilmez.
                # Uzun raporlar sayfalanarak gönderilir.
                # Boşsa cline_report="" geçilir — sahte içerik eklenmez.
                cline_report = cli_result.say_summary.strip()

                send_completion(
                    project_id   = pid,
                    project_name = project_name,
                    duration     = duration_str,
                    # Gerçek iterasyon sayısı (run_result.iterations); 0 ise 1 göster
                    iterations   = cli_result.iterations or 1,
                    extra_info   = extra_info,
                    cline_report = cline_report,
                )
                try:
                    _write_task_result(
                        pid=pid, req_hash=req_hash,
                        cli_result=cli_result, cline_report=cline_report,
                    )
                except Exception as _wtr_exc:
                    print(f"[BOT] _write_task_result skip: {type(_wtr_exc).__name__}: {_wtr_exc}")
                # TaskQueue: COMPLETED
                _tq_finish(
                    "COMPLETED",
                    outcome    = cli_result.outcome,
                    exit_code  = cli_result.exit_code,
                    pytest_rc  = cli_result.pytest_rc,
                    passed_n   = cli_result.passed_n,
                    failed_n   = cli_result.failed_n,
                    duration_s = cli_result.duration_s,
                    iterations = cli_result.iterations or 1,
                    cline_session_id = getattr(cli_result, "cline_session_id", ""),
                    say_summary_len  = len(getattr(cli_result, "say_summary", "") or ""),
                )
            else:
                from core.telegram_notifier import send_failure
                error_detail = cli_result.error or reason or "Bilinmeyen hata"
                if rc_cli != 0 or prc not in (-1, 0):
                    error_detail = (
                        f"{error_detail} | "
                        f"cli_exit={rc_cli} pytest_rc={prc} "
                        f"{cli_result.passed_n}p/{cli_result.failed_n}f"
                    )
                tail = cli_result.stdout_tail[-300:].strip()
                if tail:
                    error_detail = f"{error_detail}\n---\n{tail}"
                send_failure(
                    project_id   = pid,
                    project_name = project_name,
                    error        = error_detail[:600],
                    iteration    = 1,
                )
                try:
                    _write_task_result(
                        pid=pid, req_hash=req_hash,
                        cli_result=cli_result, cline_report='',
                    )
                except Exception as _wtr_exc:
                    print(f"[BOT] _write_task_result skip: {type(_wtr_exc).__name__}: {_wtr_exc}")
                # TaskQueue: FAILED
                _tq_finish(
                    "FAILED",
                    outcome    = cli_result.outcome,
                    exit_code  = cli_result.exit_code,
                    pytest_rc  = cli_result.pytest_rc,
                    passed_n   = cli_result.passed_n,
                    failed_n   = cli_result.failed_n,
                    duration_s = cli_result.duration_s,
                    error      = (cli_result.error or reason or "")[:400],
                )
        except Exception as exc:
            _tq_finish("FAILED", error=f"{type(exc).__name__}: {str(exc)[:300]}")
            with _active_mission_lock:
                _active_mission_id = None
                _active_mission_loop = None
            try:
                _active_task_file.unlink(missing_ok=True)
            except Exception:
                pass
            print(f"[BOT] Mission thread error: {type(exc).__name__}: {exc}")
            _send(chat_id,
                  f"❌ <b>Görev başlatılamadı</b>\n\n"
                  f"Hata: {type(exc).__name__}: {str(exc)[:200]}")

    t = _threading.Thread(target=_run, daemon=True, name=f"mission_{req_hash}")
    t.start()


def _handle_iptal(chat_id: str) -> None:
    """/iptal — çalışan görevi iptal et."""
    global _active_mission_id, _active_mission_loop
    try:
        from core import claude_code_runner as _ccr
        if _ccr.cancel():
            _send(chat_id, "🛑 Claude görevi durduruldu.")
            return
    except Exception:
        pass
    with _active_mission_lock:
        mid  = _active_mission_id
        loop = _active_mission_loop
    if mid is None or loop is None:
        _send(chat_id, "ℹ️ Şu an çalışan bir görev yok.")
        return
    try:
        loop.cancel(mid)
        _send(chat_id,
              f"🛑 <b>Görev iptal ediliyor</b>\n\n"
              f"Görev ID: <code>{mid}</code>\n"
              "İptal işlemi gönderildi. Mevcut adım tamamlandıktan sonra duracak.")
    except Exception as exc:
        _send(chat_id, f"⚠️ İptal isteği gönderilemedi: {str(exc)[:200]}")

# ── Command handlers
def _handle_durum(chat_id: str) -> None:
    from core.jarvis_status import format_durum_message, get_current_status
    try:
        st  = get_current_status()
        msg = format_durum_message(st)
        h   = _read_health()
        t_status  = "🟢 ONLINE" if h.get("status") == "POLLING" else "🔴 UNKNOWN"
        last_poll = h.get("last_poll_at", "?")[:19].replace("T", " ")
        msg += f"\n\n📡 Telegram: {t_status}\n🕐 Son poll: {last_poll}"
    except Exception as exc:
        msg = f"⚠️ Durum okunamadı: {str(exc)[:200]}"
    _send(chat_id, msg)

def _handle_help(chat_id: str) -> None:
    _send(chat_id, (
        "🤖 <b>JARVIS Bot Komutları</b>\n\n"
        "/durum        — Mevcut görev durumu ve ilerleme\n"
        "/status       — /durum ile aynı\n"
        "/iptal        — Çalışan görevi iptal et\n"
        "/cancel       — /iptal ile aynı\n"
        "/showproject  — Varsayılan proje dizinini göster\n"
        "/setproject   — Varsayılan proje dizinini ayarla\n"
        "/yeni         — Claude sohbetini sıfırla\n"
        "/ask /soru    — Eski Claude köprüsüne soru sor\n"
        "/help         — Bu yardım mesajı\n\n"
        "<b>⚡ Bilgisayarda iş yaptırmak için:</b>\n"
        "• Normal metin mesajı gönderin → <b>Claude Code bilgisayarda çalışır</b>\n"
        "  Örn: <i>masaüstündeki dosyaları listele</i>\n"
        "• <code>görev açıklaması --dir C:\\proje\\yolu</code>\n"
        "• Cline ile: /project start \"görev açıklaması\"\n\n"
        "<b>💬 Claude'a soru sormak için:</b>\n"
        "• <code>/ask sorunuz</code> veya <code>/soru sorunuz</code>\n\n"
        "<b>📋 Çok aşamalı plan için:</b>\n"
        "• <code>/plan run görev --dir C:\\proje --stages 3</code>\n\n"
        "<i>JARVIS otonom çalışır. Görev tamamlandığında otomatik bildirim gönderilir.</i>"
    ))

def _handle_unknown_cmd(chat_id: str, cmd: str) -> None:
    _send(chat_id, (
        f"❓ <b>Bilinmeyen komut:</b> <code>{cmd}</code>\n\n"
        "Kullanılabilir komutlar:\n"
        "/durum — Görev durumu\n"
        "/help  — Yardım\n\n"
        "Görev başlatmak için normal metin mesajı gönderin."
    ))

def _handle_project_start(chat_id: str, text: str) -> None:
    """/project start \"...\" komutunu işler."""
    import re
    # Önce tırnaklı format: /project start "görev açıklaması"
    m = re.match(r'^/project\s+start\s+"(.+)"$', text, re.IGNORECASE | re.DOTALL)
    if m:
        request = m.group(1).strip()
    else:
        # Tırnaksız format: /project start görev açıklaması
        m2 = re.match(r'^/project\s+start\s+(.+)$', text, re.IGNORECASE | re.DOTALL)
        if m2:
            raw = m2.group(1).strip()
            # Çevreleyen tırnakları temizle: "" veya '' → boş
            raw = raw.strip('"').strip("'").strip()
            request = raw
        else:
            request = ""

    if request and len(request) >= 3:
        _start_mission_thread(chat_id, request)
    else:
        _send(chat_id,
              "⚠️ Görev açıklaması boş veya çok kısa.\n"
              "Örnek: /project start \"Python hesap makinesi yaz\"\n"
              "veya doğrudan metin mesajı gönderin.")



def _handle_video_request(chat_id: str, topic: str) -> None:
    """Video uretim istegini arka planda isle."""
    import threading
    def _run():
        try:
            _send(chat_id, f"🎬 <b>Video üretiliyor...</b>\nKonu: {topic}\n\n⏳ Bu işlem 2-5 dakika sürebilir.")
            import sys
            sys.path.insert(0, str(JARVIS_ROOT))
            from core.video_generator import generate_video
            video_path = generate_video(topic, scene_count=4)
            _send(chat_id,
                f"✅ <b>Video hazır!</b>\n\n"
                f"📁 <code>{video_path}</code>\n"
                f"🎥 Boyut: {video_path.stat().st_size//1024} KB")
        except Exception as e:
            _send(chat_id, f"❌ Video üretimi başarısız:\n{str(e)[:300]}")
    threading.Thread(target=_run, daemon=True).start()

# ── VS Code Cline Inbox & Result Poller ─────────────────────────────────────

_INBOX_FILE  = JARVIS_ROOT / "workspace" / "telegram_inbox.json"
_RESULT_FILE = JARVIS_ROOT / "workspace" / "telegram_result.json"
_DONE_FILE   = JARVIS_ROOT / "workspace" / "telegram_inbox_done.json"

# Sonuç polling thread'i — tek instance
_result_poller_started = False
_result_poller_lock    = _threading.Lock()


def _write_vscode_inbox(chat_id: str, message: str) -> bool:
    """
    Mesajı VS Code Cline'ın okuyacağı inbox dosyasına yazar.
    Başarılıysa True döner ve Telegram'a onay mesajı gönderir.
    Hata olursa False döner (eski ClineCLIRunner fallback devreye girer).
    """
    import uuid as _uuid
    try:
        _INBOX_FILE.parent.mkdir(parents=True, exist_ok=True)
        msg_id = _uuid.uuid4().hex[:12]
        data = {
            "id":       msg_id,
            "chat_id":  chat_id,
            "message":  message,
            "sent_at":  datetime.now().isoformat(),
            "status":   "pending",
        }
        tmp = _INBOX_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_INBOX_FILE)

        _log(f"[INBOX] Mesaj yazıldı: id={msg_id} len={len(message)}")

        # Kullanıcıya onay gönder
        _send(chat_id,
              "📥 <b>Mesaj alındı — Cline çalışıyor</b>\n\n"
              f"📋 <b>Görev:</b> {message[:150]}\n\n"
              "⏳ VS Code'daki Cline görevi işliyor.\n"
              "Tamamlandığında otomatik bildirim alacaksınız.\n\n"
              "<i>İptal: /iptal | Durum: /durum</i>")

        # Result poller'ı başlat (bir kere)
        _ensure_result_poller()
        return True

    except Exception as exc:
        _log(f"[INBOX] Yazma hatası: {exc}")
        return False


def _ensure_result_poller() -> None:
    """Result poller thread'ini başlat (tek seferlik)."""
    global _result_poller_started
    with _result_poller_lock:
        if _result_poller_started:
            return
        _result_poller_started = True

    t = _threading.Thread(target=_result_poller_loop, daemon=True, name="result_poller")
    t.start()
    _log("[INBOX] Result poller başlatıldı.")


def _result_poller_loop() -> None:
    """
    telegram_result.json dosyasını izler.
    Cline görevi bitirince bu dosyaya yazar → bot Telegram'a gönderir.
    """
    _log("[RESULT] Poller çalışıyor — telegram_result.json izleniyor...")
    last_result_id = ""

    while _RUNNING:
        try:
            if _RESULT_FILE.exists():
                raw = _RESULT_FILE.read_text(encoding="utf-8")
                data = json.loads(raw)

                result_id = data.get("msg_id", "") + data.get("created_at", "")
                sent      = data.get("sent", False)

                if result_id != last_result_id and not sent:
                    last_result_id = result_id
                    chat_id    = data.get("chat_id", _CHAT_ID)
                    result_txt = data.get("result", "")
                    success    = data.get("success", True)

                    if not chat_id:
                        chat_id = _CHAT_ID

                    if result_txt and chat_id:
                        icon = "✅" if success else "❌"
                        header = f"{icon} <b>Cline Görevi Tamamlandı</b>\n\n"
                        full_msg = header + result_txt

                        # Uzunsa böl
                        from core.telegram_notifier import _split_text
                        parts = _split_text(full_msg, chunk_size=3800)
                        for i, part in enumerate(parts, 1):
                            if len(parts) > 1:
                                part = f"[{i}/{len(parts)}]\n{part}"
                            _send(chat_id, part)

                        # sent = True olarak işaretle
                        try:
                            data["sent"] = True
                            _RESULT_FILE.write_text(
                                json.dumps(data, ensure_ascii=False, indent=2),
                                encoding="utf-8"
                            )
                        except Exception:
                            pass

                        _log(f"[RESULT] Sonuç Telegram'a gönderildi. success={success}")

        except Exception as exc:
            _log(f"[RESULT] Poller hata: {exc}")

        time.sleep(3)


def _handle_plain_text(chat_id: str, text: str) -> None:
    """Slash komutu olmayan normal mesajı Cline'a yönlendirir.
    /ask veya /soru için Claude köprüsü ayrıca korunur.
    """
    text = text.strip()
    if not text:
        _send(chat_id, "⚠️ Boş mesaj. Ne yapmamı istediğinizi yazın.")
        return
    if len(text) < 2:
        _send(chat_id, "⚠️ Mesaj çok kısa.")
        return

    # --run parametresi var mı kontrol et (Python kodu çalıştır)
    import re as _re2
    run_match = _re2.search(r'--run\s+(.+)$', text, _re2.IGNORECASE | _re2.DOTALL)
    if run_match:
        code = run_match.group(1).strip().strip('`').strip()
        # kod bloğu içindeyse temizle
        if code.startswith('python\n'):
            code = code[7:]
        _send(chat_id, "⚙️ <b>Kod çalıştırılıyor…</b>")
        try:
            import subprocess as _sp
            result = _sp.run(
                ["python", "-c", code],
                capture_output=True, text=True, timeout=30,
                cwd=str(JARVIS_ROOT)
            )
            output = result.stdout.strip() or result.stderr.strip() or "(çıktı yok)"
            output = output[:3000]
            _handle_ask(chat_id, f"Şu Python kodunu çalıştırdım:\n```\n{code[:500]}\n```\nÇıktı:\n```\n{output}\n```\nBu sonucu analiz et ve özetle.")
        except Exception as e:
            _send(chat_id, f"❌ Kod çalıştırma hatası: {e}")
        return

    # Normal mesajları Claude Bridge'e gönder (tool calling destekli)
    # Video uretim komutu kontrolu
    text_lower = text.lower().strip()
    if text_lower.startswith('video yap:') or text_lower.startswith('video yap :'):
        topic = text.split(':', 1)[1].strip() if ':' in text else text[9:].strip()
        if topic:
            _handle_video_request(chat_id, topic)
            return

    # Claude Code CLI ile bilgisayarda gerçek iş yap
    _handle_claude_task(chat_id, text)


# ── Claude Code CLI — uzaktan kontrol
def _send_plain(chat_id: str, text: str) -> None:
    """HTML parse etmeden, 3800 karakterlik parçalar halinde gönderir."""
    text = text or "(boş cevap)"
    parts = [text[i:i+3800] for i in range(0, len(text), 3800)]
    for idx, part in enumerate(parts, 1):
        body = f"[{idx}/{len(parts)}]\n{part}" if len(parts) > 1 else part
        try:
            _api("sendMessage", chat_id=chat_id, text=body)
        except Exception as exc:
            _log(f"[CLAUDE] sendMessage error: {type(exc).__name__}")


def _claude_default_dir() -> Path:
    try:
        from core.project_workspace import workspace_status
        d = workspace_status().get("default_project_dir")
        if d and Path(d).is_dir():
            return Path(d)
    except Exception:
        pass
    return Path.home()


def _handle_claude_task(chat_id: str, text: str) -> None:
    from core import claude_code_runner as ccr
    if ccr.is_running():
        _send(chat_id, "⏳ Claude şu an başka bir görevde. Bitmesini bekle ya da /iptal yaz.")
        return
    request, target = _parse_target_dir(text)
    cwd = Path(target) if target else _claude_default_dir()
    resumed = ccr.session_info().get("cwd") == str(cwd.resolve())
    _send(chat_id,
          f"🧠 <b>Claude çalışıyor…</b>\n📂 <code>{cwd}</code>\n"
          + ("💬 Önceki sohbete devam ediliyor (/yeni ile sıfırla)" if resumed else "🆕 Yeni sohbet"))

    def _worker():
        stop = _threading.Event()

        def _typing():
            while not stop.wait(5):
                try:
                    _api("sendChatAction", chat_id=chat_id, action="typing")
                except Exception:
                    pass
        _threading.Thread(target=_typing, daemon=True).start()
        try:
            res = ccr.run(request, cwd)
        except Exception as exc:
            res = {"success": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            stop.set()

        if res.get("error") == "BUSY":
            _send(chat_id, "⏳ Claude şu an başka bir görevde.")
            return
        if res.get("success"):
            _send_plain(chat_id, res.get("text", ""))
            meta = f"✅ Bitti · {int(res.get('duration_s') or 0)} sn"
            if res.get("num_turns"):
                meta += f" · {res['num_turns']} adım"
            _send(chat_id, meta)
        else:
            err = str(res.get("error") or "bilinmeyen hata")
            hint = ""
            if any(s in err.lower() for s in ("login", "auth", "api key", "401", "credit")):
                hint = "\n\n🔑 Bilgisayarda bir terminalde <code>claude</code> yazıp /login ile giriş yapman gerekiyor."
            _send_plain(chat_id, f"❌ Claude hatası:\n{err[:3000]}")
            if hint:
                _send(chat_id, hint.strip())
        _log(f"[CLAUDE] done success={res.get('success')}")

    _threading.Thread(target=_worker, daemon=True, name="claude_task").start()


def _handle_yeni(chat_id: str) -> None:
    from core import claude_code_runner as ccr
    ccr.reset_session()
    _send(chat_id, "🆕 Claude sohbeti sıfırlandı. Sonraki mesaj yeni oturumda başlar.")


# ── Claude Bridge — /ask komutu
_claude_history: "list[dict]" = []   # konuşma geçmişi (bellekte)
_claude_history_lock = _threading.Lock()

def _handle_ask(chat_id: str, text: str) -> None:
    """/ask <mesaj> — mesajı doğrudan Claude API'ye gönderir, cevabı Telegram'a yollar."""
    import re as _re
    # /ask veya /soru'dan sonraki metni al; düz metin ise olduğu gibi kullan
    m = _re.match(r'^/(?:ask|soru)\s*(.*)', text, _re.DOTALL | _re.IGNORECASE)
    prompt = m.group(1).strip() if m else text.strip()

    if not prompt:
        _send(chat_id,
              "💬 <b>Claude ile Konuş</b>\n\n"
              "Kullanım: <code>/ask merhaba nasılsın?</code>\n\n"
              "Geçmişi temizlemek için: <code>/ask reset</code>")
        return

    if prompt.lower() in ("reset", "temizle", "clear", "sıfırla"):
        with _claude_history_lock:
            _claude_history.clear()
        _send(chat_id, "🔄 Konuşma geçmişi sıfırlandı.")
        return

    # Geçmişi al
    with _claude_history_lock:
        hist = list(_claude_history)

    # API'ye gönder
    _send(chat_id, "⌛ Düşünüyorum…")
    try:
        from core.claude_bridge import ask_claude
        success, reply = ask_claude(prompt, history=hist)
    except Exception as exc:
        _send(chat_id, f"❌ Claude bridge hatası: {type(exc).__name__}: {str(exc)[:200]}")
        return

    if success:
        # Geçmişe ekle
        with _claude_history_lock:
            _claude_history.append({"role": "user",      "content": prompt})
            _claude_history.append({"role": "assistant", "content": reply})
            # Max 20 mesaj tut (10 tur)
            if len(_claude_history) > 20:
                del _claude_history[:2]

        # Uzun cevabı böl (4000 karakter sınırı)
        if len(reply) <= 3800:
            _send(chat_id, reply)
        else:
            parts = [reply[i:i+3800] for i in range(0, len(reply), 3800)]
            for idx, part in enumerate(parts, 1):
                _send(chat_id, f"[{idx}/{len(parts)}]\n{part}")
    else:
        _send(chat_id, reply)  # hata mesajı


def _handle_setproject(chat_id: str, full_text: str = "") -> None:
    """/setproject C:\\path — varsayilan proje dizinini ayarla."""
    import re
    m = re.match(r'^/setproject\s+(.+)$', full_text.strip(), re.IGNORECASE)
    if not m:
        from core.project_workspace import workspace_status
        st = workspace_status()
        current = st["default_project_dir"] or "(ayarlanmamış)"
        _send(chat_id,
              "📂 <b>Varsayılan Proje Dizini</b>\n\n"
              f"Mevcut: <code>{current}</code>\n\n"
              "Değiştirmek için:\n"
              "<code>/setproject C:\\Users\\kullanici\\projeler\\my_app</code>\n\n"
              "Temizlemek için:\n"
              "<code>/setproject clear</code>")
        return

    raw = m.group(1).strip().strip('"\'')

    if raw.lower() == "clear":
        from core.project_workspace import clear_default_project_dir
        ok = clear_default_project_dir()
        if ok:
            _send(chat_id, "✅ Varsayılan proje dizini temizlendi.")
        else:
            _send(chat_id, "⚠️ Temizleme başarısız.")
        return

    from core.project_workspace import set_default_project_dir
    ok, result = set_default_project_dir(raw)
    if ok:
        _send(chat_id,
              f"✅ <b>Varsayılan proje dizini ayarlandı:</b>\n"
              f"<code>{result}</code>\n\n"
              "Bundan sonra hedef belirtmeden gönderilen görevler bu dizinde çalışır.")
    else:
        _send(chat_id,
              f"❌ <b>Geçersiz proje dizini</b>\n\n"
              f"Hata: {result}\n\n"
              "Örnek: <code>/setproject C:\\Users\\kullanici\\projeler\\my_app</code>")


def _handle_showproject(chat_id: str) -> None:
    """/project (argümansız) — mevcut varsayılan proje dizinini göster."""
    from core.project_workspace import workspace_status
    st = workspace_status()
    current = st["default_project_dir"]
    source  = st["source"]
    if current:
        source_label = {
            "env_var":     "Env var (JARVIS_DEFAULT_PROJECT_DIR)",
            "registry":    "Windows registry",
            "config_file": "config/workspace.json",
        }.get(source, source)
        _send(chat_id,
              f"📂 <b>Varsayılan Proje Dizini</b>\n\n"
              f"<code>{current}</code>\n"
              f"Kaynak: {source_label}\n\n"
              "Değiştirmek için: <code>/setproject C:\\yeni\\yol</code>")
    else:
        _send(chat_id,
              "📂 <b>Varsayılan Proje Dizini</b>\n\n"
              "Henüz ayarlanmamış.\n\n"
              "Ayarlamak için:\n"
              "<code>/setproject C:\\Users\\kullanici\\projeler\\my_app</code>\n\n"
              "Veya görev mesajına --dir ekleyin:\n"
              "<code>login hatası düzelt --dir C:\\projeler\\my_app</code>")


def _run_plan_thread(chat_id: str, plan_id: str) -> None:
    """Mevcut bir plan'ı arka planda çalıştırır (thread target)."""
    global _active_mission_id, _active_mission_loop
    from core.project_plan import ProjectPlan, PlanRunner, PlanStatus
    from core.task_queue import get_task_queue
    import uuid as _uuid2, json as _jb, time as _tb
    from core.jarvis_paths import JARVIS_ROOT as _JR2
    from pathlib import Path as _Path

    plan = ProjectPlan.load(plan_id)
    if not plan:
        _send(chat_id, f"❌ Plan yüklenemedi: {plan_id}")
        return

    req_hash = plan.plan_id
    with _active_mission_lock:
        _active_mission_id = req_hash

    _atf = _JR2 / "workspace" / "active_task.json"
    try:
        _atf.parent.mkdir(parents=True, exist_ok=True)
        _atf.write_text(_jb.dumps({
            "req_hash": req_hash, "request": plan.title[:200],
            "target_dir": plan.target_dir,
            "started_at": _tb.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": "RUNNING", "plan_id": plan_id,
        }, ensure_ascii=False), encoding="utf-8")
    except Exception as _e:
        print(f"[BOT] active_task.json plan: {_e}")

    _tq_task_id = None
    try:
        _tq = get_task_queue()
        _tq_rec = _tq.start_next()
        if _tq_rec:
            _tq_task_id = _tq_rec.task_id
    except Exception as _e:
        print(f"[BOT] plan tq.start_next: {_e}")

    def _tq_fin(status, **kw):
        if _tq_task_id:
            try:
                get_task_queue().finish(_tq_task_id, status, **kw)
            except Exception as _e:
                print(f"[BOT] plan tq.finish: {_e}")

    try:
        runner = PlanRunner(plan, _send, timeout_s=1200)
        with _active_mission_lock:
            _active_mission_loop = runner
        final_status = runner.run()
        with _active_mission_lock:
            _active_mission_id = None
            _active_mission_loop = None
        try:
            _atf.unlink(missing_ok=True)
        except Exception:
            pass

        if final_status == PlanStatus.COMPLETED:
            from core.telegram_notifier import send_completion
            send_completion(
                project_id   = plan.plan_id + "_" + _uuid2.uuid4().hex[:6],
                project_name = _Path(plan.target_dir).name or plan.title[:40],
                duration     = f"{sum(s.duration_s for s in plan.stages):.0f}s",
                iterations   = plan.total_count(),
                extra_info   = (f"✅ Aşamalar: {plan.completed_count()}/{plan.total_count()}\n"
                                f"🎯 Hedef: {plan.target_dir}"),
                cline_report = "",
            )
            _tq_fin("COMPLETED", outcome="plan_completed")
        elif final_status == PlanStatus.CANCELLED:
            _tq_fin("FAILED", outcome="plan_cancelled")
        else:
            from core.telegram_notifier import send_failure
            fs  = next((s for s in plan.stages if s.status == "FAILED"), None)
            err = fs.error[:300] if fs else "Bilinmeyen hata"
            send_failure(
                project_id   = plan.plan_id,
                project_name = _Path(plan.target_dir).name or plan.title[:40],
                error        = f"Aşama {(fs.index+1) if fs else '?'} başarısız: {err}",
                iteration    = plan.completed_count() + 1,
            )
            _tq_fin("FAILED", outcome="plan_failed", error=err[:300])
    except Exception as exc:
        with _active_mission_lock:
            _active_mission_id = None
            _active_mission_loop = None
        try:
            _atf.unlink(missing_ok=True)
        except Exception:
            pass
        _tq_fin("FAILED", error=f"{type(exc).__name__}: {str(exc)[:200]}")
        _send(chat_id, f"❌ Plan çalıştırılamadı: {type(exc).__name__}: {str(exc)[:150]}")


def _auto_stage_defs(prompt: str, n: int) -> list:
    """
    Kullanıcının gerçek promptunu n aşamaya böler.
    Her aşamaya orijinal prompt + hangi aşama olduğu bilgisi verilir.
    Saçma sabit etiketler kullanılmaz.
    """
    if n <= 1:
        return [{"goal": prompt[:120], "instructions": prompt,
                 "acceptance": "Cline'ın görevi tamamlaması"}]

    stages = []
    for i in range(n):
        stage_num  = i + 1
        stage_note = (
            f"\n\n---\n"
            f"Bu, {n} aşamalı planın {stage_num}. aşamasıdır.\n"
            f"Önceki aşamalarda tamamlanan işleri tekrarlama.\n"
            f"Bu aşamada yapılacak işi tamamla, testleri çalıştır ve "
            f"STAGE_{stage_num}_DONE.txt dosyasına kısa özet yaz."
        )
        stages.append({
            "goal": f"Aşama {stage_num}/{n}: {prompt[:80]}",
            "instructions": prompt + stage_note,
            "acceptance": f"STAGE_{stage_num}_DONE.txt oluşturuldu ve testler geçti.",
        })
    return stages


def _handle_plan(chat_id: str, full_text: str = "") -> None:
    """/plan <alt komut> — çok aşamalı proje planı yönetimi."""
    import re
    from core.project_plan import list_plans, ProjectPlan, PlanStatus

    text = full_text.strip()

    # /plan run <prompt> --dir <path> [--stages N]
    m_run = re.match(r'^/plan\s+run\s+(.+)', text, re.IGNORECASE)
    if m_run:
        body  = m_run.group(1).strip()
        m_dir = re.search(r'--dir\s+(\S+)', body)
        if not m_dir:
            _send(chat_id,
                  "❌ <b>Hedef dizin belirtilmedi</b>\n\n"
                  "Örnek:\n"
                  "<code>/plan run REST API yaz --dir C:\\projeler\\my_api</code>")
            return
        target_dir = m_dir.group(1)
        prompt     = re.sub(r'--stages\s+\d+', '', re.sub(r'--dir\s+\S+', '', body)).strip()
        if not prompt:
            _send(chat_id, "❌ Görev açıklaması boş olamaz."); return
        from pathlib import Path as _P2
        try:
            _P2(target_dir).mkdir(parents=True, exist_ok=True)
        except Exception as _e:
            _send(chat_id, f"❌ Hedef dizin oluşturulamadı: {_e}"); return
        with _active_mission_lock:
            if _active_mission_id is not None:
                _send(chat_id, "⚠️ Başka bir görev çalışıyor. Bitmesini bekleyin."); return
        existing = ProjectPlan.load_active_for_dir(target_dir)
        if existing:
            _send(chat_id,
                  f"ℹ️ Bu dizin için aktif plan mevcut:\n"
                  f"<code>{existing.plan_id}</code> — {existing.progress_text()}\n\n"
                  f"Devam: <code>/plan resume {existing.plan_id}</code>")
            return
        m_st     = re.search(r'--stages\s+(\d+)', body)
        n_stages = min(int(m_st.group(1)), 8) if m_st else 3
        stage_defs = _auto_stage_defs(prompt, n_stages)
        plan = ProjectPlan.create(
            title=prompt[:120], target_dir=target_dir,
            chat_id=chat_id, original_prompt=prompt, stage_defs=stage_defs,
        )
        _send(chat_id,
              f"📋 <b>Plan oluşturuldu — {plan.total_count()} aşama</b>\n\n"
              f"🆔 <code>{plan.plan_id}</code>\n📁 {target_dir}\n\n"
              + "\n".join(f"  {i+1}. {s.goal[:80]}" for i, s in enumerate(plan.stages))
              + "\n\n⏳ Çalıştırılıyor…")
        _threading.Thread(target=_run_plan_thread, args=(chat_id, plan.plan_id),
                          daemon=True, name=f"plan_{plan.plan_id}").start()
        return

    # /plan resume <plan_id>
    m_res = re.match(r'^/plan\s+resume\s+(\S+)', text, re.IGNORECASE)
    if m_res:
        plan = ProjectPlan.load(m_res.group(1))
        if not plan:
            _send(chat_id, f"❌ Plan bulunamadı: {m_res.group(1)}"); return
        if plan.status == PlanStatus.COMPLETED:
            _send(chat_id, "ℹ️ Bu plan zaten tamamlandı."); return
        with _active_mission_lock:
            if _active_mission_id is not None:
                _send(chat_id, "⚠️ Başka bir görev çalışıyor."); return
        _send(chat_id, f"▶️ Devam: <code>{plan.plan_id}</code> — {plan.progress_text()}")
        _threading.Thread(target=_run_plan_thread, args=(chat_id, plan.plan_id),
                          daemon=True, name=f"resume_{plan.plan_id}").start()
        return

    # /plan cancel <plan_id>
    m_can = re.match(r'^/plan\s+cancel\s+(\S+)', text, re.IGNORECASE)
    if m_can:
        plan = ProjectPlan.load(m_can.group(1))
        if not plan:
            _send(chat_id, f"❌ Plan bulunamadı: {m_can.group(1)}"); return
        plan.status = PlanStatus.CANCELLED
        plan.save()
        _send(chat_id, f"🛑 Plan iptal edildi: <code>{m_can.group(1)}</code>")
        return

    # /plan list [--dir PATH]
    if re.match(r'^/plan\s+list', text, re.IGNORECASE):
        m = re.search(r'--dir\s+(\S+)', text)
        tdir = m.group(1) if m else None
        plans = list_plans(target_dir=tdir)
        if not plans:
            _send(chat_id, "ℹ️ Kayıtlı plan bulunamadı.")
            return
        lines = ["📋 <b>Proje Planları</b>\n"]
        for pl in plans[:10]:
            lines.append(
                f"• <code>{pl['plan_id']}</code> — {pl['title'][:60]}\n"
                f"  Durum: {pl['status']} | Aşama: {pl['stages']} | "
                f"Dizin: {pl.get('target_dir','?')[:50]}"
            )
        _send(chat_id, "\n".join(lines))
        return

    # /plan status <plan_id>
    m2 = re.match(r'^/plan\s+status\s+(\S+)', text, re.IGNORECASE)
    if m2:
        plan = ProjectPlan.load(m2.group(1))
        if not plan:
            _send(chat_id, f"❌ Plan bulunamadı: {m2.group(1)}")
            return
        lines = [
            f"📋 <b>{plan.title}</b>",
            f"Durum: {plan.status} | Aşama: {plan.completed_count()}/{plan.total_count()}",
            f"Dizin: {plan.target_dir}",
            "",
        ]
        for s in plan.stages:
            icon = {"COMPLETED":"✅","FAILED":"❌","RUNNING":"⚙️",
                    "PENDING":"⏳","SKIPPED":"⏭"}.get(s.status, "•")
            lines.append(f"{icon} Aşama {s.index+1}: {s.goal[:80]}")
        _send(chat_id, "\n".join(lines))
        return

    # /plan help veya /plan (argümansız)
    _send(chat_id, (
        "📋 <b>Plan Komutları</b>\n\n"
        "<b>Plan başlatmak:</b>\n"
        "<code>/plan run REST API yaz --dir C:\\projeler\\my_api</code>\n"
        "<code>/plan run proje --dir C:\\prj --stages 5</code>\n\n"
        "<b>Devam / İptal:</b>\n"
        "<code>/plan resume &lt;plan_id&gt;</code>\n"
        "<code>/plan cancel &lt;plan_id&gt;</code>\n\n"
        "<b>Listeleme:</b>\n"
        "<code>/plan list</code>\n"
        "<code>/plan list --dir C:\\proje</code>\n"
        "<code>/plan status &lt;plan_id&gt;</code>\n\n"
        "<b>Not:</b> Normal tek görev için --dir ile doğrudan mesaj gönderin:\n"
        "<code>hesap makinesi yaz --dir C:\\projeler\\my_app</code>"
    ))


COMMANDS = {
    "/durum":       _handle_durum,
    "/status":      _handle_durum,
    "/help":        _handle_help,
    "/start":       _handle_help,
    "/iptal":       _handle_iptal,
    "/cancel":      _handle_iptal,
    "/showproject": _handle_showproject,
    "/plan":        _handle_plan,
    "/yeni":        _handle_yeni,
    "/new":         _handle_yeni,
    "/ask":         _handle_ask,
    "/soru":        _handle_ask,
}

# ── Notification queue processor
def _process_pending_notifications() -> int:
    if not _CHAT_ID:
        return 0
    try:
        from core.notification_queue import get_pending, mark_sent, increment_attempt
        pending = get_pending()
        sent_count = 0
        for event in pending:
            eid  = event["event_id"]
            text = event.get("text", "")
            if not text:
                mark_sent(eid); continue
            attempts = increment_attempt(eid)
            msg_id   = _send(_CHAT_ID, text)
            if msg_id is not None:
                mark_sent(eid, telegram_message_id=msg_id)
                print(f"[BOT] Queued notification sent: {eid}")
                sent_count += 1
            else:
                print(f"[BOT] Notification failed (attempt {attempts}): {eid}")
        return sent_count
    except Exception as exc:
        print(f"[BOT] Queue processor error: {type(exc).__name__}"); return 0

# ── Internal file logger (stdout kapalıyken de çalışır)
_BOT_LOG_FILE: "Path | None" = None

def _log(msg: str) -> None:
    """stdout'a ve isteğe bağlı dosyaya yazar."""
    try:
        print(msg, flush=True)
    except Exception:
        pass
    if _BOT_LOG_FILE:
        try:
            with open(_BOT_LOG_FILE, "a", encoding="utf-8", errors="replace") as f:
                ts = datetime.now().strftime("%H:%M:%S")
                f.write(f"[{ts}] {msg}\n")
        except Exception:
            pass

# ── Main loop
_BOT_PID_FILE = Path(__file__).parent / "workspace" / "drafts" / "jarvis_bot.pid"

def _check_duplicate_bot() -> bool:
    """True if another bot instance is already running (Python process only)."""
    try:
        if _BOT_PID_FILE.exists():
            existing = int(_BOT_PID_FILE.read_text().strip())
            if existing != os.getpid():
                # Verify it's actually a Python process, not a reused system PID
                import subprocess as _sp
                r = _sp.run(
                    ["tasklist", "/FI", f"PID eq {existing}", "/FO", "CSV", "/NH"],
                    capture_output=True, text=True
                )
                # Only block if process is python.exe or pythonw.exe
                out = r.stdout.lower()
                if "python" in out and str(existing) in out:
                    return True
                # PID exists but is not Python — stale PID file, clear it
                _BOT_PID_FILE.unlink(missing_ok=True)
    except Exception:
        pass
    # Write own PID
    try:
        _BOT_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        _BOT_PID_FILE.write_text(str(os.getpid()))
    except Exception:
        pass
    return False


def run() -> None:
    global _RUNNING, _BOT_LOG_FILE
    # Görev Zamanlayıcısı / pythonw ile başlatıldığında stdout CP1254 olabilir.
    # Unicode box-drawing ve Türkçe karakterlerin doğru yazılması için UTF-8'e geç.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass  # reconfigure desteklenmiyorsa devam et

    # Duplicate process koruması — aynı anda iki bot başlatılmasını engelle
    if _check_duplicate_bot():
        print("[BOT] Duplicate: baska bir bot instance zaten calisiyor. Cikiliyor.")
        sys.exit(0)

    # JARVIS_BOT_LOG env var varsa dosyaya da yaz
    log_path = os.environ.get("JARVIS_BOT_LOG", "")
    if log_path:
        _BOT_LOG_FILE = Path(log_path)
        _BOT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    if not _TOKEN:
        print("[BOT] ERROR: JARVIS_TELEGRAM_BOT_TOKEN eksik"); sys.exit(1)

    print("[BOT] ═══════════════════════════════════════")
    print("[BOT] JARVIS Telegram Daemon baslatiliyor...")
    try:
        me       = _api("getMe")
        bot_name = me.get("result", {}).get("username", "?")
        print(f"[BOT] Bot bağlandı: @{bot_name}")
    except Exception as exc:
        print(f"[BOT] getMe failed: {type(exc).__name__}"); sys.exit(1)

    if _CHAT_ID:
        print("[BOT] Authorized chat configured")
    else:
        print("[BOT] WARNING: JARVIS_TELEGRAM_CHAT_ID eksik")

    _update_health("STARTING", inc_restart=True)
    print("[BOT] Telegram daemon RUNNING", flush=True)
    print("[BOT] Komutlari dinleniyor... (Ctrl+C ile durdur)", flush=True)
    print("[BOT] =======================================", flush=True)

    offset      = 0
    backoff_idx = 0
    last_q_chk  = 0.0

    while _RUNNING:
        now = time.time()
        if now - last_q_chk >= _QUEUE_POLL_S:
            _process_pending_notifications()
            last_q_chk = time.time()

        try:
            _log("[BOT] Polling...")
            updates = _get_updates(offset)
            _log(f"[BOT] Got {len(updates)} updates")
            backoff_idx = 0
            _update_health("POLLING")
            for update in updates:
                offset  = update["update_id"] + 1
                msg     = update.get("message", {})
                if not msg: continue
                chat_id = str(msg.get("chat", {}).get("id", ""))
                text    = (msg.get("text") or "").strip()
                if not _is_authorized(chat_id):
                    _log(f"[BOT] Unauthorized from {chat_id}"); continue
                if not text:
                    continue  # boş mesaj sessizce yoksay
                if text.startswith("/"):
                    # Slash komutu: ilk token'ı al, @botname suffix'ini temizle
                    first = text.split()[0].split("@")[0].lower()
                    _log(f"[BOT] Command: {first}")
                    if first == "/project":
                        _handle_project_start(chat_id, text)
                    elif first == "/setproject":
                        _handle_setproject(chat_id, text)
                    elif first == "/plan":
                        _handle_plan(chat_id, text)
                    elif first in ("/ask", "/soru"):
                        _handle_ask(chat_id, text)
                    elif first in COMMANDS:
                        COMMANDS[first](chat_id)
                    else:
                        _handle_unknown_cmd(chat_id, first)
                else:
                    # Normal metin mesajı → görev isteği
                    _log(f"[BOT] Plain text ({len(text)} chars) → mission request")
                    _handle_plain_text(chat_id, text)
        except Exception as exc:
            import traceback as _tb
            err = f"{type(exc).__name__}: {str(exc)[:100]}"
            print(f"[BOT] Poll error: {err}", flush=True)
            print(f"[BOT] Traceback: {_tb.format_exc()[-300:]}", flush=True)
            _update_health("ERROR", error=err)
            delay = _BACKOFF_STEPS[min(backoff_idx, len(_BACKOFF_STEPS)-1)]
            backoff_idx = min(backoff_idx+1, len(_BACKOFF_STEPS)-1)
            print(f"[BOT] Retrying in {delay}s...", flush=True)
            for _ in range(delay * 10):
                if not _RUNNING: break
                time.sleep(0.1)

    _update_health("STOPPED")
    print("[BOT] Telegram daemon stopped.")

def _write_task_result(pid, req_hash, cli_result, cline_report='', _tr_dir=None):
    import datetime as _dt
    from core.telegram_notifier import _split_text
    from core.jarvis_paths import JARVIS_ROOT
    try:
        tr_dir = _tr_dir if _tr_dir is not None else JARVIS_ROOT / 'workspace' / 'task_results'
        tr_dir.mkdir(parents=True, exist_ok=True)
        rp = len(_split_text(cline_report, chunk_size=3500)) if cline_report else 0
        data = {
            'schema_version': 2,
            'pid': pid,
            'task_id': req_hash,
            'cline_session_id': getattr(cli_result, 'cline_session_id', ''),
            'completed_at': _dt.datetime.now().isoformat(),
            'outcome': getattr(cli_result, 'outcome', ''),
            'success': bool(getattr(cli_result, 'success', False)),
            'exit_code': getattr(cli_result, 'exit_code', -1),
            'iterations': getattr(cli_result, 'iterations', 0),
            'say_summary_len': len(cline_report),
            'run_result_text_len': getattr(cli_result, 'run_result_text_len', 0),
            'report_pages': rp,
            'passed_n': getattr(cli_result, 'passed_n', 0),
            'failed_n': getattr(cli_result, 'failed_n', 0),
            'pytest_rc': getattr(cli_result, 'pytest_rc', -1),
            'duration_s': round(getattr(cli_result, 'duration_s', 0.0), 2),
            'target_dir': getattr(cli_result, 'target_dir', ''),
            'model_id': getattr(cli_result, 'model_id', ''),
            'model_provider': getattr(cli_result, 'model_provider', ''),
        }
        out = tr_dir / f'{pid}.json'
        tmp2 = out.with_suffix('.json.tmp')
        tmp2.write_text(__import__('json').dumps(data, ensure_ascii=False, indent=2), 'utf-8')
        tmp2.replace(out)
    except Exception as exc:
        print(f'[BOT] _write_task_result error: {type(exc).__name__}: {exc}')


if __name__ == "__main__":
    run()
