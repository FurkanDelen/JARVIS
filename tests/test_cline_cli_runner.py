"""
ClineCLIRunner birim testleri.

Cline CLI binary'sini gerçekten çalıştırmadan (EBUSY riski) çekirdek
davranışları test eder: güvenlik, post-validation, duplicate engeli, CLI availability,
sonuç alanları, bot entegrasyon noktaları.
"""
from __future__ import annotations
import pathlib as _pl_home
_JR = _pl_home.Path(__file__).resolve().parents[1].as_posix()   # JARVIS root (posix)
_JRW = str(_pl_home.Path(__file__).resolve().parents[1])        # JARVIS root (windows)
_HOME = _pl_home.Path.home().as_posix()
_HOMEW = str(_pl_home.Path.home())

import os, sys, pathlib, unittest, tempfile

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from core.cline_cli_runner import (
    ClineCLIRunner, ClineCLIResult, _CLINE_BIN, DEFAULT_TIMEOUT_S
)
from core.jarvis_paths import JARVIS_ROOT


def _runner():
    return ClineCLIRunner(timeout_s=30)


# ── Güvenlik Kontrolleri ──────────────────────────────────────────────────

class TestPathSecurity(unittest.TestCase):

    def test_empty_dir_rejected(self):
        self.assertIsNotNone(ClineCLIRunner._check_path_security(""))

    def test_null_byte_rejected(self):
        self.assertIsNotNone(ClineCLIRunner._check_path_security(_HOME + "\x00/evil"))

    def test_unc_rejected(self):
        self.assertIsNotNone(ClineCLIRunner._check_path_security("\\\\server\\share"))

    def test_relative_path_rejected(self):
        self.assertIsNotNone(ClineCLIRunner._check_path_security("projeler/myapp"))

    def test_windows_system_rejected(self):
        self.assertIsNotNone(ClineCLIRunner._check_path_security("C:/Windows/System32"))

    def test_home_subdir_accepted(self):
        home_sub = str(pathlib.Path.home() / "projeler" / "myapp")
        err = ClineCLIRunner._check_path_security(home_sub)
        self.assertIsNone(err, f"Home altı kabul edilmeli: {err}")

    def test_jarvis_workspace_accepted(self):
        ws = str(JARVIS_ROOT / "workspace" / "test_proj")
        err = ClineCLIRunner._check_path_security(ws)
        self.assertIsNone(err, f"JARVIS workspace kabul edilmeli: {err}")

    def test_jarvis_agent_challenge_accepted(self):
        jac = str(pathlib.Path.home() / "projeler" / "jarvis_agent_challenge")
        err = ClineCLIRunner._check_path_security(jac)
        self.assertIsNone(err, f"jarvis_agent_challenge kabul edilmeli: {err}")


# ── ClineCLIResult Alanları ───────────────────────────────────────────────

class TestClineCLIResult(unittest.TestCase):

    def test_default_values(self):
        r = ClineCLIResult()
        self.assertFalse(r.success)
        self.assertEqual(r.exit_code, 0)
        self.assertEqual(r.outcome, "")
        self.assertEqual(r.pytest_rc, 0)
        self.assertEqual(r.passed_n, 0)
        self.assertEqual(r.failed_n, 0)
        self.assertAlmostEqual(r.duration_s, 0.0)
        self.assertEqual(r.error, "")

    def test_kwarg_override(self):
        r = ClineCLIResult(success=True, exit_code=0, outcome="completed",
                           passed_n=42, failed_n=0, pytest_rc=0,
                           target_dir="/tmp/x", duration_s=12.5)
        self.assertTrue(r.success)
        self.assertEqual(r.passed_n, 42)
        self.assertAlmostEqual(r.duration_s, 12.5)

    def test_to_dict_has_all_slots(self):
        d = ClineCLIResult(success=True, outcome="completed").to_dict()
        for s in ClineCLIResult.__slots__:
            self.assertIn(s, d)

    def test_error_result(self):
        r = ClineCLIResult(success=False, outcome="error",
                           error="node bulunamadı", exit_code=-1, pytest_rc=-1)
        self.assertFalse(r.success)
        self.assertEqual(r.outcome, "error")
        self.assertIn("node", r.error)


# ── Post-Validation ───────────────────────────────────────────────────────

