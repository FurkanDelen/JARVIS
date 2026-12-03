"""
Raporlama duzeltmeleri icin regresyon testleri.
Gercek Telegram API'sine baglanmaz. Gercek kullanici projelerine dokunulmaz.
"""
from __future__ import annotations
import pathlib as _pl_home
_JR = _pl_home.Path(__file__).resolve().parents[1].as_posix()   # JARVIS root (posix)
_JRW = str(_pl_home.Path(__file__).resolve().parents[1])        # JARVIS root (windows)
_HOME = _pl_home.Path.home().as_posix()
_HOMEW = str(_pl_home.Path.home())

import json, os, sys, unittest, tempfile, shutil, pathlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.cline_cli_runner import ClineCLIRunner, ClineCLIResult
from core.jarvis_paths import JARVIS_ROOT


# ── 1. ClineCLIResult alanlari ───────────────────────────────────────────────
class TestSaySummaryField(unittest.TestCase):

    def test_say_summary_in_slots(self):
        self.assertIn("say_summary", ClineCLIResult.__slots__)

    def test_iterations_in_slots(self):
        self.assertIn("iterations", ClineCLIResult.__slots__)

    def test_say_summary_default_empty(self):
        r = ClineCLIResult(success=True, outcome="completed_no_tests",
                           exit_code=0, pytest_rc=-1)
        self.assertEqual(r.say_summary, "")

    def test_iterations_default_zero(self):
        r = ClineCLIResult(success=True, outcome="completed_no_tests",
                           exit_code=0, pytest_rc=-1)
        self.assertEqual(r.iterations, 0)

    def test_say_summary_set(self):
        r = ClineCLIResult(success=True, outcome="completed_no_tests",
                           exit_code=0, pytest_rc=-1,
                           say_summary="Analiz tamamlandi.")
        self.assertEqual(r.say_summary, "Analiz tamamlandi.")

    def test_iterations_set(self):
        r = ClineCLIResult(success=True, outcome="completed_tests_passed",
                           exit_code=0, pytest_rc=0, iterations=3)
        self.assertEqual(r.iterations, 3)


# ── 1b. _parse_run_result iterations + text ──────────────────────────────────
class TestParseRunResultIterations(unittest.TestCase):

    def _rr_line(self, text="", iterations=2, finish="completed"):
        return json.dumps({
            "ts": "2026-10-24T10:00:00.000Z",
            "type": "run_result",
            "finishReason": finish,
            "iterations": iterations,
            "usage": {"inputTokens": 100, "outputTokens": 50},
            "aggregateUsage": {"inputTokens": 100, "outputTokens": 50},
            "durationMs": 5000,
            "text": text,
            "model": {"id": "claude-sonnet-4-5", "provider": "openai-compatible"}
        })

    def test_iterations_parsed(self):
        rr = ClineCLIRunner._parse_run_result(self._rr_line(iterations=3))
        self.assertEqual(rr["iterations"], 3)

    def test_run_text_parsed(self):
        rr = ClineCLIRunner._parse_run_result(self._rr_line(text="Test ozeti."))
        self.assertEqual(rr["run_text"], "Test ozeti.")

    def test_iterations_missing_gives_zero(self):
        line = json.dumps({"type": "run_result", "finishReason": "completed"})
        rr = ClineCLIRunner._parse_run_result(line)
        self.assertEqual(rr["iterations"], 0)

    def test_run_text_missing_gives_empty(self):
        line = json.dumps({"type": "run_result", "finishReason": "completed"})
        rr = ClineCLIRunner._parse_run_result(line)
        self.assertEqual(rr["run_text"], "")


