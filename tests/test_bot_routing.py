"""
Telegram bot mesaj yönlendirme regression testleri.
jarvis_telegram_bot.py routing mantığını gerçek API olmadan test eder.
"""
from __future__ import annotations
import pathlib as _pl_home
_JR = _pl_home.Path(__file__).resolve().parents[1].as_posix()   # JARVIS root (posix)
_JRW = str(_pl_home.Path(__file__).resolve().parents[1])        # JARVIS root (windows)
_HOME = _pl_home.Path.home().as_posix()
_HOMEW = str(_pl_home.Path.home())

import pytest, sys, os
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

TEST_CHAT_ID  = "123456789"
TEST_TOKEN    = "test_token_fake_routing"


@pytest.fixture(autouse=True)
def reset_active_mission():
    """Her test için bot modülünü izole et — env var'ları bozma."""
    import jarvis_telegram_bot as bot
    # Gerçek değerleri sakla
    orig_chat_id = bot._CHAT_ID
    orig_token   = bot._TOKEN
    # Test için fake değer set et (modül attribute'u — env var'ı değil)
    bot._CHAT_ID = TEST_CHAT_ID
    bot._TOKEN   = TEST_TOKEN
    bot._active_mission_id = None
    yield
    # Geri yükle
    bot._CHAT_ID = orig_chat_id
    bot._TOKEN   = orig_token
    bot._active_mission_id = None


@pytest.fixture()
def mock_send():
    with patch("jarvis_telegram_bot._send") as m:
        m.return_value = 42
        yield m


@pytest.fixture(autouse=True)
def mock_claude_task():
    """Plain text goes to Claude Code; never start a real agent from a test."""
    with patch("jarvis_telegram_bot._handle_claude_task") as m:
        yield m


@pytest.fixture()
def mock_mission_thread():
    with patch("jarvis_telegram_bot._start_mission_thread") as m:
        yield m


def _make_update(text: str, chat_id: str = "123456789", update_id: int = 1):
    return {"update_id": update_id,
            "message": {"chat": {"id": int(chat_id)}, "text": text}}


def _route(update, send_mock, mission_mock=None):
    import jarvis_telegram_bot as bot
    msg     = update.get("message", {})
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text    = (msg.get("text") or "").strip()
    if not bot._is_authorized(chat_id):
        return "UNAUTHORIZED"
    if not text:
        return "EMPTY_IGNORED"
    if text.startswith("/"):
        first = text.split()[0].split("@")[0].lower()
        if first == "/project":
            bot._handle_project_start(chat_id, text)
            return "PROJECT_START"
        elif first in bot.COMMANDS:
            bot.COMMANDS[first](chat_id)
            return f"CMD:{first}"
        else:
            bot._handle_unknown_cmd(chat_id, first)
            return f"UNKNOWN_CMD:{first}"
    else:
        bot._handle_plain_text(chat_id, text)
        return "PLAIN_TEXT"


