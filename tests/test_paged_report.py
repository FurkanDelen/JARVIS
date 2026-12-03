"""
Telegram sayfalama ve raporlama testleri.
Gercek Telegram API'sine baglanmaz.
"""
from __future__ import annotations
import sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

import core.telegram_notifier as tn
from core.telegram_notifier import (
    _split_text, _safe_truncate, _redact_secrets,
    send_completion, _send_paged_report,
)


# ── 1. _split_text ────────────────────────────────────────────────────────────
class TestSplitText(unittest.TestCase):

    def test_short_text_single_chunk(self):
        self.assertEqual(len(_split_text("kisa metin", chunk_size=100)), 1)

    def test_empty_text_returns_empty_list(self):
        self.assertEqual(_split_text(""), [])
        self.assertEqual(_split_text("   "), [])

    def test_long_text_splits_at_newline(self):
        text = "satir1\n" + "satir2\n" * 100
        chunks = _split_text(text, chunk_size=50)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLessEqual(len(c), 70)

    def test_no_newline_forces_hard_cut(self):
        chunks = _split_text("A" * 200, chunk_size=80)
        self.assertGreater(len(chunks), 1)

    def test_all_chunks_nonempty(self):
        text = "\n\n".join(["paragraf" * 10] * 20)
        for c in _split_text(text, chunk_size=100):
            self.assertTrue(c.strip())

    def test_secret_redacted_in_chunks(self):
        text = ("normal metin\n" * 10 +
                "api_key=sk-secret123\n" +
                "daha fazla metin\n" * 10)
        for c in _split_text(text, chunk_size=80):
            self.assertNotIn("sk-secret", c)

    def test_exact_chunk_no_extra(self):
        self.assertEqual(len(_split_text("X" * 100, chunk_size=100)), 1)

    def test_chunk_plus_one_splits(self):
        chunks = _split_text("A" * 50 + "\n" + "B" * 50, chunk_size=60)
        self.assertGreaterEqual(len(chunks), 2)


# ── 2. _safe_truncate ─────────────────────────────────────────────────────────
class TestSafeTruncate(unittest.TestCase):

    def test_short_unchanged(self):
        self.assertEqual(_safe_truncate("kisa"), "kisa")

    def test_long_truncated_with_notice(self):
        result = _safe_truncate("A" * 5000, max_len=100)
        self.assertLessEqual(len(result), 140)
        self.assertIn("kısaltıldı", result)

    def test_notice_shows_char_count(self):
        result = _safe_truncate("B" * 5000, max_len=100)
        import re
        self.assertRegex(result, r"\d+ karakter kısaltıldı")

    def test_secret_redacted(self):
        result = _safe_truncate("api_key=sk-abc123 " + "X" * 5000, max_len=200)
        self.assertNotIn("sk-abc", result)

    def test_truncation_explicit(self):
        result = _safe_truncate("A" * 5000, max_len=100)
        self.assertIn("kısaltıldı", result)


# ── 3. _send_paged_report ─────────────────────────────────────────────────────
class TestSendPagedReport(unittest.TestCase):

    def test_empty_report_no_send(self):
        with mock.patch("core.telegram_notifier._send_raw") as ms:
            _send_paged_report("t", "c", "p", "")
            ms.assert_not_called()

    def test_whitespace_no_send(self):
        with mock.patch("core.telegram_notifier._send_raw") as ms:
            _send_paged_report("t", "c", "p", "   \n  ")
            ms.assert_not_called()

    def test_short_report_single_message(self):
        with mock.patch("core.telegram_notifier._send_raw", return_value=True) as ms:
            _send_paged_report("t", "c", "pid1", "kisa rapor", chunk_size=3500)
            self.assertEqual(ms.call_count, 1)

    def test_long_report_multiple_messages(self):
        long = "satir\n" * 500
        with mock.patch("core.telegram_notifier._send_raw", return_value=True) as ms:
            _send_paged_report("t", "c", "pid2", long, chunk_size=200)
            self.assertGreater(ms.call_count, 1)

    def test_each_page_has_project_id(self):
        sent = []
        with mock.patch("core.telegram_notifier._send_raw",
                        side_effect=lambda t,c,x: sent.append(x) or True):
            _send_paged_report("t", "c", "PID_XYZ", "satir\n" * 500, chunk_size=200)
        for text in sent:
            self.assertIn("PID_XYZ", text)

    def test_pages_numbered_in_order(self):
        sent = []
        with mock.patch("core.telegram_notifier._send_raw",
                        side_effect=lambda t,c,x: sent.append(x) or True):
            _send_paged_report("t", "c", "pid", "satir\n" * 500, chunk_size=200)
        total = len(sent)
        for i, text in enumerate(sent, 1):
            self.assertIn(f"[{i}/{total}]", text)

    def test_failed_send_continues(self):
        count = [0]
        def flaky(t, c, x):
            count[0] += 1
            return count[0] % 2 == 0
        with mock.patch("core.telegram_notifier._send_raw", side_effect=flaky):
            _send_paged_report("t", "c", "pid", "satir\n" * 500, chunk_size=200)
        self.assertGreater(count[0], 1)

    def test_secret_not_in_pages(self):
        report = "Analiz tamam.\napi_key=sk-secret123\nDevam."
        sent = []
        with mock.patch("core.telegram_notifier._send_raw",
                        side_effect=lambda t,c,x: sent.append(x) or True):
            _send_paged_report("t", "c", "pid", report, chunk_size=3500)
        for text in sent:
            self.assertNotIn("sk-secret", text)