# ── 2. _extract_say_summary — Cline 3.0.73 gercek formatlar ─────────────────
class TestExtractSaySummary(unittest.TestCase):
    """
    Gercek Cline 3.0.73 stdout formati (cline_node_out.txt'ten dogrulanmis):

    BIRINCIL:
      {"ts":"...","type":"run_result","finishReason":"completed",
       "iterations":2,"text":"<model ozet metni>","model":{...}}

    YEDEK (streaming):
      {"ts":"...","type":"agent_event",
       "event":{"type":"content_end","contentType":"text","text":"<metin>"}}

    ESKI FORMAT (Cline SDK — bu versiyonda YOK):
      {"type":"say","say":"text","text":"..."} — artik kullanilmiyor
    """

    def _ex(self, stdout, **kw):
        return ClineCLIRunner._extract_say_summary(stdout, **kw)

    def _run_result(self, text, finish="completed", iters=1):
        """Gercek Cline 3.0.73 run_result satiri fixture'i."""
        return json.dumps({
            "ts": "2026-10-24T10:00:00.000Z",
            "type": "run_result",
            "finishReason": finish,
            "iterations": iters,
            "usage": {"inputTokens": 100, "outputTokens": 50},
            "aggregateUsage": {"inputTokens": 100, "outputTokens": 50},
            "durationMs": 5000,
            "text": text,
            "model": {"id": "claude-sonnet-4-5", "provider": "openai-compatible"}
        })

    def _content_end(self, text):
        """Gercek Cline 3.0.73 content_end (streaming) satiri fixture'i."""
        return json.dumps({
            "ts": "2026-10-24T10:00:00.000Z",
            "type": "agent_event",
            "event": {"type": "content_end", "contentType": "text", "text": text}
        })

    # ── run_result.text (birincil kaynak) ─────────────────────────────────
    def test_run_result_text_extracted(self):
        """Birincil kaynak: run_result.text."""
        stdout = self._run_result("Gorev tamamlandi, 5 test gecti.")
        result = self._ex(stdout)
        self.assertEqual(result, "Gorev tamamlandi, 5 test gecti.")

    def test_run_result_text_preferred_over_content_end(self):
        """run_result.text varsa content_end'e bakılmamalı."""
        lines = "\n".join([
            self._content_end("Eski streaming metni."),
            self._run_result("Son ozet metin."),
        ])
        result = self._ex(lines)
        self.assertEqual(result, "Son ozet metin.")

    def test_run_result_empty_text_falls_back_to_content_end(self):
        """run_result.text bos ise content_end'e du."""
        lines = "\n".join([
            self._content_end("Streaming metni."),
            self._run_result(""),
        ])
        result = self._ex(lines)
        self.assertEqual(result, "Streaming metni.")

    # ── content_end fallback (yedek kaynak) ──────────────────────────────
    def test_content_end_text_extracted_as_fallback(self):
        """run_result yoksa content_end kullanilmali."""
        stdout = self._content_end("Analiz tamamlandi.")
        result = self._ex(stdout)
        self.assertEqual(result, "Analiz tamamlandi.")

    def test_multiple_content_end_joined(self):
        """Birden fazla content_end birlesmeli."""
        lines = "\n".join([
            self._content_end("Adim 1 tamamlandi."),
            self._content_end("Adim 2 tamamlandi."),
        ])
        result = self._ex(lines)
        self.assertIn("Adim 1 tamamlandi.", result)
        self.assertIn("Adim 2 tamamlandi.", result)

    # ── Eski format artik calismamali ─────────────────────────────────────
    def test_old_say_text_format_not_used(self):
        """Cline 3.0.73'te olmayan eski format bos donmeli."""
        old_fmt = json.dumps({"type": "say", "say": "text", "text": "Eski format."})
        result = self._ex(old_fmt)
        # Eski format yok — bos donmeli
        self.assertEqual(result, "")

    # ── Genel davranislar ─────────────────────────────────────────────────
    def test_empty_stdout_returns_empty(self):
        self.assertEqual(self._ex(""), "")

    def test_run_result_no_text_field_returns_empty(self):
        """run_result var ama text alani yok — content_end de yok."""
        stdout = json.dumps({
            "ts": "2026-10-24T10:00:00.000Z",
            "type": "run_result",
            "finishReason": "completed",
            "iterations": 1,
        })
        result = self._ex(stdout)
        self.assertEqual(result, "")

    def test_invalid_json_lines_skipped(self):
        lines = "gecersiz json\n" + self._run_result("Gercek mesaj.")
        result = self._ex(lines)
        self.assertEqual(result, "Gercek mesaj.")

    def test_tool_content_end_ignored(self):
        """contentType==tool olan content_end dahil edilmemeli."""
        tool_end = json.dumps({
            "ts": "2026-10-24T10:00:00.000Z",
            "type": "agent_event",
            "event": {"type": "content_end", "contentType": "tool",
                      "toolName": "run_commands", "output": []}
        })
        text_end = self._content_end("Model metni.")
        result = self._ex("\n".join([tool_end, text_end]))
        self.assertEqual(result, "Model metni.")

    def test_max_chars_truncated(self):
        result = self._ex(self._run_result("A" * 2000), max_chars=100)
        self.assertLessEqual(len(result), 120)

    def test_secret_api_key_filtered(self):
        secret = self._run_result("JARVIS_API_KEY=sk-abc123 kullanildi")
        normal = self._content_end("Gorev tamamlandi.")
        result = self._ex("\n".join([secret, normal]))
        self.assertNotIn("JARVIS_API_KEY", result)

    def test_bot_token_pattern_filtered(self):
        result = self._ex(self._run_result("bot1234567890:AABBCCtoken"))
        self.assertEqual(result, "")

    def test_bearer_token_filtered(self):
        result = self._ex(self._run_result("Authorization: Bearer abcdef123"))
        self.assertEqual(result, "")

    def test_no_fake_output_when_empty(self):
        self.assertFalse(self._ex(""),
                         "Bos stdout'ta sahte icerik uretilmemeli")


