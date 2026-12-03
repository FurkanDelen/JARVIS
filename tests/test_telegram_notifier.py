"""
JARVIS — Telegram Notifier Unit Tests
======================================
Gercek Telegram API'ye spam gondermez. _send_raw mock edilir.
"""
import json, os, sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
import core.telegram_notifier as tn

_ENV = {"JARVIS_TELEGRAM_BOT_TOKEN": "tok", "JARVIS_TELEGRAM_CHAT_ID": "123"}


class TestTelegramNotifier(unittest.TestCase):

    def setUp(self):
        self._orig = tn._NOTIF_STATE_FILE
        tmp = Path(__file__).parent / "_test_tmp"
        tmp.mkdir(exist_ok=True)
        tn._NOTIF_STATE_FILE = tmp / "tg_notif_test.json"
        if tn._NOTIF_STATE_FILE.exists():
            tn._NOTIF_STATE_FILE.unlink()

    def tearDown(self):
        tn._NOTIF_STATE_FILE = self._orig

    # 1. Missing credentials
    def test_send_message_no_creds(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("JARVIS_TELEGRAM_BOT_TOKEN", None)
            os.environ.pop("JARVIS_TELEGRAM_CHAT_ID", None)
            self.assertFalse(tn.send_message("test"))

    def test_send_completion_no_creds(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("JARVIS_TELEGRAM_BOT_TOKEN", None)
            os.environ.pop("JARVIS_TELEGRAM_CHAT_ID", None)
            self.assertFalse(tn.send_completion("p1"))

    def test_send_failure_no_creds(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("JARVIS_TELEGRAM_BOT_TOKEN", None)
            os.environ.pop("JARVIS_TELEGRAM_CHAT_ID", None)
            self.assertFalse(tn.send_failure("p1", error="e"))

    def test_send_intervention_no_creds(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("JARVIS_TELEGRAM_BOT_TOKEN", None)
            os.environ.pop("JARVIS_TELEGRAM_CHAT_ID", None)
            self.assertFalse(tn.send_intervention_required("p1"))

    # 2. is_configured / status
    def test_is_configured_false(self):
        with patch.dict(os.environ,
                        {"JARVIS_TELEGRAM_BOT_TOKEN": "",
                         "JARVIS_TELEGRAM_CHAT_ID": ""}):
            self.assertFalse(tn.is_configured())

    def test_is_configured_true(self):
        with patch.dict(os.environ, _ENV):
            self.assertTrue(tn.is_configured())

    def test_status_no_secrets(self):
        with patch.dict(os.environ,
                        {"JARVIS_TELEGRAM_BOT_TOKEN": "super-secret",
                         "JARVIS_TELEGRAM_CHAT_ID": "99999"}):
            s = tn.status()
        self.assertIn("configured", s)
        for v in s.values():
            if isinstance(v, str):
                self.assertNotIn("super-secret", v)
                self.assertNotIn("99999", v)

    # 3. Completion notification
    def test_completion_sent(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=True) as ms:
                result = tn.send_completion(
                    project_id="proj-abc",
                    project_name="Silver Bullet V3",
                    iterations=3,
                )
        self.assertTrue(result)
        ms.assert_called_once()
        msg = ms.call_args[0][2]
        # Türkçe mesaj: "TAMAMLANDI" veya proje ID'si içermeli
        self.assertTrue(
            "TAMAMLANDI" in msg or "COMPLETED" in msg or "proj-abc" in msg,
            f"Expected completion indicator in msg: {msg[:200]}"
        )
        self.assertIn("proj-abc", msg)

    # 4. Failure notification
    def test_failure_sent(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=True) as ms:
                result = tn.send_failure("proj-fail", error="SDK timeout", iteration=2)
        self.assertTrue(result)
        msg = ms.call_args[0][2]
        self.assertIn("FAILED", msg)
        self.assertIn("proj-fail", msg)

    # 5. Intervention notification
    def test_intervention_sent(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=True) as ms:
                result = tn.send_intervention_required(
                    "proj-int", reason="Cannot resolve", iteration=4)
        self.assertTrue(result)
        msg = ms.call_args[0][2]
        # Türkçe mesaj: "MÜDAHALESİ" veya "INTERVENTION" içermeli
        self.assertTrue(
            "MÜDAHALESİ" in msg or "INTERVENTION" in msg or "GEREK" in msg,
            f"Expected intervention indicator in msg: {msg[:200]}"
        )

    # 6. Duplicate prevention
    def test_completion_duplicate(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=True) as ms:
                r1 = tn.send_completion("proj-dup")
                r2 = tn.send_completion("proj-dup")
        self.assertTrue(r1)
        self.assertFalse(r2)
        ms.assert_called_once()

    def test_failure_duplicate(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=True) as ms:
                r1 = tn.send_failure("proj-f2", error="e")
                r2 = tn.send_failure("proj-f2", error="e")
        self.assertTrue(r1)
        self.assertFalse(r2)
        ms.assert_called_once()

    def test_intervention_duplicate(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=True) as ms:
                r1 = tn.send_intervention_required("proj-i2", iteration=3)
                r2 = tn.send_intervention_required("proj-i2", iteration=3)
                r3 = tn.send_intervention_required("proj-i2", iteration=4)
        self.assertTrue(r1)
        self.assertFalse(r2)
        self.assertTrue(r3)
        self.assertEqual(ms.call_count, 2)

    # 7. Network/timeout failure
    def test_network_failure_returns_false(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=False):
                self.assertFalse(tn.send_completion("proj-net"))

    def test_timeout_returns_false(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=False):
                self.assertFalse(tn.send_failure("proj-tmo", error="timeout"))

    # 8. Secret redaction
    def test_redact_api_key(self):
        redacted = tn._redact_secrets("api_key=sk-secret123 caused failure")
        self.assertNotIn("sk-secret123", redacted)
        self.assertIn("REDACTED", redacted)

    def test_redact_password(self):
        redacted = tn._redact_secrets("password=mysecret in config")
        self.assertNotIn("mysecret", redacted)

    def test_safe_truncate_redacts(self):
        result = tn._safe_truncate("token=abc123 is the error")
        self.assertNotIn("abc123", result)

    # 9. State persistence (crash/restart recovery)
    def test_state_persists_to_disk(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=True):
                tn.send_completion("proj-persist")
        self.assertTrue(tn._NOTIF_STATE_FILE.exists())
        state = json.loads(tn._NOTIF_STATE_FILE.read_text())
        self.assertIn("proj-persist:completed", state)

    def test_already_notified_after_restart(self):
        tn._mark_notified("proj-crash", "completed")
        self.assertTrue(tn._already_notified("proj-crash", "completed"))
        self.assertFalse(tn._already_notified("proj-crash", "failed"))

    # 10. Different projects independent
    def test_different_projects_independent(self):
        with patch.dict(os.environ, _ENV):
            with patch.object(tn, "_send_raw", return_value=True) as ms:
                r1 = tn.send_completion("proj-A")
                r2 = tn.send_completion("proj-B")
        self.assertTrue(r1)
        self.assertTrue(r2)
        self.assertEqual(ms.call_count, 2)


class TestTelegramE2E(unittest.TestCase):
    """Gercek Telegram E2E — credentials yoksa SKIP."""

    def test_real_telegram_e2e(self):
        token   = os.environ.get("JARVIS_TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("JARVIS_TELEGRAM_CHAT_ID", "").strip()
        if not token or not chat_id:
            self.skipTest("REAL TELEGRAM E2E = SKIPPED (no credentials)")
        orig = tn._NOTIF_STATE_FILE
        tmp = Path(__file__).parent / "_test_tmp"
        tmp.mkdir(exist_ok=True)
        tn._NOTIF_STATE_FILE = tmp / "e2e_state.json"
        try:
            result = tn.send_message(
                "🧪 JARVIS Telegram E2E Test — otomatik test mesaji."
            )
            self.assertTrue(result, "Telegram mesaji gonderilemedi")
        finally:
            tn._NOTIF_STATE_FILE = orig
            if (tmp / "e2e_state.json").exists():
                (tmp / "e2e_state.json").unlink()


if __name__ == "__main__":
    unittest.main(verbosity=2)
