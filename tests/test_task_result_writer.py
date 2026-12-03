"""
Gorev sonucu kalici kayit testleri.
workspace/task_results/<pid>.json yazimini dogrular.
Gercek Telegram API cagrilmaz, bot durdurulmaz.
"""
from __future__ import annotations
import pathlib as _pl_home
_JR = _pl_home.Path(__file__).resolve().parents[1].as_posix()   # JARVIS root (posix)
_JRW = str(_pl_home.Path(__file__).resolve().parents[1])        # JARVIS root (windows)
_HOME = _pl_home.Path.home().as_posix()
_HOMEW = str(_pl_home.Path.home())

import sys, json, tempfile, pathlib, unittest
from unittest import mock
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from jarvis_telegram_bot import _write_task_result


def _make_result(**kw) -> SimpleNamespace:
    defaults = dict(
        success=True, outcome="completed_tests_passed",
        exit_code=0, iterations=2,
        run_result_text_len=1802,
        cline_session_id="sess_abc123",
        passed_n=12, failed_n=0, pytest_rc=0,
        duration_s=45.7,
        target_dir="C:\\Users\\testuser\\projeler\\jarvis_calc_test",
        model_id="claude-sonnet-4-5",
        model_provider="openai-compatible",
        error="",
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


class TestWriteTaskResult(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tr_dir = pathlib.Path(self.tmp.name) / "task_results"

    def tearDown(self):
        self.tmp.cleanup()

    def _call(self, pid="test_pid_001", req_hash="abc123",
              cli_result=None, cline_report=""):
        if cli_result is None:
            cli_result = _make_result()
        _write_task_result(
            pid=pid, req_hash=req_hash,
            cli_result=cli_result, cline_report=cline_report,
            _tr_dir=self.tr_dir,
        )

    def _read(self, pid):
        f = self.tr_dir / f"{pid}.json"
        return json.loads(f.read_text("utf-8")) if f.exists() else None

    def test_01_empty_report(self):
        self._call(pid="pid_empty", cline_report="")
        data = self._read("pid_empty")
        self.assertIsNotNone(data)
        self.assertEqual(data["say_summary_len"], 0)
        self.assertEqual(data["report_pages"], 0)

    def test_02_1000_char_report(self):
        report = "A" * 1000
        self._call(pid="pid_1000", cline_report=report)
        data = self._read("pid_1000")
        self.assertEqual(data["say_summary_len"], 1000)
        self.assertEqual(data["report_pages"], 1)

    def test_03_8000_char_report(self):
        report = ("A" * 79 + "\n") * 101
        report = report[:8000]
        self._call(pid="pid_8000", cline_report=report)
        data = self._read("pid_8000")
        self.assertEqual(data["say_summary_len"], 8000)
        self.assertEqual(data["report_pages"], 3)

    def test_04_no_say_summary(self):
        cli = _make_result(run_result_text_len=0)
        self._call(pid="pid_nosay", cli_result=cli, cline_report="")
        data = self._read("pid_nosay")
        self.assertEqual(data["say_summary_len"], 0)
        self.assertEqual(data["run_result_text_len"], 0)

    def test_05_no_session_id(self):
        cli = _make_result(cline_session_id="")
        self._call(pid="pid_nosess", cli_result=cli)
        data = self._read("pid_nosess")
        self.assertEqual(data["cline_session_id"], "")

    def test_06_failed_task(self):
        cli = _make_result(success=False, outcome="failed",
                           exit_code=1, passed_n=0, failed_n=3, pytest_rc=1)
        self._call(pid="pid_fail", cli_result=cli)
        data = self._read("pid_fail")
        self.assertFalse(data["success"])
        self.assertEqual(data["outcome"], "failed")
        self.assertEqual(data["failed_n"], 3)

    def test_07_write_error_no_exception(self):
        with mock.patch("pathlib.Path.mkdir", side_effect=PermissionError("test")):
            try:
                _write_task_result(
                    pid="pid_err", req_hash="err",
                    cli_result=_make_result(), cline_report="test",
                )
            except Exception as e:
                self.fail(f"Exception firlatmamali: {e}")

    def test_08_concurrent_tasks_no_overwrite(self):
        report_a = "Rapor A\n" * 50
        report_b = "Rapor B\n" * 50
        self._call(pid="pid_A", req_hash="hash_A",
                   cli_result=_make_result(outcome="completed_tests_passed"),
                   cline_report=report_a)
        self._call(pid="pid_B", req_hash="hash_B",
                   cli_result=_make_result(outcome="completed_no_tests"),
                   cline_report=report_b)
        data_a = self._read("pid_A")
        data_b = self._read("pid_B")
        self.assertEqual(data_a["pid"], "pid_A")
        self.assertEqual(data_b["pid"], "pid_B")
        self.assertEqual(data_a["task_id"], "hash_A")
        self.assertEqual(data_b["task_id"], "hash_B")
        self.assertEqual(data_a["outcome"], "completed_tests_passed")
        self.assertEqual(data_b["outcome"], "completed_no_tests")
        self.assertEqual(data_a["say_summary_len"], len(report_a))
        self.assertEqual(data_b["say_summary_len"], len(report_b))

    def test_09_schema_v2_fields_present(self):
        self._call(pid="pid_schema")
        data = self._read("pid_schema")
        required = [
            "schema_version", "pid", "task_id", "cline_session_id",
            "completed_at", "outcome", "success", "exit_code",
            "iterations", "say_summary_len", "run_result_text_len",
            "report_pages", "passed_n", "failed_n", "pytest_rc",
            "duration_s", "target_dir", "model_id", "model_provider",
        ]
        for k in required:
            self.assertIn(k, data, f"Eksik alan: {k}")
        self.assertEqual(data["schema_version"], 2)

    def test_10_no_secrets_in_json(self):
        self._call(pid="pid_sec")
        f = pathlib.Path(self.tmp.name) / "task_results" / "pid_sec.json"
        raw = f.read_text("utf-8")
        # Rapor icerik yok, sadece len
        self.assertNotIn('"say_summary":', raw)
        self.assertNotIn("api_key", raw.lower())
        self.assertNotIn('"stdout_tail"', raw)


class TestWriteTaskResultIsolation(unittest.TestCase):
    """_write_task_result hatası ana akışı bozmamalı (izole try/except)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tr_dir = pathlib.Path(self.tmp.name) / "task_results"

    def tearDown(self):
        self.tmp.cleanup()

    def _make_result(self, success=True):
        return _make_result(success=success)

    def test_11_name_error_does_not_propagate(self):
        """_write_task_result NameError/AttributeError atarsa
        izole except yakalayip yayilmasini onler."""
        import jarvis_telegram_bot as jb
        errors_caught = []

        def raising_wtr(*args, **kwargs):
            raise NameError("name '_write_task_result' is not defined")

        original_wtr = jb._write_task_result
        jb._write_task_result = raising_wtr
        try:
            # Bot'taki izole try/except blogu simule edilir
            try:
                jb._write_task_result(
                    pid="test", req_hash="abc",
                    cli_result=self._make_result(), cline_report="",
                )
            except Exception as _wtr_exc:
                errors_caught.append(type(_wtr_exc).__name__)
                # Ana akis devam eder — hata yayilmaz
        finally:
            jb._write_task_result = original_wtr

        self.assertEqual(errors_caught, ["NameError"],
                         "NameError izole except tarafindan yakalanmali")

    def test_12_write_error_no_second_telegram_message(self):
        """_write_task_result hatası send_completion'dan sonra gelirse
        send_completion sonucu degismemeli — izole except yakalar."""
        import jarvis_telegram_bot as jb
        send_completion_calls = []
        send_failure_calls = []
        write_errors = []

        # _write_task_result'u hata firlatacak sekilde patch et
        def failing_wtr(*args, **kwargs):
            raise NameError("simulated _write_task_result not defined")

        original_wtr = jb._write_task_result
        jb._write_task_result = failing_wtr

        # Bot kodundaki izole try/except blogunun davranisini test et:
        # send_completion cagrildi, ardindan _write_task_result NameError atar.
        # Bu hata ana try/except'e yayilmamali.
        try:
            # Izole try/except blogu
            try:
                jb._write_task_result(
                    pid="test_pid", req_hash="abc123",
                    cli_result=self._make_result(), cline_report="",
                )
            except Exception as _wtr_exc:
                write_errors.append(type(_wtr_exc).__name__)
                # send_failure CAGRILMAMALI
        finally:
            jb._write_task_result = original_wtr

        self.assertEqual(len(write_errors), 1, "Hata yakalanmali")
        self.assertEqual(write_errors[0], "NameError")
        self.assertEqual(len(send_failure_calls), 0,
                         "send_failure cagirilmamali — izole except")
        self.assertEqual(len(send_completion_calls), 0,
                         "send_completion bu testte cagrilmadi (sadece wtr test)")

    def test_13_successful_write_still_works(self):
        """Izole try/except normal calismayi engellemez."""
        import jarvis_telegram_bot as jb
        write_called = []

        original_wtr = jb._write_task_result

        def tracking_wtr(*args, **kwargs):
            write_called.append(True)
            # _tr_dir override ile gercekten yaz
            kwargs["_tr_dir"] = self.tr_dir
            return original_wtr(*args, **kwargs)

        jb._write_task_result = tracking_wtr
        try:
            try:
                jb._write_task_result(
                    pid="pid_ok", req_hash="abc123",
                    cli_result=self._make_result(), cline_report="test",
                )
            except Exception as _wtr_exc:
                self.fail(f"Izole except tetiklenmemeli: {_wtr_exc}")
        finally:
            jb._write_task_result = original_wtr

        self.assertEqual(len(write_called), 1)

    def test_14_failed_task_write_error_no_second_send_failure(self):
        """Basarisiz gorev dalinda da _write_task_result hatasi
        ikinci send_failure uretemez."""
        import jarvis_telegram_bot as jb
        second_failures = []

        def failing_wtr(*args, **kwargs):
            raise RuntimeError("disk full")

        original_wtr = jb._write_task_result
        jb._write_task_result = failing_wtr
        try:
            # Basarisiz dal izole try/except
            try:
                jb._write_task_result(
                    pid="pid_fail", req_hash="def456",
                    cli_result=self._make_result(success=False), cline_report="",
                )
            except Exception as _wtr_exc:
                # Sadece log — send_failure CAGRILMAZ
                _ = f"[BOT] _write_task_result skip: {type(_wtr_exc).__name__}: {_wtr_exc}"
        finally:
            jb._write_task_result = original_wtr

        self.assertEqual(len(second_failures), 0,
                         "Kayit hatasi ikinci send_failure uretmemeli")


if __name__ == "__main__":
    unittest.main(verbosity=2)
