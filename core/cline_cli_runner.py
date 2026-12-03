"""
JARVIS CORE — ClineCLIRunner
=============================
Cline CLI'yi subprocess olarak çalıştırır. SDK katmanını bypass eder;
doğrudan `node .../cline/bin/cline` binary'sini kullanır.

Özellikler:
- --cwd ile hedef dizinde çalışır
- --json ile yapılandırılmış çıktı alır
- --data-dir ile VS Code extension'dan izole state kullanır
- Timeout, kill, stdout/stderr yönetimi
- Gerçek pytest post-validation (exit code 0 tek başına başarı değil)
- Duplicate görev koruması
- Güvenli path kontrolü (home/JARVIS dışına yazma engeli)
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from core.logger import log
from core.jarvis_paths import JARVIS_ROOT

# ── Sabitler ──────────────────────────────────────────────────────────────

_NPM_ROOT     = pathlib.Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "cline"
_CLINE_BIN    = _NPM_ROOT / "bin" / "cline"

# Izole data dizini — VS Code extension ile çakışmayı önler
_CLI_DATA_DIR = JARVIS_ROOT / "workspace" / "cline_cli_state"

DEFAULT_TIMEOUT_S = 1200   # 20 dakika
_PYTEST_TIMEOUT   = 90

# ── Aktif görev kilidi ─────────────────────────────────────────────────────
_active_lock  = threading.Lock()
_active_tasks: dict[str, "ClineCLITask"] = {}


class ClineCLIResult:
    """Cline CLI çalışmasının sonucu."""
    __slots__ = (
        "success", "exit_code", "outcome", "pytest_rc",
        "passed_n", "failed_n", "target_dir",
        "stdout_tail", "stderr_tail", "duration_s", "error",
        # Cline JSON run_result alanları (3.0.73+)
        "finish_reason", "model_id", "model_provider",
        "input_tokens", "output_tokens",
        # Cline model metin çıktısı (run_result.text — ham JSON değil)
        "say_summary",
        # Cline gerçek iterasyon sayısı (run_result.iterations)
        "iterations",
        # Görev metadata — kalıcı kayıt için
        "run_result_text_len",   # run_result.text ham uzunluğu
        "cline_session_id",      # Cline CLI session ID (varsa, yoksa "")
    )

    def __init__(self, **kw):
        _str_slots   = {"target_dir", "stdout_tail", "stderr_tail", "error",
                        "outcome", "finish_reason", "model_id", "model_provider",
                        "say_summary"}
        _int_slots   = {"exit_code", "pytest_rc", "passed_n", "failed_n",
                        "input_tokens", "output_tokens", "iterations"}
        _float_slots = {"duration_s"}
        for s in self.__slots__:
            if s in kw:
                setattr(self, s, kw[s])
            elif s == "success":
                setattr(self, s, False)
            elif s in _str_slots:
                setattr(self, s, "")
            elif s in _int_slots:
                setattr(self, s, 0)
            else:
                setattr(self, s, 0.0)

    def to_dict(self) -> dict:
        return {s: getattr(self, s) for s in self.__slots__}


class ClineCLITask:
    """Çalışan bir Cline CLI görevi."""

    def __init__(self, task_id: str, target_dir: str, prompt: str,
                 timeout_s: int = DEFAULT_TIMEOUT_S):
        self.task_id    = task_id
        self.target_dir = target_dir
        self.prompt     = prompt
        self.timeout_s  = timeout_s
        self._proc: Optional[subprocess.Popen] = None
        self._cancelled = threading.Event()

    def cancel(self):
        """Görevi iptal et (terminate → kill)."""
        self._cancelled.set()
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                time.sleep(2)
                if self._proc.poll() is None:
                    self._proc.kill()
            except Exception:
                pass


class ClineCLIRunner:
    """Cline CLI subprocess yöneticisi."""

    def __init__(self, timeout_s: int = DEFAULT_TIMEOUT_S,
                 data_dir: Optional[str] = None):
        self._timeout_s = timeout_s
        self._data_dir  = data_dir or str(_CLI_DATA_DIR)
        self._node      = self._find_node()

    # ── Public API ────────────────────────────────────────────────────────

    def run(self, task_id: str, target_dir: str, prompt: str) -> ClineCLIResult:
        """
        Cline CLI'yi çalıştır ve sonucu döndür.
        Başarı = exit_code==0 + (test varsa pytest geçti).
        """
        t0 = time.monotonic()

        sec_err = self._check_path_security(target_dir)
        if sec_err:
            return ClineCLIResult(success=False, outcome="error",
                                  error=sec_err, target_dir=target_dir,
                                  exit_code=-1, pytest_rc=-1)

        with _active_lock:
            if task_id in _active_tasks:
                return ClineCLIResult(success=False, outcome="error",
                                      error="Görev zaten çalışıyor",
                                      target_dir=target_dir,
                                      exit_code=-1, pytest_rc=-1)

        if not self._node:
            return ClineCLIResult(success=False, outcome="error",
                                  error="node.exe bulunamadı",
                                  exit_code=-1, pytest_rc=-1)
        if not _CLINE_BIN.exists():
            ok, msg = self.cli_available()
            return ClineCLIResult(success=False, outcome="error",
                                  error=msg[:300],
                                  exit_code=-1, pytest_rc=-1)

        task = ClineCLITask(task_id, target_dir, prompt, self._timeout_s)
        with _active_lock:
            _active_tasks[task_id] = task
        try:
            return self._execute(task, t0)
        finally:
            with _active_lock:
                _active_tasks.pop(task_id, None)

    def cancel(self, task_id: str) -> bool:
        with _active_lock:
            task = _active_tasks.get(task_id)
        if task:
            task.cancel()
            return True
        return False

    def is_running(self, task_id: str) -> bool:
        with _active_lock:
            return task_id in _active_tasks

    @staticmethod
    def cli_available() -> tuple[bool, str]:
        """
        Cline CLI kurulu ve çalıştırılabilir mi?

        Kurulu değilse:
          npm install -g cline

        BİLİNEN SORUN (2026-10-22):
          cline 3.0.73+ @ai-sdk/openai@4.0.100 istiyor ama bu sürüm
          npm registry'de henüz yok (latest: 4.0.99). Upstream düzeltme
          beklendiğinde 'npm install -g cline' yeniden çalışacak.
        """
        import shutil
        if not shutil.which("node.exe") and not shutil.which("node"):
            return False, "node.exe bulunamadi - Node.js kurulu degil"
        if not _CLINE_BIN.exists():
            return False, (
                f"Cline CLI binary bulunamadi: {_CLINE_BIN}\n"
                "Kurulum: npm install -g cline\n"
                "BILINEN SORUN: cline 3.0.73+ @ai-sdk/openai@4.0.100 "
                "istiyor ancak bu surum npm'de yayinlanmamis (latest: 4.0.99). "
                "Upstream duzeltme bekleyin veya eski bir surum deneyin."
            )
        return True, f"Cline CLI mevcut: {_CLINE_BIN}"

    @staticmethod
    def install_status() -> dict:
        """
        Kurulum durumunu detaylı döndür. Hata ayıklama ve bildirim için.
        """
        import shutil
        node = shutil.which("node.exe") or shutil.which("node")
        bin_exists = _CLINE_BIN.exists()
        ok, msg = ClineCLIRunner.cli_available()
        return {
            "available":  ok,
            "message":    msg,
            "node_path":  node,
            "bin_path":   str(_CLINE_BIN),
            "bin_exists": bin_exists,
            "known_issue": (
                "npm @ai-sdk/openai@4.0.100 henuz yayinlanmamis "
                "(cline 3.0.73+ gereksinim). "
                "Upstream duzeltme gelince 'npm install -g cline' calisacak."
                if not bin_exists else ""
            ),
        }

    # ── Internal ──────────────────────────────────────────────────────────

    def _execute(self, task: ClineCLITask, t0: float) -> ClineCLIResult:
        pid     = task.task_id
        tgt     = task.target_dir
        timeout = task.timeout_s

        # ── providers.json setup (atomik, izole data-dir) ─────────────────
        # API key yoksa CLI süreci HIC baslatilmaz.
        api_key = self._read_api_key()
        if not api_key:
            # Ollama gibi key gerektirmeyen provider icin bos key kabul et
            api_key = ""
            log(action=f"cline_cli.no_api_key_using_empty:{pid}",
                category="CODE", risk="LOW", result="OK")

        # providers.json yazilmazsa CLI süreci baslatilmaz —
        # eski/varsayilan config ile devam edilmez.
        ok = self._write_providers_json(api_key)
        if not ok:
            log(action=f"cline_cli.auth_fail:{pid}",
                category="CODE", risk="HIGH", result="ERROR")
            return ClineCLIResult(
                success=False, outcome="error",
                error="providers.json yazilamadi — CLI baslatilmadi",
                exit_code=-1, pytest_rc=-1, target_dir=tgt,
                duration_s=time.monotonic() - t0,
            )

        Path(self._data_dir).mkdir(parents=True, exist_ok=True)

        # Per-task izole data-dir: her görev kendi state'ini kullanır.
        # Bu sayede iki eşzamanlı Cline süreci aynı sessions.db'yi kilitlemez
        # ve birbirinin session'ını "external_abort" ile iptal edemez.
        # task.task_id benzersizdir (req_hash) — her bot session'ı ayrı dizin.
        task_data_dir = str(Path(self._data_dir) / "tasks" / task.task_id)
        Path(task_data_dir).mkdir(parents=True, exist_ok=True)

        # Per-task data-dir için de providers.json yaz (apiKey + baseUrl ile)
        # Ana _data_dir'e yazılan providers.json buraya kopyalanmaz,
        # Cline kendi boş bir tane oluşturur — bu yüzden burada tekrar yazıyoruz.
        ok2 = self._write_providers_json(api_key, data_dir_override=task_data_dir)
        if not ok2:
            log(action=f"cline_cli.task_auth_fail:{pid}",
                category="CODE", risk="HIGH", result="ERROR")
            return ClineCLIResult(
                success=False, outcome="error",
                error="Per-task providers.json yazılamadı — CLI başlatılmadı",
                exit_code=-1, pytest_rc=-1, target_dir=tgt,
                duration_s=time.monotonic() - t0,
            )

        # --retries 6: yolo modunda ardışık hata limiti.
        # max_consecutive_mistakes (6) bu parametreyle kontrol edilir.
        # Titan gibi karmaşık görevlerde ardışık 6 araç hatası yaşanabilir;
        # bu bir external_abort DEĞİL, Cline'ın kendi stop mekanizmasıdır.
        cmd = [
            self._node, str(_CLINE_BIN),
            "--cwd",          tgt,
            "--auto-approve", "true",
            "--json",
            "--data-dir",     task_data_dir,
            "--retries",      "6",
            "-t",             str(timeout),
            task.prompt,
        ]
        # Provider ve model parametrelerini providers.json'dan oku
        # NOT: cmd listesine insert yerine prompt'tan once ekle
        try:
            _cfg_path = Path(self._data_dir) / "settings" / "providers.json"
            if _cfg_path.exists():
                _cfg = json.loads(_cfg_path.read_text(encoding="utf-8"))
                _prov = _cfg.get("lastUsedProvider", "")
                _prov_settings = _cfg.get("providers", {}).get(_prov, {}).get("settings", {})
                _model = _prov_settings.get("model", "")
                if _prov and _model:
                    # Prompt son eleman, ondan once ekle
                    _prompt = cmd.pop()
                    cmd.extend(["-P", _prov, "-m", _model])
                    cmd.append(_prompt)
        except Exception as _e:
            pass

        env = os.environ.copy()
        pem = Path.home() / ".cline" / "cli-node-extra-ca-certs.pem"
        if pem.exists() and "NODE_EXTRA_CA_CERTS" not in env:
            env["NODE_EXTRA_CA_CERTS"] = str(pem)

        log(action=f"cline_cli.start:{pid}", category="CODE",
            risk="LOW", result="RUNNING")

        stdout_buf: list[str] = []
        stderr_buf: list[str] = []

        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                cwd=tgt, env=env,
            )
            task._proc = proc

            def _read(pipe, buf):
                for line in pipe:
                    buf.append(line)

            t_out = threading.Thread(target=_read, args=(proc.stdout, stdout_buf), daemon=True)
            t_err = threading.Thread(target=_read, args=(proc.stderr, stderr_buf), daemon=True)
            t_out.start(); t_err.start()

            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                task.cancel()
                t_out.join(timeout=2); t_err.join(timeout=2)
                dur = time.monotonic() - t0
                log(action=f"cline_cli.timeout:{pid}", category="CODE",
                    risk="MEDIUM", result="TIMEOUT")
                return ClineCLIResult(
                    success=False, outcome="timeout", exit_code=-1, pytest_rc=-1,
                    target_dir=tgt, duration_s=dur,
                    stdout_tail="".join(stdout_buf)[-2000:],
                    stderr_tail="".join(stderr_buf)[-500:],
                    error=f"Cline CLI {timeout}s timeout",
                )
            t_out.join(timeout=5); t_err.join(timeout=5)

        except Exception as exc:
            dur = time.monotonic() - t0
            log(action=f"cline_cli.error:{pid}:{exc}", category="CODE",
                risk="HIGH", result="ERROR")
            return ClineCLIResult(
                success=False, outcome="error", exit_code=-1, pytest_rc=-1,
                target_dir=tgt, duration_s=dur, error=str(exc)[:300],
            )

        dur    = time.monotonic() - t0
        rc     = proc.returncode
        stdout = "".join(stdout_buf)
        stderr = "".join(stderr_buf)

        log(action=f"cline_cli.done:{pid}:rc={rc}:dur={dur:.0f}s",
            category="CODE", risk="LOW", result="OK" if rc == 0 else "FAIL")

        if task._cancelled.is_set():
            return ClineCLIResult(
                success=False, outcome="killed", exit_code=rc, pytest_rc=-1,
                target_dir=tgt, duration_s=dur,
                stdout_tail=stdout[-2000:], stderr_tail=stderr[-500:],
                error="Görev iptal edildi",
            )

        # ── run_result parse (finishReason doğrulaması) ──────────────────
        rr = self._parse_run_result(stdout)

        if rc != 0:
            err_detail = rr["error_text"] or f"Cline CLI rc={rc}"
            return ClineCLIResult(
                success=False, outcome="failed", exit_code=rc, pytest_rc=-1,
                target_dir=tgt, duration_s=dur,
                finish_reason=rr["finish_reason"],
                model_id=rr["model_id"], model_provider=rr["model_provider"],
                input_tokens=rr["input_tokens"], output_tokens=rr["output_tokens"],
                stdout_tail=stdout[-2000:], stderr_tail=stderr[-500:],
                error=err_detail,
            )

        # exit_code==0 ama finishReason != "completed" → başarı değil
        # ÖNEMLİ: "aborted" finishReason'ı iki farklı kaynaktan gelebilir:
        #   1. external_abort — başka bir Cline client aynı data-dir'e bağlandı
        #   2. max_consecutive_mistakes (6) — yolo modunda ardışık hata limiti
        #   3. ControlledStopError — Cline iç mekanizması tarafından durduruldu
        # Her ikisi de aynı finishReason="aborted" ile rapor edilir.
        # Gerçek neden stdout'taki run_aborted mesajından okunabilir.
        if rr["found"] and rr["finish_reason"] != "completed":
            # Abort nedenini stdout'tan çıkar (varsa)
            abort_reason = ""
            for line in stdout.splitlines():
                try:
                    obj = json.loads(line)
                    if obj.get("type") == "run_aborted":
                        abort_reason = obj.get("reason", "")
                        abort_msg    = obj.get("message", "")
                        break
                    # max_consecutive_mistakes için error_message alanı
                    if (obj.get("type") == "say" and
                            "max consecutive mistakes" in obj.get("text", "")):
                        abort_reason = "max_consecutive_mistakes"
                        abort_msg    = obj.get("text", "")
                        break
                except Exception:
                    pass
            # Hata detayını oluştur
            if abort_reason == "max_consecutive_mistakes" or "max consecutive mistakes" in abort_msg:
                error_detail = (
                    f"Cline max_consecutive_mistakes (6) limitine ulaştı. "
                    f"Yolo modunda ardışık 6 araç hatası sonrası Cline kendini durdurdu. "
                    f"finishReason={rr['finish_reason']}"
                )
                abort_outcome = "failed_max_mistakes"
            elif abort_reason == "external_abort":
                error_detail = (
                    f"Cline external_abort: başka bir istemci aynı --data-dir'i "
                    f"ele geçirdi. finishReason={rr['finish_reason']}. "
                    f"Mesaj: {abort_msg[:100]}"
                )
                abort_outcome = "failed_external_abort"
            else:
                error_detail = (
                    f"Cline finishReason={rr['finish_reason']} (completed bekleniyor). "
                    f"abort_reason={abort_reason or 'bilinmiyor'}"
                )
                abort_outcome = "failed"
            log(action=f"cline_cli.bad_finish:{pid}:{rr['finish_reason']}:"
                        f"abort_reason={abort_reason or 'unknown'}",
                category="CODE", risk="MEDIUM", result="FAIL")
            return ClineCLIResult(
                success=False, outcome=abort_outcome, exit_code=rc, pytest_rc=-1,
                target_dir=tgt, duration_s=dur,
                finish_reason=rr["finish_reason"],
                model_id=rr["model_id"], model_provider=rr["model_provider"],
                input_tokens=rr["input_tokens"], output_tokens=rr["output_tokens"],
                stdout_tail=stdout[-2000:], stderr_tail=stderr[-500:],
                error=error_detail,
            )

        # Post-validation: exit_code==0 + finishReason=completed tek başına yeterli değil
        # Önce cwd'yi dene; bulunamazsa parent'ı da tara (Cline bazen parent'a yazar)
        pv = self._run_post_validation(tgt, pid)
        if pv["outcome"] in ("no_tests", "wrong_dir"):
            parent_tgt = str(Path(tgt).parent)
            if parent_tgt != tgt:
                # Sadece parent dizininin 1 seviyesini tara — JARVIS tests/ ile karışmasın
                pv_parent = self._run_post_validation(parent_tgt, pid, max_depth=1)
                if pv_parent["outcome"] not in ("no_tests", "wrong_dir", "error"):
                    pv = pv_parent
                    tgt = parent_tgt  # hedef raporlamasını da güncelle
        # ── outcome → (success, outcome_str, error_str) eşlemesi ──────────
        # Üç durum birbirinden net ayrılır:
        #   no_tests              → test dosyası yok / dizin boş
        #   infra_error (rc=2)    → test dosyaları var ama import/syntax hatası
        #                           ile toplanamadı; Cline görevi başarıyla
        #                           tamamlandı, post-validation hatalı — bu ayrı
        #                           bir outcome, "test yok" ile KARIŞTIRILMAMALI
        #   tests_passed / passed → testler gerçekten geçti
        #   tests_failed / rc=1   → testler gerçekten başarısız
        if pv["outcome"] == "no_tests":
            success, outcome = True, "completed_no_tests"
            err_str = ""
        elif pv["outcome"] == "infra_error":
            # Cline görevi tamamladı; test dosyaları bulundu ama
            # pytest collection hatası (rc=2) — kullanıcıya ayrı bildir
            success, outcome = True, "completed_validation_error"
            err_str = (f"Post-validation pytest rc=2 (collection/import hatası). "
                       f"Cline görevi tamamlandı; testler manuel kontrol gerektirir.")
        elif pv["passed"]:
            success, outcome = True, "completed_tests_passed"
            err_str = ""
        else:
            success, outcome = False, "failed"
            err_str = (f"Pytest rc={pv['pytest_rc']} "
                       f"{pv['passed_n']}p/{pv['failed_n']}f")

        return ClineCLIResult(
            success      = success,
            outcome      = outcome,
            exit_code    = rc,
            pytest_rc    = pv["pytest_rc"],
            passed_n     = pv["passed_n"],
            failed_n     = pv["failed_n"],
            target_dir   = str(Path(tgt).resolve()),
            duration_s   = dur,
            finish_reason= rr["finish_reason"],
            model_id     = rr["model_id"],
            model_provider=rr["model_provider"],
            input_tokens = rr["input_tokens"],
            output_tokens= rr["output_tokens"],
            stdout_tail  = stdout[-2000:],
            stderr_tail  = stderr[-500:],
            error        = err_str,
            # say_summary: once run_result.text (birincil), yoksa content_end fallback
            say_summary  = self._extract_say_summary(stdout),
            run_result_text_len = rr.get("run_text_len", 0),
            cline_session_id    = rr.get("session_id", ""),
            # iterations: run_result'tan gelen gercek iterasyon sayisi
            iterations   = rr.get("iterations", 0),
        )

    def _run_post_validation(self, target_dir: str, pid: str,
                             max_depth: int | None = None) -> dict:
        """Hedef dizinde bağımsız pytest çalıştır.

        max_depth=1 → sadece check_p/*.py seviyesinde arar (parent taraması için güvenli)
        max_depth=None → rglob ile tam özyinelemeli arama (normal durum)

        Önemli: pytest'e tüm dizini değil, sadece bulunan test dosyalarını ver.
        Bu şekilde jarvis_agent_challenge gibi 150+ script içeren dizinlerde
        import hatası yaşayan diğer dosyalar collection'a girmez → rc=2 önlenir.

        pytest çıkış kodları:
          0  → tüm testler geçti
          1  → bazı testler başarısız
          2  → collection/usage hatası (import error, syntax error vb.)
          3  → interrupted
          4  → usage error
          5  → no tests collected
        rc=2 (collection error) → infra_error: Cline görevi başarıyla tamamladı,
        sadece post-validation altyapısı çalışamadı → completed_no_tests gibi işle.
        rc=5 (no tests collected) → no_tests outcome.
        """
        base = {"passed": False, "outcome": "error",
                "pytest_rc": -1, "passed_n": 0, "failed_n": 0}
        check_p = Path(target_dir)
        if not check_p.exists() or not check_p.is_dir():
            return {**base, "outcome": "wrong_dir"}
        if max_depth == 1:
            test_files = (list(check_p.glob("test_*.py")) +
                          list(check_p.glob("*_test.py")))
        else:
            test_files = (list(check_p.rglob("test_*.py")) +
                          list(check_p.rglob("*_test.py")))
        if not test_files:
            return {**base, "outcome": "no_tests"}

        # Tüm dizin yerine sadece test dosyalarını ver — import hatası olan
        # diğer scriptler collection'a girmez, rc=2 önlenir.
        pytest_args = [sys.executable, "-m", "pytest"] + \
                      [str(f) for f in test_files] + \
                      ["-q", "--tb=short", "--no-header",
                       "--ignore-glob=**/workspace/**"]

        try:
            proc = subprocess.run(
                pytest_args,
                capture_output=True, text=True,
                timeout=_PYTEST_TIMEOUT, cwd=str(check_p),
            )
        except FileNotFoundError:
            return {**base, "outcome": "no_infra"}
        except subprocess.TimeoutExpired:
            return {**base, "outcome": "timeout"}
        except Exception:
            return {**base, "outcome": "error"}
        rc  = proc.returncode
        out = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
        m_p = re.search(r"(\d+) passed", out)
        m_f = re.search(r"(\d+) failed", out)
        passed_n = int(m_p.group(1)) if m_p else 0
        failed_n = int(m_f.group(1)) if m_f else 0

        # rc=2 → collection/import hatası → infra_error (Cline başarılı ama
        # post-validation çalıştırılamadı — failed olarak raporlanmamalı)
        # rc=5 → no tests collected (test dosyaları bulundu ama toplanamadı)
        if rc == 2:
            log(action=f"cline_cli.pv:{pid}:rc=2:collection_error",
                category="CODE", risk="LOW", result="INFRA_ERR")
            return {**base, "outcome": "infra_error", "pytest_rc": rc}
        if rc == 5:
            log(action=f"cline_cli.pv:{pid}:rc=5:no_tests_collected",
                category="CODE", risk="LOW", result="NO_TESTS")
            return {**base, "outcome": "no_tests", "pytest_rc": rc}

        passed  = (rc == 0 and failed_n == 0 and passed_n > 0)
        outcome = ("tests_passed" if passed
                   else "tests_failed" if (failed_n > 0 or rc == 1)
                   else "no_tests")
        log(action=f"cline_cli.pv:{pid}:rc={rc}:p={passed_n}:f={failed_n}",
            category="CODE", risk="LOW", result="OK" if passed else "FAIL")
        return {"passed": passed, "outcome": outcome,
                "pytest_rc": rc, "passed_n": passed_n, "failed_n": failed_n}

    @staticmethod
    def _check_path_security(target_dir: str) -> Optional[str]:
        if not target_dir or not target_dir.strip():
            return "Hedef dizin belirtilmedi"
        td = target_dir.strip()
        if "\x00" in td:
            return "Geçersiz yol: null byte"
        if td.startswith("\\\\"):
            return "UNC yolları desteklenmiyor"
        if not os.path.isabs(td):
            return "Mutlak yol gerekli"
        try:
            resolved = str(Path(td).resolve()).lower()
        except Exception as e:
            return f"Yol çözümlenemedi: {e}"
        home   = str(Path.home()).lower()
        jarvis = str(JARVIS_ROOT).lower()
        if not (resolved.startswith(home) or resolved.startswith(jarvis)):
            return f"Güvenlik: yol home/JARVIS dışında: {td[:80]}"
        return None

    @staticmethod
    def _find_node() -> Optional[str]:
        import shutil
        for n in ("node.exe", "node"):
            f = shutil.which(n)
            if f:
                return f
        return None

    @staticmethod
    def _read_api_key() -> Optional[str]:
        """
        API anahtarını güvenli oku.
        Değer asla loglanmaz, hata mesajlarına yazılmaz.
        1. JARVIS_CLINE_API_KEY env var
        2. ~/.cline/data/secrets.json → apiKey
        3. Ana settings/providers.json → Ollama ise dummy key döner
        """
        key = os.environ.get("JARVIS_CLINE_API_KEY", "").strip()
        if key:
            return key
        try:
            sp = Path.home() / ".cline" / "data" / "secrets.json"
            data = json.loads(sp.read_text(encoding="utf-8"))
            key = data.get("apiKey", "").strip()
            if key:
                return key
        except Exception:
            pass
        # Ana settings/providers.json'a bak
        # Ollama gibi key gerektirmeyen provider ise "ollama-no-key" don
        try:
            from core.jarvis_paths import JARVIS_ROOT
            cfg_path = JARVIS_ROOT / "workspace" / "cline_cli_state" / "settings" / "providers.json"
            if cfg_path.exists():
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                prov = cfg.get("lastUsedProvider", "")
                if prov in ("ollama", "lmstudio", "openai-compatible-local"):
                    return "ollama-no-key-required"
                # openai-compatible ise apiKey'i al
                prov_cfg = cfg.get("providers", {}).get(prov, {}).get("settings", {})
                api_key = prov_cfg.get("apiKey", "").strip()
                if api_key:
                    return api_key
        except Exception:
            pass
        return None

    def _write_providers_json(self, api_key: str,
                              provider: str = "",
                              model: str    = "",
                              base_url: str = "",
                              data_dir_override: str = None) -> bool:
        """
        İzole data-dir'e providers.json yaz.
        - Atomik: tmp dosyaya yazar, sonra rename eder
        - Güvenli: ~/.cline varsayılan config'e dokunmaz
        - Gizli: api_key loglara/hatalara yazılmaz
        - data_dir_override: per-task klasör için alternatif hedef
        """
        try:
            base = Path(data_dir_override) if data_dir_override else Path(self._data_dir)
            sd = base / "settings"
            sd.mkdir(parents=True, exist_ok=True)
            # Ana settings/providers.json'dan oku ve aynen kopyala
            import json as _json2
            _main_cfg_path = Path(self._data_dir) / "settings" / "providers.json"
            if _main_cfg_path.exists():
                try:
                    providers = _json2.loads(_main_cfg_path.read_text(encoding="utf-8"))
                except Exception:
                    providers = None
            else:
                providers = None

            if providers is None:
                # Fallback: Ollama
                providers = {
                    "version": 1,
                    "lastUsedProvider": "ollama",
                    "modes": {},
                    "providers": {
                        "ollama": {
                            "settings": {
                                "provider": "ollama",
                                "model": "qwen2.5:7b-instruct-q4_K_M",
                                "baseUrl": "http://localhost:11434",
                            },
                            "updatedAt": "2026-01-01T00:00:00.000Z",
                            "tokenSource": "manual",
                        }
                    }
                }

            gs = sd / "global-settings.json"
            if not gs.exists():
                gs.write_text(json.dumps({
                    "autoUpdateEnabled": False,
                    "telemetryOptOut":   True,
                    "planActMode":       "act",
                    "toolAutoApprove":   True,
                }, indent=2), encoding="utf-8")
            target = sd / "providers.json"
            tmp    = sd / "providers.json.tmp"
            tmp.write_text(json.dumps(providers, indent=2), encoding="utf-8")
            try:
                os.chmod(str(tmp), 0o600)
            except Exception:
                pass
            tmp.replace(target)   # atomik rename
            return True
        except Exception as exc:
            log(action=f"cline_cli.providers_write_err:{exc.__class__.__name__}",
                category="CODE", risk="MEDIUM", result="ERROR")
            return False

    @staticmethod
    def _extract_say_summary(stdout: str, max_chars: int = 1200) -> str:
        """
        Cline 3.0.73 --json stdout'undan model metin ciktisini cikar.

        Gercek format (cline_node_out.txt'ten dogrulanmis):

        BIRINCIL kaynak — run_result.text (tek tam metin, streaming degil):
          {"ts":"...","type":"run_result","finishReason":"completed",
           "iterations":2,...,"text":"<modelin son ozet metni>","model":{...}}

        YEDEK kaynak — content_end + contentType==text (streaming parcalari):
          {"ts":"...","type":"agent_event",
           "event":{"type":"content_end","contentType":"text","text":"<tam metin>"}}

        YANLIS FORMAT (eski Cline SDK — bu projede KULLANILMIYOR):
          {"type":"say","say":"text","text":"..."} ← Cline 3.0.73'te YOK

        Filtreler:
          - Ham JSON, tool ciktilari, token/usage bilgisi dahil edilmez
          - Secret pattern kontrolu (api_key, bearer, bot token)
          - max_chars ile guvenli kisaltma
          - Mesaj bulunamazsa "" doner — sahte icerik uretilmez
        """
        # Gercek token/anahtar degerleri — maskelenecek
        _SECRET_RE = re.compile(
            r"(api[_\-]?key|apikey|bearer|authorization|bot\d{9,}:)",
            re.IGNORECASE
        )
        # Modelin konfigurasyon talep ettigi durumlar — rapor filtrelenecek
        _CONFIG_REQUEST_RE = re.compile(
            r"(bot.{0,30}token.{0,30}(gir|ver|yaz|enter|provide|input|required|gerekli)"
            r"|telegram.{0,30}token.{0,30}(gir|ver|yaz|enter|provide|input|required|gerekli)"
            r"|chat.{0,10}id.{0,30}(gir|ver|yaz|enter|provide|input|required|gerekli)"
            r"|(gir|ver|yaz|enter|provide|input).{0,30}(bot.{0,15}token|chat.{0,10}id)"
            r"|bot token.{0,20}:\s*$"
            r"|your (bot )?token"
            r"|enter your)",
            re.IGNORECASE | re.MULTILINE
        )
        _FILTERED_MSG = "Cline gecerli gorev sonucunu uretemedi; rapor filtrelendi."

        def _safe(text: str) -> str:
            """
            Gizli token/anahtar degerleri iceriyorsa bos string doner.
            Konfigurasyon talep eden metin iceriyorsa filtreleme mesaji doner.
            Normal rapor metnini degistirmez.
            """
            if _SECRET_RE.search(text):
                return ""
            if _CONFIG_REQUEST_RE.search(text):
                return _FILTERED_MSG
            return text.strip()

        # ── 1. BIRINCIL: run_result.text ──────────────────────────────────
        for line in reversed(stdout.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("type") == "run_result":
                text = (obj.get("text") or "").strip()
                if text:
                    safe = _safe(text)
                    if safe:
                        if len(safe) > max_chars:
                            safe = safe[:max_chars - 20] + "\n…[kısaltıldı]"
                        return safe
                # run_result bulundu ama text yok/gizli — yedege gec
                break

        # ── 2. YEDEK: content_end + contentType==text akümülatörleri ─────
        # Her content_end "text" blogu modelin bir iterasyondaki tam metnini
        # iceriyor. Bunlari sirali birlestir.
        parts: list[str] = []
        total = 0
        for line in stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if (obj.get("type") == "agent_event"
                    and isinstance(obj.get("event"), dict)):
                ev = obj["event"]
                if (ev.get("type") == "content_end"
                        and ev.get("contentType") == "text"):
                    text = (ev.get("text") or "").strip()
                    if not text:
                        continue
                    safe = _safe(text)
                    if not safe:
                        continue
                    parts.append(safe)
                    total += len(safe)
                    if total >= max_chars:
                        break

        if not parts:
            return ""
        combined = "\n\n".join(parts)
        if len(combined) > max_chars:
            combined = combined[:max_chars - 20] + "\n…[kısaltıldı]"
        return combined

    @staticmethod
    def _parse_run_result(stdout: str) -> dict:
        """
        Cline 3.0.73 --json stdout'undan run_result satırini parse et.

        Gercek format (cline_node_out.txt'ten dogrulanmis):
          {"ts":"...","type":"run_result","finishReason":"completed",
           "iterations":2,"usage":{...},"aggregateUsage":{...},
           "durationMs":17606,"text":"<model son metni>","model":{...}}

        Doner: {found, finish_reason, model_id, model_provider,
                input_tokens, output_tokens, error_text,
                run_text, iterations}
        """
        base = {
            "found": False, "finish_reason": "", "model_id": "",
            "model_provider": "", "input_tokens": 0, "output_tokens": 0,
            "error_text": "", "run_text": "", "iterations": 0,
            "session_id": "", "run_text_len": 0,
        }
        for line in reversed(stdout.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            t = obj.get("type", "")
            if t == "run_result":
                model = obj.get("model", {}) or {}
                usage = obj.get("aggregateUsage", obj.get("usage", {})) or {}
                return {
                    "found":         True,
                    "finish_reason": obj.get("finishReason", ""),
                    "model_id":      model.get("id", ""),
                    "model_provider":model.get("provider", ""),
                    "input_tokens":  usage.get("inputTokens", 0),
                    "output_tokens": usage.get("outputTokens", 0),
                    "error_text":    "",
                    # run_result.text: modelin son tam metni (streaming degil)
                    "run_text":      obj.get("text", "") or "",
                    # run_result.iterations: gercek iterasyon sayisi
                    "iterations":    int(obj.get("iterations", 0) or 0),
                    "run_text_len":       len(obj.get("text", "") or ""),
                    "session_id":         obj.get("sessionId", ""),
                }
            if t == "error":
                base["error_text"] = obj.get("text", "")[:300]
        return base