class TestMessageRouting:

    def test_plain_text_goes_to_claude(self, mock_send, mock_claude_task):
        upd = _make_update("Python hesap makinesi yaz")
        result = _route(upd, mock_send)
        assert result == "PLAIN_TEXT"
        mock_claude_task.assert_called_once_with(TEST_CHAT_ID, "Python hesap makinesi yaz")

    def test_durum_command(self, mock_send):
        # COMMANDS dict'i fonksiyon referansı tutuyor — patch yerine send çağrısını doğrula
        result = _route(_make_update("/durum"), mock_send)
        assert result == "CMD:/durum"
        mock_send.assert_called_once()
        sent = mock_send.call_args[0][1]
        # Durum mesajı Türkçe keyword içermeli
        assert any(k in sent for k in ("Durum", "durum", "İlerleme", "TAMAMLANDI",
                                        "ÇALIŞIYOR", "okunamadı", "Telegram"))

    def test_status_alias(self, mock_send):
        result = _route(_make_update("/status"), mock_send)
        assert result == "CMD:/status"
        mock_send.assert_called_once()

    def test_help_command(self, mock_send):
        result = _route(_make_update("/help"), mock_send)
        assert result == "CMD:/help"
        mock_send.assert_called_once()
        sent = mock_send.call_args[0][1]
        assert "/durum" in sent or "durum" in sent.lower()

    def test_unknown_slash_command_shows_turkish_help(self, mock_send):
        result = _route(_make_update("/bilinmeyen_komut"), mock_send)
        assert result == "UNKNOWN_CMD:/bilinmeyen_komut"
        mock_send.assert_called_once()
        sent = mock_send.call_args[0][1]
        assert "Bilinmeyen" in sent or "bilinmeyen" in sent.lower()
        assert "/help" in sent or "durum" in sent.lower()

    def test_empty_message_ignored(self, mock_send, mock_mission_thread):
        result = _route(_make_update(""), mock_send)
        assert result == "EMPTY_IGNORED"
        mock_mission_thread.assert_not_called()
        mock_send.assert_not_called()

    def test_too_short_message_rejected(self, mock_send, mock_claude_task):
        result = _route(_make_update("x"), mock_send)
        assert result == "PLAIN_TEXT"
        mock_claude_task.assert_not_called()
        mock_send.assert_called_once()
        assert "kısa" in mock_send.call_args[0][1].lower()

    def test_project_start_with_quotes(self, mock_send, mock_mission_thread):
        result = _route(_make_update('/project start "hesap makinesi yaz"'), mock_send)
        assert result == "PROJECT_START"
        mock_mission_thread.assert_called_once()
        assert "hesap makinesi" in mock_mission_thread.call_args[0][1]

    def test_project_start_without_quotes(self, mock_send, mock_mission_thread):
        result = _route(_make_update('/project start hesap makinesi yaz'), mock_send)
        assert result == "PROJECT_START"
        mock_mission_thread.assert_called_once()

    def test_unauthorized_chat_ignored(self, mock_send, mock_mission_thread):
        result = _route(_make_update("görev başlat", chat_id="999999999"), mock_send)
        assert result == "UNAUTHORIZED"
        mock_mission_thread.assert_not_called()
        mock_send.assert_not_called()

    def test_at_botname_suffix_stripped(self, mock_send):
        result = _route(_make_update("/durum@JARVISBot"), mock_send)
        assert result == "CMD:/durum"
        mock_send.assert_called_once()

    def test_mission_already_running_blocks_new(self, mock_send):
        """Görev çalışırken yeni görev Türkçe uyarıyla reddedilir."""
        import jarvis_telegram_bot as bot
        bot._active_mission_id = "running_task_abc"
        bot._start_mission_thread("123456789", "yeni görev başlat")
        mock_send.assert_called_once()
        sent = mock_send.call_args[0][1]
        assert "çalışıyor" in sent.lower() or "görev" in sent.lower()

    def test_project_start_empty_rejected(self, mock_send, mock_mission_thread):
        """/project start boş string uyarı verir, görev başlatmaz."""
        import jarvis_telegram_bot as bot
        bot._handle_project_start("123456789", '/project start ""')
        mock_mission_thread.assert_not_called()
        mock_send.assert_called_once()


class TestCommandsDict:

    def test_required_commands_present(self):
        import jarvis_telegram_bot as bot
        for cmd in ("/durum", "/status", "/help", "/start"):
            assert cmd in bot.COMMANDS, f"{cmd} COMMANDS'de yok"

    def test_project_handled_separately(self):
        import jarvis_telegram_bot as bot
        assert "/project" not in bot.COMMANDS

    def test_all_handlers_callable(self):
        import jarvis_telegram_bot as bot
        for cmd, handler in bot.COMMANDS.items():
            assert callable(handler), f"{cmd} handler callable değil"
class TestParseTargetDir:
    """_parse_target_dir() format testleri."""

    def _parse(self, request):
        import sys
        sys.path.insert(0, _JR + "")
        from jarvis_telegram_bot import _parse_target_dir
        return _parse_target_dir(request)

    def test_double_dash_dir(self):
        req, target = self._parse("hesap makinesi yaz --dir " + _HOMEW + "\\projeler\\calc")
        assert target is not None
        assert "calc" in str(target)
        assert "--dir" not in req

    def test_proje_colon(self):
        req, target = self._parse("proje: " + _HOMEW + "\\test kodu yaz")
        assert target is not None
        assert "test" in str(target)

    def test_hedef_klasor_format(self):
        """Format 3: Türkçe doğal dil 'Hedef klasör: ...'"""
        req, target = self._parse(
            "Hedef klasör: " + _HOMEW + "\\projeler\\jarvis_calc_test\n\n"
            "Bu klasörde Python hesap makinesi oluştur."
        )
        assert target is not None, "Hedef klasör: formatı parse edilemedi"
        assert "jarvis_calc_test" in str(target)
        assert "Hedef klasör" not in req

    def test_hedef_dizin_format(self):
        """Format 3 varyant: 'Hedef dizin: ...'"""
        req, target = self._parse("Hedef dizin: " + _HOMEW + "\\projeler\\myproject\nkod yaz")
        assert target is not None
        assert "myproject" in str(target)

    def test_no_dir_returns_none(self):
        req, target = self._parse("hesap makinesi yaz")
        assert target is None
        assert req == "hesap makinesi yaz"

    def test_invalid_path_returns_none(self):
        """Parent dizini yoksa None dönmeli."""
        req, target = self._parse("--dir Z:\\nonexistent\\deep\\path\\that\\cant\\exist")
        assert target is None

    def test_clean_request_after_parse(self):
        """Parse sonrası request temizlenmeli."""
        req, target = self._parse("kod yaz --dir " + _HOMEW + "\\projeler\\calc sonuç ver")
        assert "--dir" not in req
        assert "" + _HOMEW + "\\projeler\\calc" not in req
        assert "kod yaz" in req