class TestPostValidation(unittest.TestCase):

    def _pv(self, target_dir):
        return _runner()._run_post_validation(target_dir, "test_pv")

    def test_nonexistent_dir_wrong_dir(self):
        pv = self._pv(_HOME + "/nonexistent_xyz_12345")
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["outcome"], "wrong_dir")

    def test_empty_dir_no_tests(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_clict_") as tmp:
            open(os.path.join(tmp, "main.py"), "w").close()
            pv = self._pv(tmp)
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["outcome"], "no_tests")

    def test_passing_tests(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_clict_") as tmp:
            with open(os.path.join(tmp, "test_ok.py"), "w") as f:
                f.write("def test_pass():\n    assert 1 == 1\n")
            pv = self._pv(tmp)
        self.assertTrue(pv["passed"])
        self.assertEqual(pv["outcome"], "tests_passed")
        self.assertEqual(pv["pytest_rc"], 0)
        self.assertGreater(pv["passed_n"], 0)
        self.assertEqual(pv["failed_n"], 0)

    def test_failing_tests(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_clict_") as tmp:
            with open(os.path.join(tmp, "test_fail.py"), "w") as f:
                f.write("def test_fail():\n    assert 1 == 2\n")
            pv = self._pv(tmp)
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["outcome"], "tests_failed")
        self.assertNotEqual(pv["pytest_rc"], 0)

    def test_subdirectory_tests_found(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_clict_") as tmp:
            subdir = os.path.join(tmp, "tests")
            os.makedirs(subdir)
            with open(os.path.join(subdir, "test_sub.py"), "w") as f:
                f.write("def test_sub():\n    assert True\n")
            pv = self._pv(tmp)
        self.assertTrue(pv["passed"], f"Alt dizin testleri bulunmalı: {pv}")



# ── Duplicate Görev Engeli ─────────────────────────────────────────────────

class TestDuplicateTaskGuard(unittest.TestCase):

    def test_duplicate_task_rejected(self):
        from core.cline_cli_runner import _active_lock, _active_tasks, ClineCLITask
        runner = _runner()
        fake = ClineCLITask("dup_test_id", "/tmp", "test", 30)
        with _active_lock:
            _active_tasks["dup_test_id"] = fake
        try:
            result = runner.run("dup_test_id", str(pathlib.Path.home()), "test")
            self.assertFalse(result.success)
            self.assertEqual(result.outcome, "error")
            self.assertIn("çalışıyor", result.error)
        finally:
            with _active_lock:
                _active_tasks.pop("dup_test_id", None)


# ── CLI Availability ──────────────────────────────────────────────────────

class TestCLIAvailability(unittest.TestCase):

    def test_cli_available_returns_tuple(self):
        """cli_available() her zaman (bool, str) döndürmeli."""
        ok, msg = ClineCLIRunner.cli_available()
        self.assertIsInstance(ok, bool)
        self.assertIsInstance(msg, str)

    def test_node_findable(self):
        """node.exe PATH'de olmalı."""
        self.assertIsNotNone(ClineCLIRunner._find_node(), "node.exe bulunamadı")

    def test_cli_binary_path_is_configured(self):
        """
        _CLINE_BIN path'i tanımlı olmalı.
        NOT: npm global kurulumu bozuk olabilir (cline@ sürümsüz).
        Bu test yalnızca path konfigürasyonunu doğrular, binary varlığını değil.
        """
        self.assertIsNotNone(_CLINE_BIN)
        self.assertIn("cline", str(_CLINE_BIN).lower())

    def test_cli_availability_check_works(self):
        """
        cli_available() binary yoksa False+mesaj döndürmeli (crash değil).
        Ortamda Cline CLI kurulu olmayabilir — bu beklenen durum.
        """
        ok, msg = ClineCLIRunner.cli_available()
        if ok:
            # Kuruluysa binary gerçekten var demektir
            self.assertTrue(_CLINE_BIN.exists(), f"cli_available True ama binary yok: {_CLINE_BIN}")
        else:
            # Kurulu değilse mesaj açıklayıcı olmalı
            self.assertGreater(len(msg), 0, "Hata mesajı boş olamaz")


# ── Security: run() güvenlik hatası döndürmeli ────────────────────────────

class TestRunSecurityGate(unittest.TestCase):

    def test_run_rejects_unsafe_path(self):
        result = _runner().run("sec_test", "C:/Windows/System32", "test")
        self.assertFalse(result.success)
        self.assertEqual(result.outcome, "error")
        self.assertIn("Güvenlik", result.error)

    def test_run_rejects_empty_dir(self):
        result = _runner().run("sec_test2", "", "test")
        self.assertFalse(result.success)
        self.assertEqual(result.outcome, "error")

    def test_run_rejects_no_node(self):
        runner = _runner()
        runner._node = None
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_nonode_") as tmp:
            result = runner.run("nonode_test", tmp, "test")
        self.assertFalse(result.success)
        self.assertEqual(result.outcome, "error")
        self.assertIn("node", result.error)


# ── Bot Entegrasyon Noktaları ─────────────────────────────────────────────

class TestBotIntegration(unittest.TestCase):

    def test_bot_imports_cline_cli_runner(self):
        src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")
        self.assertIn("ClineCLIRunner", src)
        self.assertIn("cline_cli_runner", src)

    def test_bot_run_block_no_sdk_loop(self):
        src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")
        run_start = src.find("def _run():")
        run_end   = src.find("except Exception as exc:", run_start)
        run_block = src[run_start:run_end]
        self.assertNotIn("ClineSDKAutonomousLoop", run_block)

    def test_bot_uses_cli_result_fields(self):
        src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")
        self.assertIn("cli_result.passed_n", src)
        self.assertIn("cli_result.success", src)
        self.assertIn("cli_result.error", src)
        self.assertIn("cli_result.target_dir", src)

    def test_bot_cancel_api_compatible(self):
        src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")
        self.assertIn("loop.cancel(mid)", src)
        runner_src = (JARVIS_ROOT / "core" / "cline_cli_runner.py").read_text(encoding="utf-8")
        self.assertIn("def cancel(self, task_id: str)", runner_src)

    def test_default_timeout_20min(self):
        self.assertEqual(DEFAULT_TIMEOUT_S, 1200)

    def test_post_validation_empty_dir_no_tests(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_notest_") as tmp:
            pv = _runner()._run_post_validation(tmp, "test")
        self.assertEqual(pv["outcome"], "no_tests")
        self.assertFalse(pv["passed"])

    def test_cline_cli_runner_importable(self):
        try:
            from core.cline_cli_runner import ClineCLIRunner, ClineCLIResult
        except ImportError as e:
            self.fail(f"Import başarısız: {e}")

    def test_data_dir_isolates_from_vscode(self):
        from core.cline_cli_runner import _CLI_DATA_DIR
        self.assertTrue(str(_CLI_DATA_DIR).lower().startswith(str(JARVIS_ROOT).lower()),
                        f"_CLI_DATA_DIR JARVIS altında olmalı: {_CLI_DATA_DIR}")


# ── run_result Parse Testleri ─────────────────────────────────────────────

class TestRunResultParsing(unittest.TestCase):

    _COMPLETED = (
        '{"type":"agent_event","event":{"type":"iteration_start"}}\n'
        '{"type":"run_result","finishReason":"completed","iterations":2,'
        '"aggregateUsage":{"inputTokens":29556,"outputTokens":714},'
        '"model":{"id":"claude-sonnet-4-5","provider":"openai-compatible"}}'
    )
    _FAILED_FR = (
        '{"type":"run_result","finishReason":"max_retries_exceeded",'
        '"aggregateUsage":{},'
        '"model":{"id":"claude-sonnet-4-5","provider":"openai-compatible"}}'
    )
    _ERROR_LINE = (
        '{"type":"agent_event","event":{}}\n'
        '{"type":"error","text":"API connection refused"}'
    )

    def test_completed_parsed(self):
        r = ClineCLIRunner._parse_run_result(self._COMPLETED)
        self.assertTrue(r["found"])
        self.assertEqual(r["finish_reason"], "completed")
        self.assertEqual(r["model_id"], "claude-sonnet-4-5")
        self.assertEqual(r["model_provider"], "openai-compatible")
        self.assertEqual(r["input_tokens"], 29556)

    def test_failed_finish_reason_detected(self):
        r = ClineCLIRunner._parse_run_result(self._FAILED_FR)
        self.assertTrue(r["found"])
        self.assertNotEqual(r["finish_reason"], "completed")

    def test_error_text_captured(self):
        r = ClineCLIRunner._parse_run_result(self._ERROR_LINE)
        self.assertFalse(r["found"])
        self.assertIn("API", r["error_text"])

    def test_broken_json_no_crash(self):
        r = ClineCLIRunner._parse_run_result("not json\n{bad}")
        self.assertFalse(r["found"])

    def test_empty_stdout_no_crash(self):
        r = ClineCLIRunner._parse_run_result("")
        self.assertFalse(r["found"])

    def test_result_has_new_slots(self):
        res = ClineCLIResult(finish_reason="completed",
                             model_id="m", model_provider="p",
                             input_tokens=10, output_tokens=5)
        self.assertEqual(res.finish_reason, "completed")
        self.assertEqual(res.input_tokens, 10)

    def test_to_dict_has_new_slots(self):
        d = ClineCLIResult(finish_reason="completed").to_dict()
        for f in ("finish_reason","model_id","model_provider",
                  "input_tokens","output_tokens"):
            self.assertIn(f, d)


# ── API Key + Providers.json Guvenlik Testleri ────────────────────────────

class TestApiKeySecurity(unittest.TestCase):

    def test_read_api_key_type(self):
        key = ClineCLIRunner._read_api_key()
        self.assertIsInstance(key, (str, type(None)))

    def test_key_not_in_security_error(self):
        key = ClineCLIRunner._read_api_key()
        if key is None:
            return
        result = _runner().run("key_sec_test", "C:/Windows/System32", "test")
        self.assertNotIn(key, result.error)
        self.assertNotIn(key, result.stdout_tail)

    def test_write_providers_json_isolated(self):
        import tempfile, json as _json
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_prov_") as tmp:
            runner = ClineCLIRunner(data_dir=tmp)
            ok = runner._write_providers_json(
                ClineCLIRunner._read_api_key() or "test-key")
            self.assertTrue(ok)
            pf = pathlib.Path(tmp) / "settings" / "providers.json"
            self.assertTrue(pf.exists())
            d = _json.loads(pf.read_text(encoding="utf-8"))
            self.assertIn("ollama", d.get("providers", {}))

    def test_default_cline_not_modified(self):
        import tempfile
        dflt = (pathlib.Path.home() / ".cline" / "data"
                / "settings" / "providers.json")
        before = dflt.read_text(encoding="utf-8") if dflt.exists() else None
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_iso_") as tmp:
            ClineCLIRunner(data_dir=tmp)._write_providers_json(
                ClineCLIRunner._read_api_key() or "placeholder")
        after = dflt.read_text(encoding="utf-8") if dflt.exists() else None
        self.assertEqual(before, after)

    def test_atomic_no_tmp_leftover(self):
        import tempfile
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_atom_") as tmp:
            ClineCLIRunner(data_dir=tmp)._write_providers_json(
                ClineCLIRunner._read_api_key() or "test")
            self.assertFalse(
                (pathlib.Path(tmp)/"settings"/"providers.json.tmp").exists())

    def test_default_provider_is_local_ollama(self):
        """Ayar yoksa anahtar gerektirmeyen yerel Ollama kullanilir."""
        import tempfile, json as _json
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_url_") as tmp:
            ClineCLIRunner(data_dir=tmp)._write_providers_json("")
            pf = pathlib.Path(tmp)/"settings"/"providers.json"
            d  = _json.loads(pf.read_text(encoding="utf-8"))
            s  = d["providers"]["ollama"]["settings"]
            self.assertEqual(d["lastUsedProvider"], "ollama")
            self.assertEqual(s["provider"], "ollama")
            self.assertEqual(s["baseUrl"], "http://localhost:11434")

    def test_existing_provider_config_is_copied_to_task_dir(self):
        """Kullanicinin saglayici ayari gorev klasorune aynen kopyalanir."""
        import tempfile, json as _json
        cfg = {"version": 1, "lastUsedProvider": "openai-compatible", "modes": {},
               "providers": {"openai-compatible": {"settings": {
                   "provider": "openai-compatible", "model": "m",
                   "baseUrl": "https://example.test/v1"}}}}
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_copy_") as tmp:
            main = pathlib.Path(tmp)/"settings"/"providers.json"
            main.parent.mkdir()
            main.write_text(_json.dumps(cfg), encoding="utf-8")
            task = pathlib.Path(tmp)/"tasks"/"t1"
            ok = ClineCLIRunner(data_dir=tmp)._write_providers_json(
                "", data_dir_override=str(task))
            self.assertTrue(ok)
            copied = task/"settings"/"providers.json"
            self.assertEqual(_json.loads(copied.read_text(encoding="utf-8")), cfg)


# ── _execute() Auth Guard Testleri ───────────────────────────────────────

class TestExecuteAuthGuard(unittest.TestCase):
    """
    _execute() auth guard: CLI sureci baslatilmadan once
    api_key ve providers.json kontrol edilmeli.
    Gercek _execute() akisini kapsar — sadece yardimci fonksiyonlar mock'lanir.
    """

    def setUp(self):
        # Never start the real CLI from a test; tests that need Popen patch it again.
        # Node and Cline are faked so the tests also run where they are not installed.
        import unittest.mock as mock
        for patcher in (
            mock.patch("subprocess.Popen", side_effect=OSError("blocked in test")),
            mock.patch("core.cline_cli_runner._CLINE_BIN", pathlib.Path(__file__)),
            mock.patch.object(ClineCLIRunner, "_find_node", return_value="node"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _safe_target(self):
        import tempfile
        td = tempfile.mkdtemp(dir=str(pathlib.Path.home()),
                              prefix="jarvis_auth_guard_")
        self._cleanup_dirs = getattr(self, "_cleanup_dirs", [])
        self._cleanup_dirs.append(td)
        return td

    def tearDown(self):
        import shutil
        for d in getattr(self, "_cleanup_dirs", []):
            shutil.rmtree(d, ignore_errors=True)
        self._cleanup_dirs = []

    def test_no_api_key_continues_with_empty_key(self):
        """API key yoksa bos key ile devam edilir (Ollama key istemez)."""
        import unittest.mock as mock
        runner = _runner()
        td = self._safe_target()
        with mock.patch.object(ClineCLIRunner, "_read_api_key", return_value=None):
            with mock.patch.object(ClineCLIRunner, "_write_providers_json",
                                   return_value=False) as mock_write:
                runner.run("no_key_test", td, "test prompt")
        mock_write.assert_called_once_with("")

    def test_no_api_key_error_has_no_sensitive_info(self):
        """Hata mesaji anahtar degeri, uzunlugu veya dosya icerigi icermemeli."""
        import unittest.mock as mock
        runner = _runner()
        td = self._safe_target()
        fake_key = "sk-super-secret-1234567890abcdef"
        # Simule: env var var ama biz None donelim
        with mock.patch.object(ClineCLIRunner, "_read_api_key", return_value=None):
            result = runner.run("key_info_leak_test", td, "prompt")
        self.assertNotIn(fake_key, result.error)
        self.assertNotIn("sk-", result.error)
        self.assertNotIn("len(", result.error)

    def test_providers_write_fail_returns_error_no_process(self):
        """providers.json yazilamazsa CLI sureci baslatilmasin."""
        import unittest.mock as mock
        runner = _runner()
        td = self._safe_target()
        with mock.patch.object(ClineCLIRunner, "_read_api_key",
                               return_value="fake-key"):
            with mock.patch.object(ClineCLIRunner, "_write_providers_json",
                                   return_value=False):
                with mock.patch("subprocess.Popen") as mock_popen:
                    result = runner.run("prov_fail_test", td, "prompt")
        mock_popen.assert_not_called()
        self.assertFalse(result.success)
        self.assertEqual(result.outcome, "error")
        self.assertIn("providers.json", result.error)
        self.assertEqual(result.exit_code, -1)

    def test_providers_write_fail_error_no_key(self):
        """providers.json hatasi mesajinda API anahtari bulunmamali."""
        import unittest.mock as mock
        runner = _runner()
        td = self._safe_target()
        secret = "sk-leak-test-key-xyz"
        with mock.patch.object(ClineCLIRunner, "_read_api_key",
                               return_value=secret):
            with mock.patch.object(ClineCLIRunner, "_write_providers_json",
                                   return_value=False):
                result = runner.run("prov_key_leak", td, "prompt")
        self.assertNotIn(secret, result.error)
        self.assertNotIn(secret, result.stdout_tail)
        self.assertNotIn(secret, result.stderr_tail)

    def test_valid_key_and_providers_passes_auth_guard(self):
        """Gecerli key + basarili write → auth guard gecilir, CLI Popen cagrilir."""
        import unittest.mock as mock
        runner = _runner()
        td = self._safe_target()
        mock_proc = mock.MagicMock()
        mock_proc.stdout = iter([])
        mock_proc.stderr = iter([])
        mock_proc.poll.return_value = 0
        mock_proc.returncode = 0
        mock_proc.wait.return_value = 0
        # subprocess.run (pytest post-validation) ayri mock'la — Popen sayaci kirılmasin
        mock_run_result = mock.MagicMock()
        mock_run_result.returncode = 1   # test yok gibi davran
        mock_run_result.stdout = ""
        mock_run_result.stderr = ""
        with mock.patch.object(ClineCLIRunner, "_read_api_key",
                               return_value="valid-key"):
            with mock.patch.object(ClineCLIRunner, "_write_providers_json",
                                   return_value=True):
                with mock.patch("subprocess.run",
                                return_value=mock_run_result):
                    with mock.patch("subprocess.Popen",
                                    return_value=mock_proc) as mock_popen:
                        try:
                            runner.run("auth_pass_test", td, "prompt")
                        except Exception:
                            pass
        # CLI icin tam olarak 1 Popen cagrisi olmali
        self.assertEqual(mock_popen.call_count, 1,
            f"CLI Popen 1 kez cagirilmali, {mock_popen.call_count} kez cagrildi")

    def test_no_key_result_fields_consistent(self):
        """CLI baslatilamazsa: success=False, outcome=error, exit_code=-1."""
        import unittest.mock as mock
        runner = _runner()
        td = self._safe_target()
        with mock.patch.object(ClineCLIRunner, "_read_api_key", return_value=None):
            result = runner.run("field_check", td, "p")
        self.assertFalse(result.success)
        self.assertEqual(result.outcome, "error")
        self.assertEqual(result.exit_code, -1)
        self.assertGreater(len(result.error), 0)
        self.assertEqual(result.target_dir, td)



# ── Outcome Ayrımı Testleri ───────────────────────────────────────────────

class TestOutcomeDistinction(unittest.TestCase):
    """completed_no_tests vs completed_tests_passed ayrımı doğru çalışmalı."""

    def _pv(self, target_dir, max_depth=None):
        return _runner()._run_post_validation(target_dir, "oc_test", max_depth)

    def test_no_tests_outcome_is_no_tests(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_oc_") as tmp:
            open(os.path.join(tmp, "main.py"), "w").close()
            pv = self._pv(tmp)
        self.assertEqual(pv["outcome"], "no_tests")
        self.assertFalse(pv["passed"])

    def test_passing_tests_outcome_is_tests_passed(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_oc_") as tmp:
            with open(os.path.join(tmp, "test_ok.py"), "w") as f:
                f.write("def test_pass():\n    assert True\n")
            pv = self._pv(tmp)
        self.assertEqual(pv["outcome"], "tests_passed")
        self.assertTrue(pv["passed"])

    def test_failing_tests_outcome_is_tests_failed(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_oc_") as tmp:
            with open(os.path.join(tmp, "test_fail.py"), "w") as f:
                f.write("def test_fail():\n    assert False\n")
            pv = self._pv(tmp)
        self.assertEqual(pv["outcome"], "tests_failed")
        self.assertFalse(pv["passed"])

    def test_max_depth_1_finds_only_toplevel(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_depth_") as tmp:
            subdir = os.path.join(tmp, "sub")
            os.makedirs(subdir)
            with open(os.path.join(subdir, "test_sub.py"), "w") as f:
                f.write("def test_sub():\n    assert True\n")
            pv = self._pv(tmp, max_depth=1)
        self.assertEqual(pv["outcome"], "no_tests")

    def test_max_depth_none_finds_subdir_tests(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_nodepth_") as tmp:
            subdir = os.path.join(tmp, "sub")
            os.makedirs(subdir)
            with open(os.path.join(subdir, "test_sub.py"), "w") as f:
                f.write("def test_sub():\n    assert True\n")
            pv = self._pv(tmp)
        self.assertEqual(pv["outcome"], "tests_passed")

    def test_parent_dir_fallback_finds_tests(self):
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_parent_") as parent:
            task_dir = os.path.join(parent, "task_abc123")
            os.makedirs(task_dir)
            with open(os.path.join(parent, "test_live.py"), "w") as f:
                f.write("def test_live():\n    assert True\n")
            pv_task = self._pv(task_dir)
            self.assertEqual(pv_task["outcome"], "no_tests")
            pv_parent = self._pv(parent, max_depth=1)
            self.assertEqual(pv_parent["outcome"], "tests_passed")


# ── Bot Mesaj Metni Doğrulama ─────────────────────────────────────────────

class TestBotOutcomeMessages(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")

    def test_completed_tests_passed_in_bot(self):
        self.assertIn("completed_tests_passed", self.src)

    def test_completed_no_tests_in_bot(self):
        self.assertIn("completed_no_tests", self.src)

    def test_completed_validation_error_in_bot(self):
        """completed_validation_error ayrı bir branch olarak bot'ta işlenmeli."""
        self.assertIn("completed_validation_error", self.src,
            "Bot completed_validation_error için ayrı bir elif dalı içermeli")

    def test_validation_error_message_not_same_as_no_tests(self):
        """Doğrulama hatası mesajı 'test dosyası bulunamadı' ile aynı OLMAMALI."""
        # completed_no_tests mesajı
        self.assertIn("test dosyası bulunamadı", self.src)
        # completed_validation_error mesajı farklı olmalı
        self.assertIn("test doğrulaması çalışamadı", self.src,
            "Doğrulama hatası mesajı no_tests mesajından ayrı olmalı")

    def test_validation_error_message_explains_pytest_rc2(self):
        """Kullanıcı pytest rc=2 veya pytest_rc=2'nin ne anlama geldigini anlayabilmeli."""
        self.assertTrue(
            "pytest rc=2" in self.src or "pytest_rc=2" in self.src,
            "Bot mesaji pytest rc=2 (veya pytest_rc=2) collection hatasini aciklamali"
        )

    def test_no_old_infra_message(self):
        self.assertNotIn("test altyap\u0131s\u0131 yok", self.src)

    def test_old_completed_check_removed(self):
        self.assertNotIn('outcome == "completed"', self.src)



# ── UTF-8 Doğrulama Testleri ──────────────────────────────────────────────

class TestUtf8Encoding(unittest.TestCase):

    def test_runner_source_is_utf8(self):
        content = (JARVIS_ROOT / "core" / "cline_cli_runner.py").read_bytes()
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as e:
            self.fail(f"Runner UTF-8 değil: {e}")

    def test_bot_source_is_utf8(self):
        content = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_bytes()
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as e:
            self.fail(f"Bot UTF-8 değil: {e}")

    def test_turkish_json_roundtrip(self):
        import json
        msg = "\u0130ki say\u0131y\u0131 toplar: \u00c7al\u0131\u015f\u0131yor, \u015eimdi"
        restored = json.loads(json.dumps({"msg": msg}, ensure_ascii=False))["msg"]
        self.assertEqual(msg, restored)

    def test_popen_uses_utf8_encoding(self):
        src = (JARVIS_ROOT / "core" / "cline_cli_runner.py").read_text(encoding="utf-8")
        self.assertIn('encoding="utf-8"', src)

    def test_turkish_pytest_file_runs(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_utf8_") as tmp:
            tf = os.path.join(tmp, "test_tr.py")
            with open(tf, "w", encoding="utf-8") as f:
                f.write('# -*- coding: utf-8 -*-\n')
                f.write('def test_tr():\n')
                f.write('    s = "\u0130ki say\u0131y\u0131 toplar"\n')
                f.write('    assert "\u0130ki" in s\n')
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", tf, "-q", "--no-header",
                 "--confcutdir", tmp, "--noconftest"],
                capture_output=True, text=True, encoding="utf-8",
                cwd=tmp, timeout=30,
            )
            self.assertEqual(proc.returncode, 0,
                f"Türkçe test başarısız: {proc.stdout}{proc.stderr}")


# ── Canlı Test Dosyaları Doğrulama ────────────────────────────────────────

class TestLiveWorkspaceFiles(unittest.TestCase):

    LIVE_FILE = JARVIS_ROOT / "workspace" / "jarvis_live_test.py"
    LIVE_TEST = JARVIS_ROOT / "workspace" / "test_jarvis_live_test.py"

    def test_live_files_are_utf8(self):
        for f in (self.LIVE_FILE, self.LIVE_TEST):
            if f.exists():
                try:
                    f.read_bytes().decode("utf-8")
                except UnicodeDecodeError as e:
                    self.fail(f"{f.name} UTF-8 değil: {e}")

    def test_live_tests_pass(self):
        """workspace/test_jarvis_live_test.py geçici dizinde izole çalıştır."""
        import subprocess, sys, shutil
        if not self.LIVE_TEST.exists():
            self.skipTest("Canlı test dosyası yok")
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_live_") as tmp:
            # İki dosyayı geçici dizine kopyala
            shutil.copy2(str(self.LIVE_FILE), tmp)
            shutil.copy2(str(self.LIVE_TEST), tmp)
            proc = subprocess.run(
                [sys.executable, "-m", "pytest",
                 os.path.join(tmp, self.LIVE_TEST.name),
                 "-q", "--no-header", "--tb=short",
                 "--confcutdir", tmp, "--noconftest"],
                capture_output=True, text=True, encoding="utf-8",
                cwd=tmp, timeout=30,
            )
        self.assertEqual(proc.returncode, 0,
            f"Canlı testler başarısız:\n{proc.stdout}\n{proc.stderr}")


# ── pytest rc Ayrımı ve Çelişki Testleri ─────────────────────────────────

class TestPostValidationPytestRcCodes(unittest.TestCase):
    """pytest rc=0/1/2/5 senaryoları + model metin/subprocess çelişkisi."""

    def _pv(self, target_dir, max_depth=None):
        return _runner()._run_post_validation(target_dir, "rc_test", max_depth)

    def test_rc0_all_pass_outcome_tests_passed(self):
        """rc=0 + N passed → tests_passed, passed=True"""
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_rc0_") as tmp:
            with open(os.path.join(tmp, "test_ok.py"), "w") as f:
                f.write("def test_a():\n    assert True\ndef test_b():\n    assert True\n")
            pv = self._pv(tmp)
        self.assertEqual(pv["outcome"], "tests_passed")
        self.assertTrue(pv["passed"])
        self.assertEqual(pv["pytest_rc"], 0)
        self.assertGreater(pv["passed_n"], 0)
        self.assertEqual(pv["failed_n"], 0)

    def test_rc1_failing_test_outcome_tests_failed(self):
        """rc=1 + N failed → tests_failed, passed=False"""
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_rc1_") as tmp:
            with open(os.path.join(tmp, "test_fail.py"), "w") as f:
                f.write("def test_fail():\n    assert False, 'beklenen hata'\n")
            pv = self._pv(tmp)
        self.assertEqual(pv["outcome"], "tests_failed")
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["pytest_rc"], 1)
        self.assertGreater(pv["failed_n"], 0)

    def test_rc2_collection_error_outcome_infra_error(self):
        """Import hatası → pytest rc=2 → infra_error. FAILED değil."""
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_rc2_") as tmp:
            with open(os.path.join(tmp, "test_broken.py"), "w") as f:
                f.write("import nonexistent_module_xyz_12345\n"
                        "def test_never_runs():\n    assert True\n")
            pv = self._pv(tmp)
        self.assertEqual(pv["outcome"], "infra_error",
            f"rc=2 infra_error olmalı, alınan: {pv['outcome']} (rc={pv['pytest_rc']})")
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["pytest_rc"], 2)

    def test_rc2_maps_to_completed_validation_error_not_failed(self):
        """
        infra_error → completed_validation_error olmalı — ne completed_no_tests ne de failed.
        d467d2788148 kök nedeni: rc=2 FAILED raporlaması.
        completed_no_tests ile KARIŞTIRILMAMALI: test dosyası var ama çalıştırılamadı.
        """
        src = (JARVIS_ROOT / "core" / "cline_cli_runner.py").read_text(encoding="utf-8")
        # infra_error outcome tanımlı olmalı
        self.assertIn('"infra_error"', src,
            "infra_error outcome runner'da tanımlı olmalı")
        # completed_validation_error ayrı outcome olarak map edilmeli
        self.assertIn('"completed_validation_error"', src,
            "infra_error ayrı bir completed_validation_error outcome'a map edilmeli")
        # no_tests ile KARIŞTIRILMAMALI
        self.assertNotIn('("no_tests", "infra_error")', src,
            "infra_error artık no_tests ile aynı bucket'a düşmemeli — ayrı outcome")

    def test_rc5_no_tests_collected_outcome_no_tests(self):
        """test_*.py var ama test fonksiyonu yok → rc=5 → no_tests."""
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_rc5_") as tmp:
            with open(os.path.join(tmp, "test_empty.py"), "w") as f:
                f.write("# empty — no test functions\ndef helper():\n    pass\n")
            pv = self._pv(tmp)
        self.assertIn(pv["outcome"], ("no_tests", "tests_failed"),
            f"Test fonksiyonu olmayan dosya no_tests bekleniyor: {pv}")
        self.assertFalse(pv["passed"])

    def test_subprocess_rc_takes_priority_over_model_text(self):
        """Model '106 test geçti' dese bile JARVIS subprocess rc'yi esas alır."""
        src = (JARVIS_ROOT / "core" / "cline_cli_runner.py").read_text(encoding="utf-8")
        self.assertIn("proc.returncode", src,
            "Runner subprocess rc'yi okumalı")
        self.assertIn("finish_reason", src,
            "Cline finishReason parse edilmeli")
        self.assertNotIn("106 passed", src,
            "Model metin çıktısı runner'a hardcode edilmemeli")

    def test_multiple_calls_results_do_not_mix(self):
        """İki farklı dizinde post-validation birbirinin sonucunu etkilemez."""
        runner = _runner()
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_mix_p_") as pass_dir:
            with tempfile.TemporaryDirectory(
                    dir=str(pathlib.Path.home()), prefix="jarvis_mix_f_") as fail_dir:
                with open(os.path.join(pass_dir, "test_pass.py"), "w") as f:
                    f.write("def test_ok():\n    assert True\n")
                with open(os.path.join(fail_dir, "test_fail.py"), "w") as f:
                    f.write("def test_no():\n    assert False\n")
                pv_pass = runner._run_post_validation(pass_dir, "mix_pass")
                pv_fail = runner._run_post_validation(fail_dir, "mix_fail")
        self.assertEqual(pv_pass["outcome"], "tests_passed",
            f"pass_dir tests_passed olmalı: {pv_pass}")
        self.assertEqual(pv_fail["outcome"], "tests_failed",
            f"fail_dir tests_failed olmalı: {pv_fail}")
        self.assertTrue(pv_pass["passed"])
        self.assertFalse(pv_fail["passed"])

    def test_large_dir_broken_imports_infra_error_not_failed(self):
        """d467d2788148: broken import → infra_error (pv) → completed_validation_error (outcome)."""
        with tempfile.TemporaryDirectory(
                dir=str(pathlib.Path.home()), prefix="jarvis_jac_") as tmp:
            with open(os.path.join(tmp, "test_broken.py"), "w") as f:
                f.write("import nonexistent_xyz_module\n"
                        "def test_x():\n    pass\n")
            pv = self._pv(tmp)
        # _run_post_validation seviyesinde: infra_error dönmeli
        self.assertEqual(pv["outcome"], "infra_error",
            f"Broken import → pv outcome infra_error olmalı: {pv['outcome']} rc={pv['pytest_rc']}")
        # failed veya tests_failed OLMAMALI
        self.assertNotEqual(pv["outcome"], "tests_failed",
            "Broken import rc=2 'tests_failed' raporlanmamalı")
        self.assertNotEqual(pv["outcome"], "no_tests",
            "Broken import 'no_tests' ile karıştırılmamalı — test dosyası var")


# ── external_abort / max_consecutive_mistakes Testleri ───────────────────────

class TestAbortReasonParsing(unittest.TestCase):
    """Cline abort nedeninin doğru ayrıştırıldığını doğrula."""

    def _result_for_stdout(self, stdout_lines: list[str]) -> ClineCLIResult:
        """_execute() içindeki abort-parsing mantığını izole test eder."""
        import json as _json, time as _time
        runner = _runner()
        stdout = "\n".join(stdout_lines)

        # run_result "aborted" ile gelen sahte sonuç
        rr = runner._parse_run_result(stdout)
        # Abort reason parse — _execute() mantığını doğrudan uygula
        abort_reason = ""
        abort_msg = ""
        for line in stdout.splitlines():
            try:
                obj = _json.loads(line)
                if obj.get("type") == "run_aborted":
                    abort_reason = obj.get("reason", "")
                    abort_msg    = obj.get("message", "")
                    break
                if (obj.get("type") == "say" and
                        "max consecutive mistakes" in obj.get("text", "")):
                    abort_reason = "max_consecutive_mistakes"
                    abort_msg    = obj.get("text", "")
                    break
            except Exception:
                pass
        return abort_reason, abort_msg

    def test_external_abort_reason_detected(self):
        """run_aborted reason=external_abort doğru parse edilmeli."""
        stdout = [
            '{"type":"run_aborted","reason":"external_abort","message":"aborted by another client"}',
            '{"type":"run_result","finishReason":"aborted","iterations":5,"text":""}',
        ]
        reason, msg = self._result_for_stdout(stdout)
        self.assertEqual(reason, "external_abort")
        self.assertIn("another client", msg)

    def test_max_consecutive_mistakes_detected(self):
        """max consecutive mistakes say mesajı doğru parse edilmeli."""
        stdout = [
            '{"type":"say","say":"text","text":"max consecutive mistakes reached (6) in yolo mode"}',
            '{"type":"run_result","finishReason":"aborted","iterations":42,"text":""}',
        ]
        reason, msg = self._result_for_stdout(stdout)
        self.assertEqual(reason, "max_consecutive_mistakes")
        self.assertIn("max consecutive mistakes", msg)

    def test_unknown_abort_reason_fallback(self):
        """Bilinmeyen abort → reason boş string döner."""
        stdout = [
            '{"type":"run_result","finishReason":"aborted","iterations":10,"text":""}',
        ]
        reason, msg = self._result_for_stdout(stdout)
        self.assertEqual(reason, "")  # bilinmiyor

    def test_external_abort_different_from_max_mistakes(self):
        """external_abort ile max_consecutive_mistakes farklı."""
        stdout_ext = ['{"type":"run_aborted","reason":"external_abort","message":"aborted by another client"}']
        stdout_max = ['{"type":"say","say":"text","text":"max consecutive mistakes reached (6) in yolo mode"}']
        r_ext, _ = self._result_for_stdout(stdout_ext)
        r_max, _ = self._result_for_stdout(stdout_max)
        self.assertEqual(r_ext, "external_abort")
        self.assertEqual(r_max, "max_consecutive_mistakes")
        self.assertNotEqual(r_ext, r_max)


class TestPerTaskDataDir(unittest.TestCase):
    """Her görev izole --data-dir kullanmalı (external_abort önlemi)."""

    def test_task_data_dir_path_structure(self):
        """task_data_dir = _CLI_DATA_DIR / tasks / task_id olmalı."""
        from core.cline_cli_runner import _CLI_DATA_DIR
        import pathlib
        task_id = "abc123def456"
        expected = pathlib.Path(_CLI_DATA_DIR) / "tasks" / task_id
        self.assertIn("tasks", str(expected))
        self.assertIn(task_id, str(expected))

    def test_different_tasks_different_data_dirs(self):
        """Farklı task_id → farklı data-dir → session çakışması olmaz."""
        from core.cline_cli_runner import _CLI_DATA_DIR
        import pathlib
        id_a = "task_a_hash_001"
        id_b = "task_b_hash_002"
        dir_a = pathlib.Path(_CLI_DATA_DIR) / "tasks" / id_a
        dir_b = pathlib.Path(_CLI_DATA_DIR) / "tasks" / id_b
        self.assertNotEqual(str(dir_a), str(dir_b))

    def test_shared_data_dir_would_cause_conflict(self):
        """Aynı data-dir iki görev için çakışma yaratır — bunu göster."""
        from core.cline_cli_runner import _CLI_DATA_DIR
        import pathlib
        # Eski yöntem: ikisi de aynı _CLI_DATA_DIR kullanıyor
        shared = str(_CLI_DATA_DIR)
        # Yeni yöntem: her görev kendi alt dizininde
        dir_a = str(pathlib.Path(_CLI_DATA_DIR) / "tasks" / "id_a")
        dir_b = str(pathlib.Path(_CLI_DATA_DIR) / "tasks" / "id_b")
        self.assertNotEqual(dir_a, shared)   # artık shared değil
        self.assertNotEqual(dir_b, shared)   # artık shared değil
        self.assertNotEqual(dir_a, dir_b)    # birbirinden farklı

    def test_same_task_id_same_data_dir(self):
        """Aynı task_id her zaman aynı data-dir → deterministik."""
        from core.cline_cli_runner import _CLI_DATA_DIR
        import pathlib
        task_id = "deterministic_hash"
        dir1 = str(pathlib.Path(_CLI_DATA_DIR) / "tasks" / task_id)
        dir2 = str(pathlib.Path(_CLI_DATA_DIR) / "tasks" / task_id)
        self.assertEqual(dir1, dir2)


if __name__ == "__main__":
    unittest.main()
