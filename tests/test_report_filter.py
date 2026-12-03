"""
Rapor filtreleme testleri: _SECRET_RE, _CONFIG_REQUEST_RE,
_write_task_result modul kapsami.
Gercek Telegram API cagrilmaz.
"""
from __future__ import annotations
import sys, json, pathlib, unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))


def _run_extract(stdout: str) -> str:
    from core.cline_cli_runner import ClineCLIRunner
    return ClineCLIRunner._extract_say_summary(stdout)


def _rr(text: str) -> str:
    """run_result JSON satiri uretir."""
    obj = {"ts": "2026-01-01T00:00:00Z", "type": "run_result",
           "finishReason": "completed", "iterations": 1, "text": text,
           "model": {"id": "test"}}
    return json.dumps(obj)


class TestSecretREFilter(unittest.TestCase):

    def test_real_bot_token_filtered(self):
        result = _run_extract(_rr("Token: bot123456789:ABCdef_xyz"))
        self.assertEqual(result, "")

    def test_api_key_value_filtered(self):
        result = _run_extract(_rr("api_key=sk-abcdefghijklmn"))
        self.assertEqual(result, "")

    def test_bearer_token_filtered(self):
        result = _run_extract(_rr("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9"))
        self.assertEqual(result, "")

    def test_apikey_no_separator_filtered(self):
        result = _run_extract(_rr("apikey: abc123secret"))
        self.assertEqual(result, "")


class TestConfigRequestFilter(unittest.TestCase):

    def test_bot_token_gir_tr(self):
        result = _run_extract(_rr("Telegram bot token'inizi girin."))
        self.assertIn("filtrelendi", result)

    def test_chat_id_ver_tr(self):
        result = _run_extract(_rr("Lutfen chat id verin."))
        self.assertIn("filtrelendi", result)

    def test_enter_your_token_en(self):
        result = _run_extract(_rr("Please enter your token to continue."))
        self.assertIn("filtrelendi", result)

    def test_your_bot_token_en(self):
        result = _run_extract(_rr("Please provide your bot token."))
        self.assertIn("filtrelendi", result)

    def test_telegram_token_required_en(self):
        result = _run_extract(_rr("Telegram token is required to start."))
        self.assertIn("filtrelendi", result)

    def test_enter_chat_id_en(self):
        result = _run_extract(_rr("Enter chat_id to send messages."))
        self.assertIn("filtrelendi", result)


class TestNormalReportPreserved(unittest.TestCase):

    def test_jwt_token_context_preserved(self):
        text = "JWT token dogrulamasi basarili. Kullanici kimlik dogrulandi."
        result = _run_extract(_rr(text))
        self.assertEqual(result, text.strip())

    def test_normal_coding_report_preserved(self):
        text = "Calculator modulu olusturuldu. add() tamamlandi."
        result = _run_extract(_rr(text))
        self.assertEqual(result, text.strip())

    def test_chat_word_normal_context(self):
        text = "Chat ozelligi aktif. Kullanici arayuzu tamamlandi."
        result = _run_extract(_rr(text))
        self.assertEqual(result, text.strip())

    def test_empty_stdout(self):
        self.assertEqual(_run_extract(""), "")

    def test_no_run_result_line(self):
        stdout = '{"type": "agent_event", "event": {"type": "thinking"}}'
        self.assertEqual(_run_extract(stdout), "")

    def test_token_explanation_preserved(self):
        """'token' yalnizca aciklama amacli kullaniliyor — filtrelenmez."""
        text = "OAuth2 token yenileme mekanizmasi eklendi. 3600 saniye gecerli."
        result = _run_extract(_rr(text))
        self.assertEqual(result, text.strip())


class TestWriteTaskResultModuleScope(unittest.TestCase):

    def test_function_exists_in_module(self):
        import jarvis_telegram_bot as jb
        self.assertTrue(hasattr(jb, "_write_task_result"))

    def test_function_is_callable(self):
        import jarvis_telegram_bot as jb
        self.assertTrue(callable(jb._write_task_result))

    def test_function_is_module_level(self):
        """Modul seviyesinde tanimli — ic fonksiyon degil."""
        import jarvis_telegram_bot as jb
        fn = jb._write_task_result
        self.assertNotIn(
            ".<locals>.", fn.__qualname__,
            f"_write_task_result ic fonksiyon: {fn.__qualname__}"
        )

    def test_has_tr_dir_param(self):
        """_tr_dir parametresi var — test izolasyonu icin."""
        import inspect, jarvis_telegram_bot as jb
        params = inspect.signature(jb._write_task_result).parameters
        self.assertIn("_tr_dir", params)


if __name__ == "__main__":
    unittest.main(verbosity=2)