# ── 4. send_completion + cline_report ────────────────────────────────────────
class TestSendCompletionWithReport(unittest.TestCase):

    def _mocks(self, already=False, send_ok=True):
        """Patch credentials, notif state, send_raw; sent listesine yazar."""
        self._sent = []
        def cap(t, c, x):
            self._sent.append(x)
            return send_ok
        return (
            mock.patch("core.telegram_notifier._get_credentials",
                       return_value=("tok","cid")),
            mock.patch("core.telegram_notifier._already_notified",
                       return_value=already),
            mock.patch("core.telegram_notifier._mark_notified"),
            mock.patch("core.telegram_notifier._send_raw", side_effect=cap),
        )

    def test_no_report_single_message(self):
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=("t","c")), \
             mock.patch("core.telegram_notifier._already_notified",return_value=False), \
             mock.patch("core.telegram_notifier._mark_notified"), \
             mock.patch("core.telegram_notifier._send_raw",return_value=True) as ms:
            send_completion("p1", cline_report="")
            self.assertEqual(ms.call_count, 1)

    def test_short_report_two_messages(self):
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=("t","c")), \
             mock.patch("core.telegram_notifier._already_notified",return_value=False), \
             mock.patch("core.telegram_notifier._mark_notified"), \
             mock.patch("core.telegram_notifier._send_raw",return_value=True) as ms:
            send_completion("p2", cline_report="Kisa rapor.")
            self.assertEqual(ms.call_count, 2)

    def test_long_report_multiple_messages(self):
        """10_000+ karakterlik rapor birden fazla sayfa olmali (ozet + 2+ rapor sayfasi)."""
        long = "satir metni detayli aciklama\n" * 400  # ~12000 karakter
        sent = []
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=("t","c")), \
             mock.patch("core.telegram_notifier._already_notified",return_value=False), \
             mock.patch("core.telegram_notifier._mark_notified"), \
             mock.patch("core.telegram_notifier._send_raw",
                        side_effect=lambda t,c,x: sent.append(x) or True):
            send_completion("p3", cline_report=long)
        # ozet (1) + en az 2 rapor sayfasi = en az 3 mesaj
        self.assertGreater(len(sent), 2)

    def test_report_not_in_summary_message(self):
        marker = "OZEL_XYZ"
        sent = []
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=("t","c")), \
             mock.patch("core.telegram_notifier._already_notified",return_value=False), \
             mock.patch("core.telegram_notifier._mark_notified"), \
             mock.patch("core.telegram_notifier._send_raw",
                        side_effect=lambda t,c,x: sent.append(x) or True):
            send_completion("p4", cline_report=f"Analiz:\n{marker}")
        self.assertNotIn(marker, sent[0])
        self.assertTrue(any(marker in m for m in sent[1:]))

    def test_no_credentials_returns_false(self):
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=(None,None)):
            self.assertFalse(send_completion("p5", cline_report="r"))

    def test_duplicate_skipped(self):
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=("t","c")), \
             mock.patch("core.telegram_notifier._already_notified",return_value=True), \
             mock.patch("core.telegram_notifier._send_raw") as ms:
            self.assertFalse(send_completion("p6"))
            ms.assert_not_called()

    def test_summary_fail_no_report(self):
        sent = []
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=("t","c")), \
             mock.patch("core.telegram_notifier._already_notified",return_value=False), \
             mock.patch("core.telegram_notifier._mark_notified"), \
             mock.patch("core.telegram_notifier._send_raw",
                        side_effect=lambda t,c,x: sent.append(x) or False):
            result = send_completion("p7", cline_report="rapor")
        self.assertFalse(result)
        self.assertEqual(len(sent), 1)

    def test_summary_has_hint_when_report(self):
        sent = []
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=("t","c")), \
             mock.patch("core.telegram_notifier._already_notified",return_value=False), \
             mock.patch("core.telegram_notifier._mark_notified"), \
             mock.patch("core.telegram_notifier._send_raw",
                        side_effect=lambda t,c,x: sent.append(x) or True):
            send_completion("p8", cline_report="rapor icerigi")
        self.assertIn("aşağıdaki mesajda", sent[0])

    def test_empty_report_no_hint(self):
        sent = []
        with mock.patch("core.telegram_notifier._get_credentials",
                        return_value=("t","c")), \
             mock.patch("core.telegram_notifier._already_notified",return_value=False), \
             mock.patch("core.telegram_notifier._mark_notified"), \
             mock.patch("core.telegram_notifier._send_raw",
                        side_effect=lambda t,c,x: sent.append(x) or True):
            send_completion("p9", cline_report="")
        self.assertNotIn("aşağıdaki mesajda", sent[0])


# ── 5. Bot kaynak kodu kontrolleri ───────────────────────────────────────────
class TestBotReportSource(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from core.jarvis_paths import JARVIS_ROOT
        cls.src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text("utf-8")

    def test_cline_report_param_used(self):
        self.assertIn("cline_report = cline_report", self.src)

    def test_no_model_not_found_message(self):
        self.assertNotIn("model çıktısı bulunamadı", self.src)

    def test_cline_report_from_say_summary(self):
        self.assertIn("cline_report = cli_result.say_summary", self.src)


if __name__ == "__main__":
    unittest.main()
