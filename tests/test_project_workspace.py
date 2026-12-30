"""
Project Workspace Manager regression testleri.
core/project_workspace.py ve bot entegrasyonunu gercek API olmadan test eder.
Gercek kullanici projelerine dokunulmaz — gecici dizinler kullanilir.
"""
from __future__ import annotations
import os, sys, json, tempfile, pathlib, unittest, shutil
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.jarvis_paths import JARVIS_ROOT
import core.project_workspace as pw


def _tmp_project(prefix="jarvis_pw_"):
    return tempfile.mkdtemp(dir=str(Path.home()), prefix=prefix)


# ── 1. Dogrulama ─────────────────────────────────────────────────────────────

class TestValidateProjectDir(unittest.TestCase):

    def test_valid_existing_dir_accepted(self):
        td = _tmp_project()
        try:
            r = pw._validate_project_dir(td)
            self.assertIsNotNone(r)
            self.assertEqual(r.resolve(), Path(td).resolve())
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_missing_dir_is_created_when_parent_exists(self):
        td = _tmp_project()
        try:
            new = Path(td) / "new_project"
            self.assertEqual(pw._validate_project_dir(str(new)), new.resolve())
            self.assertTrue(new.is_dir())
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_missing_parent_rejected(self):
        td = _tmp_project()
        try:
            missing = Path(td) / "missing"
            self.assertIsNone(pw._validate_project_dir(str(missing / "project")))
            self.assertFalse(missing.exists())
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_relative_path_rejected(self):
        self.assertIsNone(pw._validate_project_dir("relative/path"))

    def test_empty_string_rejected(self):
        self.assertIsNone(pw._validate_project_dir(""))

    def test_null_byte_rejected(self):
        self.assertIsNone(pw._validate_project_dir("C:\\path\x00evil"))

    def test_unc_path_rejected(self):
        self.assertIsNone(pw._validate_project_dir(r"\\server\share\path"))

    def test_jarvis_root_rejected(self):
        r = pw._validate_project_dir(str(JARVIS_ROOT))
        self.assertIsNone(r, "JARVIS_ROOT proje dizini olarak kabul edilmemeli")

    def test_jarvis_subdir_rejected(self):
        subdir = str(JARVIS_ROOT / "workspace")
        r = pw._validate_project_dir(subdir)
        self.assertIsNone(r, "JARVIS alt dizini reddedilmeli")

    def test_path_with_spaces_accepted(self):
        td = tempfile.mkdtemp(dir=str(Path.home()), prefix="jarvis pw space ")
        try:
            r = pw._validate_project_dir(td)
            self.assertIsNotNone(r, f"Bosluk iceren yol reddedildi: {td}")
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_quoted_path_stripped(self):
        td = _tmp_project()
        try:
            r = pw._validate_project_dir(f'"{td}"')
            self.assertIsNotNone(r)
        finally:
            shutil.rmtree(td, ignore_errors=True)


# ── 2. Config izolasyon mixin ─────────────────────────────────────────────────

class _IsolatedConfigMixin:
    def setUp(self):
        self._orig_config = pw._CONFIG_FILE
        self._tmp_cfg_dir = tempfile.mkdtemp(prefix="jarvis_pw_cfg_")
        pw._CONFIG_FILE   = Path(self._tmp_cfg_dir) / "workspace.json"
        self._orig_env    = os.environ.pop(pw._ENV_KEY, None)

    def tearDown(self):
        pw._CONFIG_FILE = self._orig_config
        if self._orig_env is not None:
            os.environ[pw._ENV_KEY] = self._orig_env
        shutil.rmtree(self._tmp_cfg_dir, ignore_errors=True)


# ── 3. Set / Get ──────────────────────────────────────────────────────────────

class TestSetGetDefaultProjectDir(_IsolatedConfigMixin, unittest.TestCase):

    def test_set_valid_dir_returns_true(self):
        td = _tmp_project()
        try:
            ok, result = pw.set_default_project_dir(td)
            self.assertTrue(ok, f"Gecerli dizin reddedildi: {result}")
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_set_and_get_roundtrip(self):
        td = _tmp_project()
        try:
            pw.set_default_project_dir(td)
            got = pw.get_default_project_dir()
            self.assertIsNotNone(got)
            self.assertEqual(got.resolve(), Path(td).resolve())
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_set_jarvis_root_rejected(self):
        ok, msg = pw.set_default_project_dir(str(JARVIS_ROOT))
        self.assertFalse(ok)
        self.assertIn("JARVIS", msg)

    def test_set_nonexistent_rejected(self):
        missing = Path.home() / "jarvis_missing_parent_xyz" / "project"
        ok, _ = pw.set_default_project_dir(str(missing))
        self.assertFalse(ok)

    def test_set_empty_rejected(self):
        ok, _ = pw.set_default_project_dir("")
        self.assertFalse(ok)

    def test_get_returns_none_when_nothing_configured(self):
        self.assertIsNone(pw.get_default_project_dir())

    def test_clear_removes_config(self):
        td = _tmp_project()
        try:
            pw.set_default_project_dir(td)
            pw.clear_default_project_dir()
            self.assertIsNone(pw.get_default_project_dir())
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_env_var_takes_priority_over_config(self):
        td_env = _tmp_project("jarvis_env_")
        td_cfg = _tmp_project("jarvis_cfg_")
        try:
            pw.set_default_project_dir(td_cfg)
            os.environ[pw._ENV_KEY] = td_env
            got = pw.get_default_project_dir()
            self.assertIsNotNone(got)
            self.assertEqual(got.resolve(), Path(td_env).resolve())
        finally:
            os.environ.pop(pw._ENV_KEY, None)
            shutil.rmtree(td_env, ignore_errors=True)
            shutil.rmtree(td_cfg, ignore_errors=True)