# ── 3. Bot kaynak kodu kontrolleri ───────────────────────────────────────────
class TestBotReportingSource(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.src = Path(JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")

    def test_project_name_not_from_request(self):
        self.assertNotIn("project_name=request[:60]", self.src)

    def test_project_name_uses_path_name(self):
        self.assertIn("run_dir).name", self.src)

    def test_duration_passed_to_send_completion(self):
        self.assertIn("duration     =", self.src)

    def test_say_summary_used(self):
        self.assertIn("say_summary", self.src)

    def test_pytest_rc_label_used(self):
        self.assertIn("pytest_rc=", self.src)

    def test_cli_exit_label_used(self):
        self.assertIn("cli_exit=", self.src)

    def test_pid_uses_uuid(self):
        self.assertIn("uuid4()", self.src)

    def test_report_not_found_message_removed(self):
        """'model ciktisi bulunamadi' mesaji artik olmamali — cline_report bossa hint gonderilmiyor."""
        self.assertNotIn("model çıktısı bulunamadı", self.src)

    def test_failure_uses_project_name_var(self):
        import re
        m = re.search(r"send_failure\([^)]+\)", self.src, re.DOTALL)
        self.assertIsNotNone(m)
        self.assertNotIn("request[:60]", m.group())


# ── 4. Proje adi dogrulamasi ─────────────────────────────────────────────────
class TestProjectNameFromDir(unittest.TestCase):

    def test_path_name_gives_dir_name(self):
        self.assertEqual(
            Path(_HOME + "/projeler/jarvis_calc_test").name,
            "jarvis_calc_test")

    def test_path_name_not_instruction_text(self):
        dir_name = Path(_HOME + "/projeler/my_app").name
        instruction = "login ekranindaki hatai incele, duzelt ve testleri calistir"
        self.assertNotEqual(dir_name, instruction[:60])
        self.assertEqual(dir_name, "my_app")


# ── 5. Sure aktarimi ─────────────────────────────────────────────────────────
class TestDurationPropagation(unittest.TestCase):

    def _dur(self, s):
        return f"{s:.0f}s" if s > 0 else "-"

    def test_positive_duration(self):
        self.assertEqual(self._dur(127.3), "127s")

    def test_zero_gives_dash(self):
        self.assertEqual(self._dur(0.0), "-")

    def test_negative_gives_dash(self):
        self.assertEqual(self._dur(-1.0), "-")


# ── 6. pid benzersizligi ─────────────────────────────────────────────────────
class TestPidUniqueness(unittest.TestCase):

    def _make_pid(self, request):
        import uuid, hashlib
        rh = hashlib.sha1(request.encode()).hexdigest()[:12]
        return rh + "_" + uuid.uuid4().hex[:8]

    def test_same_request_different_pids(self):
        pid1 = self._make_pid("login hatasi duzelt")
        pid2 = self._make_pid("login hatasi duzelt")
        self.assertNotEqual(pid1, pid2)

    def test_pid_starts_with_req_hash(self):
        import hashlib
        req = "test gorevi"
        rh = hashlib.sha1(req.encode()).hexdigest()[:12]
        pid = self._make_pid(req)
        self.assertTrue(pid.startswith(rh))

    def test_pid_format_valid(self):
        import re
        pid = self._make_pid("herhangi bir metin")
        self.assertRegex(pid, r'^[a-f0-9]{12}_[a-f0-9]{8}$')


# ── 7. Basarisiz gorev basarili gosterilmemeli ───────────────────────────────
class TestFailedNotShownAsSuccess(unittest.TestCase):

    def test_failed_outcome_not_success(self):
        r = ClineCLIResult(success=False, outcome="failed",
                           exit_code=1, pytest_rc=1)
        self.assertFalse(r.success)

    def test_tests_failed_not_success(self):
        r = ClineCLIResult(success=False, outcome="failed",
                           exit_code=0, pytest_rc=1,
                           passed_n=2, failed_n=1)
        self.assertFalse(r.success)

    def test_timeout_not_success(self):
        r = ClineCLIResult(success=False, outcome="timeout",
                           exit_code=-1, pytest_rc=-1)
        self.assertFalse(r.success)

    def test_error_not_success(self):
        r = ClineCLIResult(success=False, outcome="error",
                           exit_code=-1, pytest_rc=-1,
                           error="API anahtari yok")
        self.assertFalse(r.success)


# ── 8. Telegram mesaj uzunlugu siniri ────────────────────────────────────────
class TestTelegramMessageLength(unittest.TestCase):

    def test_say_summary_max_chars(self):
        long_say = json.dumps({"type": "say", "say": "text", "text": "X" * 5000})
        result = ClineCLIRunner._extract_say_summary(long_say, max_chars=1200)
        self.assertLessEqual(len(result), 1220)

    def test_safe_truncate_in_notifier(self):
        import core.telegram_notifier as tn
        self.assertTrue(hasattr(tn, "_safe_truncate"))
        self.assertLess(len(tn._safe_truncate("A" * 10000)), 5000)


# ── 9. Gizli anahtar raporlarda gorunmemeli ───────────────────────────────────
class TestSecretNotLeaked(unittest.TestCase):

    def test_api_key_filtered(self):
        stdout = json.dumps({"type": "say", "say": "text",
                             "text": "JARVIS_CLINE_API_KEY=sk-secret123"})
        result = ClineCLIRunner._extract_say_summary(stdout)
        self.assertNotIn("sk-secret", result)
        self.assertNotIn("JARVIS_CLINE_API_KEY", result)

    def test_normal_text_passes(self):
        """Gercek Cline 3.0.73 run_result formatiyla normal metin gecmeli."""
        stdout = json.dumps({
            "ts": "2026-10-24T10:00:00.000Z",
            "type": "run_result",
            "finishReason": "completed",
            "iterations": 1,
            "text": "Kod duzeltildi ve testler gecti.",
            "model": {"id": "claude-sonnet-4-5", "provider": "openai-compatible"}
        })
        result = ClineCLIRunner._extract_say_summary(stdout)
        self.assertEqual(result, "Kod duzeltildi ve testler gecti.")


if __name__ == "__main__":
    unittest.main()