# ── 4. resolve_run_dir ────────────────────────────────────────────────────────

class TestResolveRunDir(_IsolatedConfigMixin, unittest.TestCase):

    def test_explicit_wins_over_default(self):
        td_e = Path(_tmp_project("jarvis_exp_"))
        td_d = Path(_tmp_project("jarvis_dft_"))
        try:
            pw.set_default_project_dir(str(td_d))
            path, src = pw.resolve_run_dir(td_e, "abc123")
            self.assertEqual(src, "explicit")
            self.assertEqual(path.resolve(), td_e.resolve())
        finally:
            shutil.rmtree(str(td_e), ignore_errors=True)
            shutil.rmtree(str(td_d), ignore_errors=True)

    def test_default_config_used_no_explicit(self):
        td = Path(_tmp_project("jarvis_def_"))
        try:
            pw.set_default_project_dir(str(td))
            path, src = pw.resolve_run_dir(None, "abc123")
            self.assertEqual(src, "default_config")
            self.assertEqual(path.resolve(), td.resolve())
        finally:
            shutil.rmtree(str(td), ignore_errors=True)

    def test_none_when_nothing_configured(self):
        path, src = pw.resolve_run_dir(None, "abc123")
        self.assertIsNone(path)
        self.assertEqual(src, "none")

    def test_requests_without_path_return_none(self):
        path, _ = pw.resolve_run_dir(None, "hesap_makinesi_hash")
        self.assertIsNone(path)

    def test_jarvis_workspace_not_fallback(self):
        path, _ = pw.resolve_run_dir(None, "deadbeef1234")
        self.assertIsNone(path, "JARVIS workspace fallback dondurulmemeli")


# ── 5. workspace_status ───────────────────────────────────────────────────────

class TestWorkspaceStatus(_IsolatedConfigMixin, unittest.TestCase):

    def test_status_has_required_keys(self):
        for k in ("default_project_dir", "source", "vs_code_detection",
                   "vs_code_detection_note", "config_file"):
            self.assertIn(k, pw.workspace_status())

    def test_vs_code_not_implemented(self):
        self.assertEqual(pw.workspace_status()["vs_code_detection"], "not_implemented")

    def test_source_none_unconfigured(self):
        st = pw.workspace_status()
        self.assertEqual(st["source"], "none")
        self.assertIsNone(st["default_project_dir"])

    def test_source_config_file(self):
        td = _tmp_project()
        try:
            pw.set_default_project_dir(td)
            self.assertEqual(pw.workspace_status()["source"], "config_file")
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_source_env_var(self):
        td = _tmp_project()
        try:
            os.environ[pw._ENV_KEY] = td
            self.assertEqual(pw.workspace_status()["source"], "env_var")
        finally:
            os.environ.pop(pw._ENV_KEY, None)
            shutil.rmtree(td, ignore_errors=True)


# ── 6. Bot kaynak kodu kontrolleri ───────────────────────────────────────────

class TestBotWorkspaceIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.src = Path(JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")

    def test_imports_project_workspace(self):
        self.assertIn("project_workspace", self.src)

    def test_uses_resolve_run_dir(self):
        self.assertIn("resolve_run_dir", self.src)

    def test_no_jarvis_workspace_fallback(self):
        self.assertNotIn('"workspace" / req_hash', self.src)

    def test_handles_none_target(self):
        self.assertIn("run_path is None", self.src)

    def test_setproject_routed(self):
        self.assertIn("/setproject", self.src)
        self.assertIn("_handle_setproject", self.src)

    def test_showproject_in_commands(self):
        self.assertIn("/showproject", self.src)

    def test_help_mentions_setproject(self):
        self.assertIn("setproject", self.src)


# ── 7. _handle_setproject handler ────────────────────────────────────────────

class TestBotSetprojectHandler(unittest.TestCase):

    def setUp(self):
        import jarvis_telegram_bot as bot
        self._bot = bot
        self._orig_chat  = bot._CHAT_ID
        self._orig_token = bot._TOKEN
        bot._CHAT_ID = "999"
        bot._TOKEN   = "fake_token"
        self._orig_config = pw._CONFIG_FILE
        self._tmp_cfg = tempfile.mkdtemp(prefix="jarvis_sp_")
        pw._CONFIG_FILE = Path(self._tmp_cfg) / "workspace.json"
        self._orig_env = os.environ.pop(pw._ENV_KEY, None)

    def tearDown(self):
        self._bot._CHAT_ID = self._orig_chat
        self._bot._TOKEN   = self._orig_token
        pw._CONFIG_FILE = self._orig_config
        if self._orig_env is not None:
            os.environ[pw._ENV_KEY] = self._orig_env
        shutil.rmtree(self._tmp_cfg, ignore_errors=True)

    def test_valid_dir_success(self):
        td = _tmp_project()
        try:
            with mock.patch("jarvis_telegram_bot._send", return_value=1) as ms:
                self._bot._handle_setproject("999", f"/setproject {td}")
            self.assertIn("✅", ms.call_args[0][1])
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_invalid_dir_error(self):
        with mock.patch("jarvis_telegram_bot._send", return_value=1) as ms:
            missing = Path.home() / "jarvis_missing_parent_xyz" / "project"
            self._bot._handle_setproject("999", f"/setproject {missing}")
        self.assertIn("❌", ms.call_args[0][1])

    def test_jarvis_root_rejected(self):
        with mock.patch("jarvis_telegram_bot._send", return_value=1) as ms:
            self._bot._handle_setproject("999", f"/setproject {JARVIS_ROOT}")
        self.assertIn("❌", ms.call_args[0][1])

    def test_clear_confirms(self):
        with mock.patch("jarvis_telegram_bot._send", return_value=1) as ms:
            self._bot._handle_setproject("999", "/setproject clear")
        sent = ms.call_args[0][1]
        self.assertTrue("temizlendi" in sent.lower() or "✅" in sent)


# ── 8. No-target guard ───────────────────────────────────────────────────────

class TestMissionNoTargetGuard(_IsolatedConfigMixin, unittest.TestCase):

    def test_no_target_warns_user_cline_not_called(self):
        """
        Hedef yokken bot uyari mesaji gondermeli; ClineCLIRunner.run() CAGRILMAMALI.
        ClineCLIRunner bot'un _run() icinde 'from core... import' ile yuklendiginden
        modül seviyesinde degil runner.run mock'lanir.
        """
        import jarvis_telegram_bot as bot
        orig = bot._CHAT_ID, bot._TOKEN, bot._active_mission_id
        bot._CHAT_ID = "999"; bot._TOKEN = "fake"; bot._active_mission_id = None

        run_called = []

        class FakeRunner:
            def __init__(self, **kw): pass
            def run(self, **kw):
                run_called.append(kw)
                # Minimal gecerli sonuc dondur
                from core.cline_cli_runner import ClineCLIResult
                return ClineCLIResult(success=False, outcome="error",
                                      error="test", exit_code=-1, pytest_rc=-1)

        # task_queue mock — hedef-yok dalinda engellemesin
        from unittest.mock import MagicMock
        fake_tq = MagicMock()
        fake_rec = MagicMock()
        fake_rec.task_id = "mock_task_001"
        fake_tq.enqueue.return_value = fake_rec   # None degil — devam etsin
        fake_tq.start_next.return_value = fake_rec
        fake_tq.finish.return_value = True

        try:
            with mock.patch("jarvis_telegram_bot._send", return_value=1) as ms, \
                 mock.patch("core.task_queue.get_task_queue", return_value=fake_tq):
                import core.cline_cli_runner as cli_mod
                orig_cls = cli_mod.ClineCLIRunner
                cli_mod.ClineCLIRunner = FakeRunner
                try:
                    bot._start_mission_thread("999", "hesap makinesi yaz")
                    import time; time.sleep(0.5)
                finally:
                    cli_mod.ClineCLIRunner = orig_cls

            # ClineCLIRunner.run() cagrilmamali (hedef dizin yok)
            self.assertEqual(run_called, [],
                f"run() cagrilmamali, ancak cagrildi: {run_called}")
            ms.assert_called()
            sent_texts = [c[0][1] for c in ms.call_args_list]
            self.assertTrue(
                any("Hedef dizin" in t or "hedef" in t.lower() for t in sent_texts),
                f"Hedef uyarisi beklendi: {sent_texts}"
            )
        finally:
            bot._CHAT_ID, bot._TOKEN, bot._active_mission_id = orig


if __name__ == "__main__":
    unittest.main()
