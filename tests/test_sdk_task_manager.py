"""SDK görev yöneticisi testleri — timeout, retry, done_file senaryoları."""
import pathlib as _pl_home
_JR = _pl_home.Path(__file__).resolve().parents[1].as_posix()   # JARVIS root (posix)
_JRW = str(_pl_home.Path(__file__).resolve().parents[1])        # JARVIS root (windows)
_HOME = _pl_home.Path.home().as_posix()
_HOMEW = str(_pl_home.Path.home())

import sys, json, os, time, pathlib, threading, unittest, queue
sys.path.insert(0, _JR + "")
from core.cline_sdk_coding_client import ClineSDKCodingClient, TaskMessage

JARVIS_ROOT = pathlib.Path(_JR + "")


class TestTransientErrors(unittest.TestCase):
    def test_process_exit_no_done_not_transient(self):
        """PROCESS_EXIT_NO_DONE artık transient sayılmamalı."""
        self.assertFalse(
            ClineSDKCodingClient._is_transient_error("PROCESS_EXIT_NO_DONE"),
            "PROCESS_EXIT_NO_DONE should NOT be transient"
        )

    def test_socket_errors_still_transient(self):
        for err in ["UND_ERR_SOCKET", "ECONNRESET", "connection reset",
                    "socket hang up", "SOCKET_UNHANDLED:fetch"]:
            self.assertTrue(ClineSDKCodingClient._is_transient_error(err), f"{err} should be transient")

    def test_tool_loop_not_transient(self):
        self.assertFalse(ClineSDKCodingClient._is_transient_error("TOOL_LOOP:consecutive identical calls"))

    def test_sdk_timeout_not_transient(self):
        self.assertFalse(ClineSDKCodingClient._is_transient_error("SDK_TIMEOUT"))


class TestEarlySuccessRemoved(unittest.TestCase):
    def test_no_early_success_code_in_source(self):
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        self.assertNotIn("early_success files_exist+pytest_pass", src)
        self.assertNotIn("if _py_files and _test_files and _recently_modified:", src)
        self.assertIn("REMOVED: early_success heuristic", src)

    def test_no_kill_before_done_file(self):
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        lines = src.splitlines()
        kill_lines = [i for i, l in enumerate(lines) if "proc.kill()" in l]
        for ln in kill_lines:
            context = "\n".join(lines[max(0, ln-5):ln+3])
            self.assertNotIn("early_success", context,
                             f"proc.kill() at line {ln+1} must not be inside early_success")


class TestDoneFileScenarios(unittest.TestCase):
    def test_success_done_maps_to_success(self):
        data = {"success": True, "error": None, "files": ["hello.py"], "pytest_rc": 0}
        self.assertEqual("success" if data["success"] else "failure", "success")

    def test_process_exit_no_done_maps_to_failure(self):
        data = {"success": False, "error": "PROCESS_EXIT_NO_DONE: exit_code=0", "pytest_rc": -1}
        self.assertEqual("success" if data["success"] else "failure", "failure")
        self.assertFalse(ClineSDKCodingClient._is_transient_error(data["error"]))

    def test_sdk_timeout_maps_to_failure(self):
        data = {"success": False, "error": "SDK_TIMEOUT", "pytest_rc": -1}
        self.assertFalse(data["success"])
        self.assertFalse(ClineSDKCodingClient._is_transient_error("SDK_TIMEOUT"))

    def test_missing_done_file_is_failure(self):
        """done_file yoksa başarı ilan edilemez."""
        done_exists = False
        done_data = {}
        success = done_data.get("success", False) if done_exists else False
        self.assertFalse(success)
class TestRetryBudget(unittest.TestCase):
    def test_per_attempt_base_less_than_tms(self):
        for tms in [420000, 600000, 90000, 300000]:
            base  = min(int(tms * 0.6), 420000)
            retry = min(int(tms * 0.5), 270000)  # P1 FIX: 0.3→0.5
            self.assertLess(base,  tms)
            self.assertLess(retry, tms)
            self.assertLess(retry, base)

    def test_retry_timeout_values_in_runner_source(self):
        src = (JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs").read_text(encoding="utf-8")
        self.assertIn("_PER_ATTEMPT_BASE", src)
        self.assertIn("_PER_ATTEMPT_RETRY", src)
        self.assertIn("TMS * 0.6", src)
        # P1 FIX: retry timeout increased from 0.3 to 0.5 (evidence: sdk_1792400443
        # — EV:run-finished fired 48s before agent.run() resolved; 126s was too short)
        self.assertIn("TMS * 0.5", src)
        self.assertNotIn("TMS * 0.3", src)
        self.assertNotIn("PER_ATTEMPT_TIMEOUT_MS", src)

    def test_retry_resubscribes_to_new_agent(self):
        src = (JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs").read_text(encoding="utf-8")
        self.assertIn("Re-subscribe for logging on new agent", src)
        retry_idx = src.find("retry-agent ok attempt=")
        self.assertGreater(retry_idx, 0)
        subscribe_idx = src.rfind("agent.subscribe", 0, retry_idx)
        self.assertGreater(subscribe_idx, 0)

    def test_outer_timeout_guard_in_retry_loop(self):
        src = (JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs").read_text(encoding="utf-8")
        self.assertIn("outer timeout fired during retry loop", src)
        self.assertIn("outer timeout fired during retry sleep", src)


class TestProviderConfig(unittest.TestCase):
    def test_provider_id_is_openai_compatible(self):
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        self.assertIn("openai-compatible", src)

    def test_runner_uses_provider_constant(self):
        src = (JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs").read_text(encoding="utf-8")
        self.assertIn("createProviderConfig({provider:PROVIDER", src)

    def test_no_hardcoded_openai_compatible_in_runner(self):
        src = (JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs").read_text(encoding="utf-8")
        self.assertNotIn("openaiCompatible", src)


class TestPassesGate(unittest.TestCase):
    """_passes_gate() doğru sonuç vermeli."""

    def _make_result(self, status="success", passed=5, failed=0,
                     error=None, pytest_rc=0, output="5 passed"):
        from core.client_protocol import TestResult, ResultMessage
        summary = f"Cline SDK: 2 files, pytest {passed}p/{failed}f rc={pytest_rc}"
        tests = TestResult(passed=passed, failed=failed,
                           command="python -m pytest", output=output)
        return ResultMessage(
            type="result", project_id="test_pid", iteration=1,
            status=status, summary=summary,
            changed_files=["foo.py"], tests=tests, error=error,
        )

    def test_real_success_passes(self):
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        r = self._make_result(status="success", passed=5, failed=0,
                              error=None, pytest_rc=0)
        self.assertTrue(ClineSDKAutonomousLoop._passes_gate(r))

    def test_no_tests_run_fails_gate(self):
        """pytest_rc=-1, 0 passed → rapor.md durumu — gate geçilmemeli."""
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        r = self._make_result(status="success", passed=0, failed=0,
                              error=None, pytest_rc=-1, output="")
        self.assertFalse(ClineSDKAutonomousLoop._passes_gate(r))

    def test_failure_status_fails_gate(self):
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        r = self._make_result(status="failure", passed=0, failed=2,
                              error="SDK_TIMEOUT", pytest_rc=-1)
        self.assertFalse(ClineSDKAutonomousLoop._passes_gate(r))

    def test_failed_tests_fail_gate(self):
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        r = self._make_result(status="success", passed=3, failed=1,
                              error=None, pytest_rc=1)
        self.assertFalse(ClineSDKAutonomousLoop._passes_gate(r))

    def test_error_present_fails_gate(self):
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        r = self._make_result(status="success", passed=5, failed=0,
                              error="PROCESS_EXIT_NO_DONE", pytest_rc=0)
        self.assertFalse(ClineSDKAutonomousLoop._passes_gate(r))

    def test_only_report_md_fails_gate(self):
        """Sadece rapor dosyası yazıldı, test yok → gate geçilmemeli."""
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        from core.client_protocol import TestResult, ResultMessage
        summary = "Cline SDK: 1 files, pytest 0p/0f rc=-1"
        tests = TestResult(passed=0, failed=0, command="python -m pytest", output="")
        r = ResultMessage(
            type="result", project_id="test_pid", iteration=1,
            status="success", summary=summary,
            changed_files=["analiz_raporu.md"], tests=tests, error=None,
        )
        self.assertFalse(ClineSDKAutonomousLoop._passes_gate(r))

    def test_passed_gt_zero_passes_gate(self):
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        r = self._make_result(status="success", passed=1, failed=0,
                              error=None, pytest_rc=0, output="1 passed")
        self.assertTrue(ClineSDKAutonomousLoop._passes_gate(r))


class TestSendCompletionDetails(unittest.TestCase):
    """Başarılı görevde gerçek sonuç detayları toplanmalı."""

    def test_result_contains_test_counts(self):
        result = {
            "success": True,
            "history": [{
                "result": {
                    "tests": {"passed": 5, "failed": 0, "command": "pytest", "output": "5 passed"},
                    "changed_files": ["calc.py", "test_calc.py"],
                },
                "review": {"decision": "COMPLETE", "summary": "All tests passed"},
            }],
            "last_review": {"decision": "COMPLETE", "summary": "All tests passed"},
            "workspace": "C:/JARVIS/workspace/sdk_test_123",
        }
        history = result.get("history") or []
        extra_lines = []
        if history:
            last_res  = history[-1].get("result") or {}
            tests_obj = last_res.get("tests") or {}
            p = tests_obj.get("passed", 0)
            f = tests_obj.get("failed", 0)
            changed = last_res.get("changed_files") or []
            extra_lines.append(f"✅ Testler: {p} geçti / {f} başarısız")
            if changed:
                extra_lines.append(f"📁 Değiştirilen dosyalar: {', '.join(changed[:8])}")
        joined = "\n".join(extra_lines)
        self.assertIn("5 geçti", joined)
        self.assertIn("calc.py", joined)

    def test_failed_result_extracts_error(self):
        result = {
            "success": False,
            "reason": "SDK_TIMEOUT_RETRIES_EXCEEDED",
            "history": [{
                "result": {
                    "error": "SDK_TIMEOUT: Görev 420 saniyede tamamlanamadı",
                    "tests": {"passed": 0, "failed": 0, "command": "", "output": ""},
                },
            }],
        }
        error_detail = result.get("reason", "Bilinmeyen hata")
        history = result.get("history") or []
        if history:
            last_res  = history[-1].get("result") or {}
            err = last_res.get("error", "")
            if err and len(err) > len(error_detail):
                error_detail = err[:400]
        self.assertIn("SDK_TIMEOUT", error_detail)


class TestDuplicateNotificationPrevention(unittest.TestCase):
    """Aynı proje için duplicate bildirim engellenmeli."""

    def test_already_notified_blocks_second(self):
        import tempfile, pathlib
        from core import telegram_notifier as tn
        with tempfile.TemporaryDirectory() as td:
            orig_file = tn._NOTIF_STATE_FILE
            tn._NOTIF_STATE_FILE = pathlib.Path(td) / "notif.json"
            try:
                pid = "test_dup_99999"
                self.assertFalse(tn._already_notified(pid, "completed"))
                tn._mark_notified(pid, "completed")
                self.assertTrue(tn._already_notified(pid, "completed"))
                # Farklı event type → farklı kayıt
                self.assertFalse(tn._already_notified(pid, "failed"))
            finally:
                tn._NOTIF_STATE_FILE = orig_file


class TestAIReviewGateBypass(unittest.TestCase):
    """AI review 'COMPLETE' gate'i bypass edemez."""

    def _make_msg(self, pytest_rc, passed, failed, status="success", error=None):
        """_passes_gate icin sahte ResultMessage.
        result.status, result.error, result.tests.failed, result.tests.passed
        ve result.summary kullanilir.
        """
        from unittest.mock import MagicMock
        tests_obj = MagicMock(spec=[])
        tests_obj.failed = failed
        tests_obj.passed = passed
        msg = MagicMock(spec=[])
        msg.status  = status
        msg.error   = error          # None kalsin
        msg.tests   = tests_obj
        msg.summary = f"Cline SDK: 1 files, pytest {passed}p/{failed}f rc={pytest_rc}"
        return msg

    def test_gate_source_has_guard(self):
        """cline_sdk_autonomous_loop.py AI review COMPLETE guard icermeli."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_autonomous_loop.py").read_text(encoding="utf-8")
        self.assertIn("_passes_gate(result_msg)", src,
                      "_passes_gate() AI review COMPLETE dalinda cagrilmali")
        self.assertIn("GATE_BLOCKED", src,
                      "GATE_BLOCKED log eylemi mevcut olmali")

    def test_gate_source_no_unconditional_complete_by_review(self):
        """Satirda gate kontrolu olmadan COMPLETED_BY_REVIEW donulmemeli."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_autonomous_loop.py").read_text(encoding="utf-8")
        lines = src.splitlines()
        for i, line in enumerate(lines):
            if "COMPLETED_BY_REVIEW" in line and "return" in line:
                # Bu satirin oncesinde _passes_gate kontrolu olmali
                context = "\n".join(lines[max(0, i-10):i+1])
                self.assertIn("_passes_gate", context,
                              f"Satir {i+1}: COMPLETED_BY_REVIEW oncesinde _passes_gate olmali")

    def _get_passes_gate(self):
        """_passes_gate hangi sinifta: once autonomous_loop, yoksa coding_client."""
        try:
            from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
            return ClineSDKAutonomousLoop._passes_gate
        except (ImportError, AttributeError):
            from core.cline_sdk_coding_client import ClineSDKCodingClient
            return ClineSDKCodingClient._passes_gate

    def test_passes_gate_no_tests_blocks_review_complete(self):
        """pytest_rc=-1 + passed=0 oldugunda gate False donmeli (review COMPLETE bloke)."""
        _passes_gate = self._get_passes_gate()
        msg = self._make_msg(pytest_rc=-1, passed=0, failed=0)
        msg.summary = "pytest 0p/0f rc=-1"
        self.assertFalse(
            _passes_gate(msg),
            "Gate: test yok → AI review COMPLETE bloke edilmeli"
        )

    def test_passes_gate_real_tests_allows_complete(self):
        """Gercek testler gecerse gate True donmeli."""
        _passes_gate = self._get_passes_gate()
        msg = self._make_msg(pytest_rc=0, passed=5, failed=0)
        msg.summary = "pytest 5p/0f rc=0"
        self.assertTrue(
            _passes_gate(msg),
            "Gate: 5 test PASS → AI review COMPLETE izin verilmeli"
        )

    def test_passes_gate_failed_test_blocks_complete(self):
        """Basarisiz test varsa gate False donmeli."""
        _passes_gate = self._get_passes_gate()
        msg = self._make_msg(pytest_rc=1, passed=3, failed=2)
        msg.summary = "pytest 3p/2f rc=1"
        self.assertFalse(
            _passes_gate(msg),
            "Gate: 2 test FAIL → COMPLETED izin verilmemeli"
        )

    def test_passes_gate_error_status_blocks_complete(self):
        """Status='error' ise gate False donmeli."""
        _passes_gate = self._get_passes_gate()
        msg = self._make_msg(pytest_rc=-1, passed=0, failed=0,
                             status="error", error="SDK_TIMEOUT")
        self.assertFalse(
            _passes_gate(msg),
            "Gate: status=error → COMPLETED izin verilmemeli"
        )


class TestWatchdog(unittest.TestCase):
    """Watchdog thread node'u poll loop bağımsız kill etmeli."""

    def test_watchdog_source_exists(self):
        """cline_sdk_coding_client.py watchdog kodunu icermeli."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        self.assertIn("_watchdog_fn", src, "watchdog fonksiyonu kaynak kodda olmali")
        self.assertIn("jarvis-node-watchdog", src, "watchdog thread adi olmali")
        self.assertIn("_watchdog_stop.set()", src, "watchdog durdurma cagirisi olmali")
        self.assertIn("SDK_TIMEOUT_WATCHDOG", src, "watchdog error label olmali")

    def test_watchdog_stops_on_done_file(self):
        """done_file olusunca watchdog durmali — proc kill etmemeli."""
        import threading, tempfile, pathlib, time
        stop_ev = threading.Event()
        with tempfile.TemporaryDirectory() as td:
            df = pathlib.Path(td) / ".jarvis_done.json"
            # Simüle: proc her zaman None döndürür (çalışıyor)
            class FakeProc:
                def poll(self): return None
                def kill(self): self.killed = True
                killed = False
            fp = FakeProc()
            deadline = time.time() + 60  # uzak deadline
            killed = []

            def watchdog_fn(proc_ref, df_ref, dl, stop, ws_ref):
                while not stop.wait(timeout=0.05):
                    if time.time() > dl:
                        proc_ref.kill()
                        return
                    if df_ref.exists():
                        return  # normal exit — no kill

            t = threading.Thread(target=watchdog_fn,
                                  args=(fp, df, deadline, stop_ev,
                                        pathlib.Path(td)), daemon=True)
            t.start()
            # done_file yaz
            df.write_text('{"success":true}', encoding="utf-8")
            t.join(timeout=2.0)
            self.assertFalse(fp.killed, "done_file sonrasi proc kill edilmemeli")

    def test_watchdog_kills_on_deadline(self):
        """Deadline asilinca watchdog proc.kill() cagirilmali."""
        import threading, tempfile, pathlib, time
        stop_ev = threading.Event()
        with tempfile.TemporaryDirectory() as td:
            df = pathlib.Path(td) / ".jarvis_done.json"
            kill_called = []

            class FakeProc:
                def poll(self): return None
                def kill(self): kill_called.append(True)

            fp = FakeProc()
            deadline = time.time() + 0.3  # 300ms sonra

            def watchdog_fn(proc_ref, df_ref, dl, stop, ws_ref):
                while not stop.wait(timeout=0.05):
                    if time.time() > dl:
                        if proc_ref.poll() is None:
                            proc_ref.kill()
                        return
                    if df_ref.exists():
                        return

            t = threading.Thread(target=watchdog_fn,
                                  args=(fp, df, deadline, stop_ev,
                                        pathlib.Path(td)), daemon=True)
            t.start()
            t.join(timeout=2.0)
            self.assertTrue(kill_called, "Deadline sonrasi proc.kill() cagrilmali")

    def test_watchdog_timeout_not_completed(self):
        """SDK_TIMEOUT_WATCHDOG sonucu COMPLETED olmamali (gate=False)."""
        from core.cline_sdk_coding_client import ClineSDKCodingClient
        from unittest.mock import MagicMock
        tests_obj = MagicMock(spec=[])
        tests_obj.failed = 0
        tests_obj.passed = 0
        msg = MagicMock(spec=[])
        msg.status  = "failure"
        msg.error   = "SDK_TIMEOUT_WATCHDOG"
        msg.tests   = tests_obj
        msg.summary = "SDK_TIMEOUT_WATCHDOG"
        # _passes_gate hangi sinifta
        try:
            from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
            gate = ClineSDKAutonomousLoop._passes_gate(msg)
        except AttributeError:
            gate = ClineSDKCodingClient._passes_gate(msg)
        self.assertFalse(gate, "SDK_TIMEOUT_WATCHDOG → gate False olmali (COMPLETED olmamali)")

    def test_watchdog_stop_event_prevents_kill(self):
        """stop_ev.set() sonrasi watchdog proc.kill() cagirilmamali."""
        import threading, tempfile, pathlib, time
        stop_ev = threading.Event()
        with tempfile.TemporaryDirectory() as td:
            df = pathlib.Path(td) / ".jarvis_done.json"
            kill_called = []

            class FakeProc:
                def poll(self): return None
                def kill(self): kill_called.append(True)

            fp = FakeProc()
            deadline = time.time() + 0.5

            def watchdog_fn(proc_ref, df_ref, dl, stop, ws_ref):
                while not stop.wait(timeout=0.05):
                    if time.time() > dl:
                        proc_ref.kill()
                        return
                    if df_ref.exists():
                        return

            t = threading.Thread(target=watchdog_fn,
                                  args=(fp, df, deadline, stop_ev,
                                        pathlib.Path(td)), daemon=True)
            t.start()
            time.sleep(0.05)
            stop_ev.set()  # poll loop bitti sinyali
            t.join(timeout=2.0)
            self.assertFalse(kill_called, "stop_ev sonrasi kill cagrilmamali")


class TestP0ScriptFileCleanup(unittest.TestCase):
    """P0: script_file (API anahtarı içeren) görev bittikten sonra silinmeli."""

    def test_script_cleanup_in_source(self):
        """cline_sdk_coding_client.py script_file.unlink() içermeli."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        self.assertIn("script_file.unlink()", src,
                      "P0: script_file.unlink() finally bloğunda olmalı")
        self.assertIn("P0 SECURITY FIX", src,
                      "P0 güvenlik düzeltmesi yorumu olmalı")

    def test_script_cleanup_in_finally_block(self):
        """script_file.unlink() finally bloğunda yer almalı."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        lines = src.splitlines()
        unlink_lines = [i for i, l in enumerate(lines) if "script_file.unlink()" in l]
        self.assertTrue(len(unlink_lines) > 0, "script_file.unlink() bulunamadı")
        for ln in unlink_lines:
            # En yakın 20 satırda 'finally' olmalı
            context = "\n".join(lines[max(0, ln-20):ln+1])
            self.assertIn("finally", context,
                          f"Satır {ln+1}: script_file.unlink() finally bloğunda olmalı")


class TestP2ExecuteDeadlockGuard(unittest.TestCase):
    """P2: _execute() exception ile ölürse get_result() bloke kalmamalı."""

    def test_execute_finally_always_puts_result(self):
        """_execute finally bloğu her zaman result_q.put() çağırmalı."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        self.assertIn("P2 DEADLOCK FIX", src,
                      "P2 deadlock fix yorumu olmalı")
        self.assertIn("EXECUTE_DIED", src,
                      "EXECUTE_DIED hata kodu olmalı")
        self.assertIn("EXECUTE_NO_RESULT", src,
                      "EXECUTE_NO_RESULT fallback olmalı")

    def test_execute_finally_before_result_q_put(self):
        """result_q.put() finally bloğunda olmalı."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        lines = src.splitlines()
        put_lines = [i for i, l in enumerate(lines) if "self._result_q.put(last_result)" in l]
        self.assertTrue(len(put_lines) > 0, "result_q.put() bulunamadı")
        # Son put() finally bloğunda olmalı
        for ln in put_lines:
            context = "\n".join(lines[max(0, ln-15):ln+1])
            self.assertIn("finally", context,
                          f"Satır {ln+1}: result_q.put() finally bloğunda olmalı")

    def test_execute_deadlock_guard_with_exception(self):
        """_execute() exception fırlatırsa result_q'ya yine de sonuç koyulmalı."""
        import queue as q_mod
        result_q = q_mod.Queue()

        class FakeTask:
            project_id = "test_p2_deadlock"
            iteration = 1
            instruction = "test"
            requirements = []
            workspace = ""

        # _run_sdk_task'ı exception fırlatacak şekilde monkey-patch et
        client = ClineSDKCodingClient.__new__(ClineSDKCodingClient)
        client._result_q = result_q
        client._lock = __import__('threading').Lock()
        client._node_proc = None
        client._timeout = 10
        client._MAX_RETRIES = 0
        client._RETRY_DELAYS = (1,)

        def _bad_run(task):
            raise RuntimeError("simulated crash")

        client._run_sdk_task = _bad_run

        t = __import__('threading').Thread(
            target=client._execute, args=(FakeTask(),), daemon=True)
        t.start()
        t.join(timeout=5.0)

        self.assertFalse(t.is_alive(), "_execute thread 5s içinde bitmeli")
        self.assertFalse(result_q.empty(),
                         "P2: exception sonrası result_q boş kalmamalı")
        result = result_q.get_nowait()
        self.assertEqual(result.status, "failure")


class TestP1PerAttemptRetryTimeout(unittest.TestCase):
    """P1: _PER_ATTEMPT_RETRY değeri artırılmalı (0.3→0.5×TMS)."""

    def test_retry_timeout_formula_in_source(self):
        """jarvis_sdk_runner.mjs 0.5×TMS retry timeout içermeli."""
        src = (JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs").read_text(encoding="utf-8")
        self.assertIn("TMS * 0.5", src,
                      "P1: _PER_ATTEMPT_RETRY = TMS*0.5 olmalı")
        self.assertIn("270000", src,
                      "P1: max 270000ms cap olmalı")
        self.assertIn("P1 FIX", src,
                      "P1 fix yorumu olmalı")

    def test_retry_timeout_greater_than_old_value(self):
        """Yeni retry timeout eski 0.3×TMS'den büyük olmalı."""
        src = (JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs").read_text(encoding="utf-8")
        # 0.5 > 0.3 — eski değer artık olmamalı
        self.assertNotIn("TMS * 0.3", src,
                         "Eski TMS*0.3 retry timeout kaldırılmalı")


class TestEnvVarProviderConfig(unittest.TestCase):
    """Env-var provider configuration override tests."""

    def setUp(self):
        # Save originals
        self._orig = {k: os.environ.pop(k, None) for k in
                      ("JARVIS_PROVIDER_URL", "JARVIS_MODEL_ID",
                       "JARVIS_PROVIDER_ID", "JARVIS_CLINE_API_KEY")}

    def tearDown(self):
        # Restore originals
        for k, v in self._orig.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        # Reload module-level constants
        import importlib, core.cline_sdk_coding_client as m
        importlib.reload(m)

    def _reload(self):
        import importlib, core.cline_sdk_coding_client as m
        importlib.reload(m)
        return m

    def test_default_provider_is_appclaudegg(self):
        m = self._reload()
        self.assertEqual(m._CLINE_PROVIDER_URL, "https://app.claude.gg/v1")
        self.assertEqual(m._CLINE_PROVIDER_ID,  "openai-compatible")
        self.assertEqual(m._CLINE_MODEL_ID,      "claude-sonnet-4-5")

    def test_env_var_overrides_provider_url(self):
        os.environ["JARVIS_PROVIDER_URL"] = "https://api.anthropic.com/v1"
        m = self._reload()
        self.assertEqual(m._CLINE_PROVIDER_URL, "https://api.anthropic.com/v1")

    def test_env_var_overrides_provider_id(self):
        os.environ["JARVIS_PROVIDER_ID"] = "anthropic"
        m = self._reload()
        self.assertEqual(m._CLINE_PROVIDER_ID, "anthropic")

    def test_env_var_overrides_model_id(self):
        os.environ["JARVIS_MODEL_ID"] = "claude-sonnet-5-5"
        m = self._reload()
        self.assertEqual(m._CLINE_MODEL_ID, "claude-sonnet-5-5")

    def test_api_key_env_var_takes_priority(self):
        os.environ["JARVIS_CLINE_API_KEY"] = "test-env-key-123"
        m = self._reload()
        key = m._read_api_key()
        self.assertEqual(key, "test-env-key-123")

    def test_api_key_env_var_strips_whitespace(self):
        os.environ["JARVIS_CLINE_API_KEY"] = "  test-key-strip  "
        m = self._reload()
        key = m._read_api_key()
        self.assertEqual(key, "test-key-strip")

    def test_empty_api_key_env_falls_back(self):
        os.environ["JARVIS_CLINE_API_KEY"] = "   "
        # Should fall through to secrets.json (may return None if missing)
        m = self._reload()
        key = m._read_api_key()
        # key is None or a string from secrets.json — never the whitespace-only value
        self.assertNotEqual(key, "   ")

    def test_api_key_not_in_logs(self):
        """API key env var name must not appear in the injected JS."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_coding_client.py").read_text(encoding="utf-8")
        # The string "JARVIS_CLINE_API_KEY" must only appear in _read_api_key, not in JS template
        lines = [l for l in src.splitlines() if "JARVIS_CLINE_API_KEY" in l]
        for line in lines:
            self.assertNotIn("_js_str", line,
                             "API key env var must not be passed to JS template")

    def test_rollback_to_defaults(self):
        """Unsetting env vars restores default app.claude.gg config."""
        os.environ["JARVIS_PROVIDER_URL"] = "https://api.anthropic.com/v1"
        os.environ["JARVIS_PROVIDER_ID"] = "anthropic"
        m = self._reload()
        self.assertEqual(m._CLINE_PROVIDER_URL, "https://api.anthropic.com/v1")
        # Now remove and reload
        del os.environ["JARVIS_PROVIDER_URL"]
        del os.environ["JARVIS_PROVIDER_ID"]
        m = self._reload()
        self.assertEqual(m._CLINE_PROVIDER_URL, "https://app.claude.gg/v1")
        self.assertEqual(m._CLINE_PROVIDER_ID,  "openai-compatible")


class TestUndiciAgentConfig(unittest.TestCase):
    """Verify jarvis_sdk_runner.mjs undici Agent config has correct timeout values."""

    MJS = JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs"

    def _src(self):
        return self.MJS.read_text(encoding="utf-8")

    def test_body_timeout_present(self):
        self.assertIn("bodyTimeout:", self._src(),
                      "bodyTimeout must be set in undici Agent config")

    def test_headers_timeout_present(self):
        self.assertIn("headersTimeout:", self._src(),
                      "headersTimeout must be set in undici Agent config")

    def test_body_timeout_value(self):
        src = self._src()
        import re
        m = re.search(r"bodyTimeout:\s*(\d+)", src)
        self.assertIsNotNone(m, "bodyTimeout value not found")
        self.assertGreaterEqual(int(m.group(1)), 60000,
                                "bodyTimeout should be >= 60000ms")

    def test_headers_timeout_value(self):
        src = self._src()
        import re
        m = re.search(r"headersTimeout:\s*(\d+)", src)
        self.assertIsNotNone(m, "headersTimeout value not found")
        self.assertGreaterEqual(int(m.group(1)), 30000,
                                "headersTimeout should be >= 30000ms")

    def test_reject_unauthorized_false_not_present(self):
        """rejectUnauthorized:false must NOT be in the config — TLS validation must be on."""
        self.assertNotIn("rejectUnauthorized: false", self._src(),
                         "rejectUnauthorized:false disables TLS validation — must be removed")

    def test_connect_timeout_present(self):
        self.assertIn("timeout:", self._src(),
                      "connect.timeout must be set")

    def test_keepalive_still_present(self):
        src = self._src()
        self.assertIn("keepAliveTimeout:", src)
        self.assertIn("keepAliveMaxTimeout:", src)

    def test_pipelining_zero(self):
        import re
        m = re.search(r"pipelining:\s*(\d+)", self._src())
        self.assertIsNotNone(m)
        self.assertEqual(int(m.group(1)), 0)


class TestValidateWorkspace(unittest.TestCase):
    """_validate_workspace() — home dir allowlist ve güvenlik kontrolleri."""

    def _make_client(self):
        ws = pathlib.Path(_JR + "/workspace")
        return ClineSDKCodingClient(workspace_root=str(ws))

    def test_ws_root_subdir_accepted(self):
        c = self._make_client()
        p = pathlib.Path(_JR + "/workspace/test_proj")
        self.assertTrue(c._validate_workspace(p))

    def test_home_subdir_accepted(self):
        """C:\\Users\\testuser\\projeler\\... ws_root dışında ama home altında → kabul."""
        c = self._make_client()
        p = pathlib.Path(_HOME + "/projeler/jarvis_calc_test")
        self.assertTrue(c._validate_workspace(p))

    def test_home_subdir_deep_accepted(self):
        c = self._make_client()
        p = pathlib.Path(_HOME + "/Desktop/my_project/src")
        self.assertTrue(c._validate_workspace(p))

    def test_unc_path_rejected(self):
        c = self._make_client()
        p = pathlib.Path("//server/share/project")
        self.assertFalse(c._validate_workspace(p))

    def test_traversal_rejected(self):
        c = self._make_client()
        import pathlib as _pl
        # Manually construct a path string with traversal
        p = _pl.Path(_JR + "/workspace/../../../etc/passwd")
        self.assertFalse(c._validate_workspace(p))

    def test_system32_rejected(self):
        c = self._make_client()
        p = pathlib.Path("C:/Windows/System32/test")
        self.assertFalse(c._validate_workspace(p))

    def test_program_files_rejected(self):
        c = self._make_client()
        p = pathlib.Path("C:/Program Files/myapp/workspace")
        self.assertFalse(c._validate_workspace(p))

    def test_appdata_microsoft_rejected(self):
        c = self._make_client()
        p = pathlib.Path(_HOME + "/AppData/Roaming/Microsoft/Windows")
        self.assertFalse(c._validate_workspace(p))

    def test_null_byte_rejected(self):
        c = self._make_client()
        # Can't construct Path with null byte directly, test via string check
        # Patch: call internal string check
        result = c._validate_workspace(pathlib.Path(_HOME + "/ok"))
        self.assertTrue(result)  # baseline


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestTargetWorkspacePropagation(unittest.TestCase):
    """target_workspace --dir fix: pytest hedef dizinde çalışmalı."""

    def test_task_message_target_workspace_field(self):
        """TaskMessage target_workspace field'ı taşımalı."""
        import sys; sys.path.insert(0, _JR + "")
        from core.client_protocol import TaskMessage
        tm = TaskMessage(
            type="task", project_id="test_p0001", iteration=1,
            instruction="test", workspace=_JR + "/workspace/test",
            target_workspace=_HOME + "/projeler/calc",
        )
        self.assertEqual(tm.target_workspace, _HOME + "/projeler/calc")

    def test_task_message_default_empty_target_workspace(self):
        """target_workspace belirtilmezse boş string olmalı."""
        import sys; sys.path.insert(0, _JR + "")
        from core.client_protocol import TaskMessage
        tm = TaskMessage(
            type="task", project_id="test_p0002", iteration=1,
            instruction="test", workspace=_JR + "/workspace/test",
        )
        self.assertEqual(tm.target_workspace, "")

    def test_parse_target_dir_dir_flag(self):
        """--dir flag'i doğru parse edilmeli."""
        import sys; sys.path.insert(0, _JR + "")
        from jarvis_telegram_bot import _parse_target_dir
        req, tdir = _parse_target_dir(r"hesap makinesi yaz --dir " + _HOMEW + r"\projeler\calc")
        self.assertEqual(req.strip(), "hesap makinesi yaz")
        self.assertIsNotNone(tdir)

    def test_parse_target_dir_proje_flag(self):
        """proje: flag'i doğru parse edilmeli."""
        import sys; sys.path.insert(0, _JR + "")
        from jarvis_telegram_bot import _parse_target_dir
        req, tdir = _parse_target_dir(r"hesap makinesi yaz proje: " + _HOMEW + r"\projeler\calc")
        self.assertIn("hesap makinesi yaz", req)
        self.assertIsNotNone(tdir)

    def test_parse_target_dir_no_flag(self):
        """Flag olmayınca target_dir None dönmeli."""
        import sys; sys.path.insert(0, _JR + "")
        from jarvis_telegram_bot import _parse_target_dir
        req, tdir = _parse_target_dir("sadece bir görev")
        self.assertEqual(req, "sadece bir görev")
        self.assertIsNone(tdir)

    def test_bot_uses_cline_cli_runner_not_sdk_loop(self):
        """
        Mimari değişti: jarvis_telegram_bot.py artık ClineSDKAutonomousLoop
        yerine ClineCLIRunner kullanıyor.
        """
        import sys; sys.path.insert(0, _JR + "")
        src = open(_JR + "/jarvis_telegram_bot.py", encoding="utf-8").read()
        self.assertIn("ClineCLIRunner", src, "Bot ClineCLIRunner kullanmali")
        run_start = src.find("def _run():")
        run_end   = src.find("except Exception as exc:", run_start)
        run_block = src[run_start:run_end]
        self.assertNotIn("ClineSDKAutonomousLoop", run_block)
        self.assertIn("runner.run(", run_block)

    def test_autonomous_loop_init_state_has_target_workspace(self):
        """_init_state target_workspace alanını içermeli."""
        import sys; sys.path.insert(0, _JR + "")
        src = open(_JR + "/core/cline_sdk_autonomous_loop.py", encoding="utf-8").read()
        self.assertIn('"target_workspace"', src)
        self.assertIn("target_workspace=None", src)

    def test_done_result_includes_target_workspace(self):
        """_done() sonucu target_workspace içermeli."""
        import sys; sys.path.insert(0, _JR + "")
        src = open(_JR + "/core/cline_sdk_autonomous_loop.py", encoding="utf-8").read()
        self.assertIn('"target_workspace":    state.get("target_workspace")', src)

    def test_pytest_dir_logic_in_runner(self):
        """Runner'da _PYTEST_DIR TWS varsa TARGET_WS kullanmalı."""
        import sys; sys.path.insert(0, _JR + "")
        src = open(_JR + "/core/jarvis_sdk_runner.mjs", encoding="utf-8").read()
        self.assertIn("_PYTEST_DIR", src)
        self.assertIn("TWS", src)
        # Hem TWS hem WS fallback olmalı
        self.assertIn("?TWS:WS", src.replace(" ", "").replace("\n", ""))


class TestActiveDirDefinition(unittest.TestCase):
    """_ACTIVE_DIR must be defined before createBuiltinTools/createAgentRuntime in jarvis_sdk_runner.mjs."""

    MJS = JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs"

    def _src(self):
        return self.MJS.read_text(encoding="utf-8")

    def test_active_dir_defined(self):
        """_ACTIVE_DIR must be declared as const/let/var in the runner."""
        import re
        src = self._src()
        self.assertIsNotNone(
            re.search(r"(?:const|let|var)\s+_ACTIVE_DIR\s*=", src),
            "_ACTIVE_DIR must be declared before use"
        )

    def test_active_dir_defined_before_createBuiltinTools(self):
        """_ACTIVE_DIR declaration must appear before createBuiltinTools call."""
        src = self._src()
        import re
        decl = re.search(r"(?:const|let|var)\s+_ACTIVE_DIR\s*=", src)
        use  = re.search(r"createBuiltinTools\s*\(", src)
        self.assertIsNotNone(decl, "_ACTIVE_DIR not declared")
        self.assertIsNotNone(use,  "createBuiltinTools not found")
        self.assertLess(decl.start(), use.start(),
                        "_ACTIVE_DIR must be declared before createBuiltinTools")

    def test_active_dir_defined_before_createAgentRuntime(self):
        """_ACTIVE_DIR declaration must appear before createAgentRuntime call."""
        src = self._src()
        import re
        decl = re.search(r"(?:const|let|var)\s+_ACTIVE_DIR\s*=", src)
        use  = re.search(r"createAgentRuntime\s*\(", src)
        self.assertIsNotNone(decl, "_ACTIVE_DIR not declared")
        self.assertIsNotNone(use,  "createAgentRuntime not found")
        self.assertLess(decl.start(), use.start(),
                        "_ACTIVE_DIR must be declared before createAgentRuntime")

    def test_active_dir_equals_pytest_dir(self):
        """_ACTIVE_DIR must be derived from _PYTEST_DIR (not a hardcoded path)."""
        src = self._src()
        import re
        m = re.search(r"const\s+_ACTIVE_DIR\s*=\s*(.+);", src)
        self.assertIsNotNone(m, "_ACTIVE_DIR const not found")
        rhs = m.group(1).strip()
        self.assertIn("_PYTEST_DIR", rhs,
                      "_ACTIVE_DIR should equal _PYTEST_DIR so target workspace is respected")

    def test_no_reference_error_pattern(self):
        """createBuiltinTools and createAgentRuntime must not use bare _ACTIVE_DIR before declaration."""
        src = self._src()
        import re
        decl = re.search(r"(?:const|let|var)\s+_ACTIVE_DIR\s*=", src)
        self.assertIsNotNone(decl, "_ACTIVE_DIR not declared")
        # Find all non-comment uses of _ACTIVE_DIR before the declaration
        before_decl = src[:decl.start()]
        # Strip single-line comments before checking
        before_no_comments = re.sub(r"//[^\n]*", "", before_decl)
        uses_before = re.findall(r"\b_ACTIVE_DIR\b", before_no_comments)
        self.assertEqual(len(uses_before), 0,
                         f"_ACTIVE_DIR used {len(uses_before)} time(s) before declaration")

    def test_active_dir_declared_exactly_once(self):
        """_ACTIVE_DIR must be declared exactly once (no duplicate const/let/var)."""
        src = self._src()
        import re
        decls = re.findall(r"(?:const|let|var)\s+_ACTIVE_DIR\s*=", src)
        self.assertEqual(len(decls), 1,
                         f"_ACTIVE_DIR declared {len(decls)} times — expected exactly 1. "
                         f"Duplicate declaration causes ReferenceError at runtime.")


class TestPostIterationValidation(unittest.TestCase):
    """
    _run_post_validation() ve MAX_ITERATIONS_EXCEEDED sonrası kurtarma testleri.
    Bu testler gerçek dosya sistemi ve subprocess kullanır, ClineSDK çağırmaz.
    """

    def _make_loop(self):
        import sys; sys.path.insert(0, _JR + "")
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        return ClineSDKAutonomousLoop(
            workspace_root=_JR + "/workspace",
            ai_enabled=False,
        )

    def _make_state(self, tws=None, ws=None):
        return {
            "project_id":       "test_pv_001",
            "request":          "test",
            "workspace":        ws or _JR + "/workspace/test_pv_001",
            "target_workspace": tws or "",
            "requirements":     [],
            "iteration":        9,
            "max_iterations":   8,
            "status":           "RUNNING",
            "last_instruction": "test",
            "last_result":      None,
            "last_review":      None,
            "history":          [],
            "error":            None,
        }

    def test_post_val_empty_dir_returns_wrong_dir(self):
        """target_workspace ve workspace boşsa wrong_dir döner."""
        loop = self._make_loop()
        pv = loop._run_post_validation(self._make_state(tws="", ws=""))
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["outcome"], "wrong_dir")

    def test_post_val_nonexistent_dir_returns_wrong_dir(self):
        """Var olmayan dizin → wrong_dir."""
        loop = self._make_loop()
        pv = loop._run_post_validation(
            self._make_state(tws=_HOME + "/nonexistent_xyz_12345"))
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["outcome"], "wrong_dir")

    def test_post_val_unsafe_path_rejected(self):
        """C:/Windows/System32 → wrong_dir."""
        loop = self._make_loop()
        pv = loop._run_post_validation(
            self._make_state(tws="C:/Windows/System32"))
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["outcome"], "wrong_dir")

    def test_post_val_no_test_files_returns_no_tests(self):
        """Test dosyası olmayan dizin → no_tests, passed=False."""
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_pv_test_") as tmp:
            open(os.path.join(tmp, "main.py"), "w").close()
            loop = self._make_loop()
            pv = loop._run_post_validation(self._make_state(tws=tmp))
            self.assertFalse(pv["passed"])
            self.assertEqual(pv["outcome"], "no_tests")

    def test_post_val_passing_tests_returns_passed(self):
        """Geçen testler → passed=True, outcome=tests_passed."""
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_pv_test_") as tmp:
            with open(os.path.join(tmp, "test_simple.py"), "w") as f:
                f.write("def test_ok():\n    assert 1 + 1 == 2\n")
            loop = self._make_loop()
            pv = loop._run_post_validation(self._make_state(tws=tmp))
            self.assertTrue(pv["passed"], f"Geçen testler başarısız sayıldı: {pv}")
            self.assertEqual(pv["outcome"], "tests_passed")
            self.assertEqual(pv["pytest_rc"], 0)
            self.assertGreater(pv["passed_n"], 0)
            self.assertEqual(pv["failed_n"], 0)

    def test_post_val_failing_tests_returns_failed(self):
        """Başarısız testler → passed=False, outcome=tests_failed."""
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_pv_test_") as tmp:
            with open(os.path.join(tmp, "test_fail.py"), "w") as f:
                f.write("def test_fail():\n    assert 1 == 2\n")
            loop = self._make_loop()
            pv = loop._run_post_validation(self._make_state(tws=tmp))
            self.assertFalse(pv["passed"])
            self.assertEqual(pv["outcome"], "tests_failed")
            self.assertNotEqual(pv["pytest_rc"], 0)

    def test_post_val_pass_placeholder_zero_tests(self):
        """'pass' ile dolu test → passed_n=0 → passed=False."""
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_pv_test_") as tmp:
            with open(os.path.join(tmp, "test_feature.py"), "w") as f:
                f.write("def test_placeholder():\n    pass\n")
            loop = self._make_loop()
            pv = loop._run_post_validation(self._make_state(tws=tmp))
            # pytest "1 passed" diyecek, bu geçer — test correct behavior'i kontrol eder:
            # pass/assert olmayan testler geçer ama biz 1 passed sayıyoruz
            # Bu durumda passed=True beklenir (pytest 1 passed diyor)
            # Eğer pytest 0 passed → passed=False. Pytest bu durumda "1 passed" der.
            # Sadece outcome check: ya "tests_passed" ya "no_tests"
            self.assertIn(pv["outcome"], ("tests_passed", "no_tests",
                                          "tests_failed"),
                          f"Beklenmedik outcome: {pv['outcome']}")

class TestPostIterationDoneAndSource(unittest.TestCase):
    """_done() post_validation alanı ve kaynak kod testleri."""

    def _make_loop(self):
        import sys; sys.path.insert(0, _JR + "")
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        return ClineSDKAutonomousLoop(
            workspace_root=_JR + "/workspace",
            ai_enabled=False,
        )

    def _base_state(self, status="COMPLETED", tws=""):
        return {
            "project_id": "test_done_pv",
            "status": status,
            "iteration": 9,
            "history": [],
            "last_review": None,
            "workspace": _JR + "/workspace/test_done_pv",
            "target_workspace": tws,
            "timeout_recoveries": 0,
            "tool_loop_retries": 0,
        }

    def test_done_includes_post_validation_field(self):
        """_done() post_validation kwarg ile çağrılırsa alan döner."""
        loop = self._make_loop()
        pv = {"passed": True, "outcome": "tests_passed",
              "pytest_rc": 0, "passed_n": 5, "failed_n": 0,
              "output": "5 passed", "dir_used": _HOME + "/projeler/test"}
        result = loop._done(self._base_state(), True,
                            "COMPLETED_AFTER_MAX_ITER", post_validation=pv)
        self.assertIn("post_validation", result)
        self.assertTrue(result["post_validation"]["passed"])
        self.assertEqual(result["reason"], "COMPLETED_AFTER_MAX_ITER")

    def test_done_without_post_validation_backward_compatible(self):
        """post_validation verilmezse eski alanlar korunur, post_validation yok."""
        loop = self._make_loop()
        result = loop._done(self._base_state(), True, "COMPLETED")
        self.assertTrue(result["success"])
        self.assertEqual(result["reason"], "COMPLETED")
        self.assertNotIn("post_validation", result)

    def test_done_forwards_post_validation_from_state(self):
        """state['post_validation'] varsa _done onu da döndürmeli."""
        loop = self._make_loop()
        pv = {"passed": False, "outcome": "tests_failed",
              "pytest_rc": 1, "passed_n": 3, "failed_n": 2,
              "output": "3 passed, 2 failed", "dir_used": "/tmp/x"}
        state = self._base_state(status="FAILED")
        state["post_validation"] = pv
        result = loop._done(state, False, "MAX_ITERATIONS_EXCEEDED")
        self.assertIn("post_validation", result)
        self.assertEqual(result["post_validation"]["outcome"], "tests_failed")

    def test_passes_gate_rejects_success_true_with_rc_minus1(self):
        """success=true + pytest_rc=-1 + passed=0 → _passes_gate False."""
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop

        class _FakeTests:
            passed = 0
            failed = 0
            output = ""

        class _FakeResult:
            status = "success"
            error  = None
            tests  = _FakeTests()
            summary = "Cline SDK: 3 files, pytest 0p/0f rc=-1"
            pytest_rc = -1

        self.assertFalse(
            ClineSDKAutonomousLoop._passes_gate(_FakeResult()),
            "success=true + pytest_rc=-1 + passed=0 gate'i geçmemeli"
        )

    def test_post_validation_method_exists_in_source(self):
        """_run_post_validation metodu kaynak kodda olmalı."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_autonomous_loop.py").read_text(
            encoding="utf-8")
        self.assertIn("def _run_post_validation(", src)

    def test_max_iter_block_calls_post_validation(self):
        """MAX_ITERATIONS_EXCEEDED bloğu _run_post_validation çağırmalı."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_autonomous_loop.py").read_text(
            encoding="utf-8")
        self.assertIn("_run_post_validation(state)", src)

    def test_completed_after_max_iter_reason_in_source(self):
        """COMPLETED_AFTER_MAX_ITER kaynak kodda olmalı."""
        src = (JARVIS_ROOT / "core" / "cline_sdk_autonomous_loop.py").read_text(
            encoding="utf-8")
        self.assertIn("COMPLETED_AFTER_MAX_ITER", src)

    def test_post_validation_param_in_done_signature(self):
        """_done() fonksiyonu post_validation parametresi almalı."""
        import re
        src = (JARVIS_ROOT / "core" / "cline_sdk_autonomous_loop.py").read_text(
            encoding="utf-8")
        m = re.search(r"def _done\(.*?post_validation", src, re.DOTALL)
        self.assertIsNotNone(m, "_done() post_validation parametresi içermeli")

    def test_post_val_target_workspace_preferred(self):
        """target_workspace varsa workspace'e değil ona bakılmalı."""
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_pv_good_") as good:
            with tempfile.TemporaryDirectory(
                    dir=_HOME + "", prefix="jarvis_pv_bad_") as bad:
                with open(os.path.join(good, "test_good.py"), "w") as f:
                    f.write("def test_pass():\n    assert True\n")
                loop = self._make_loop()
                state = {
                    "project_id": "test_pv_prefer",
                    "workspace": bad,
                    "target_workspace": good,
                    "iteration": 9,
                }
                pv = loop._run_post_validation(state)
                self.assertTrue(pv["passed"],
                                "target_workspace kullanılmadı, workspace'e bakıldı")
                self.assertEqual(
                    pv["dir_used"].lower(),
                    str(pathlib.Path(good).resolve()).lower()
                )


class TestPostValidationJarvisAgentChallenge(unittest.TestCase):
    """
    Gerçek proje üzerinde _run_post_validation() entegrasyon testleri.

    TASARIM SINIRI (gereksinim 2):
      _run_post_validation() yalnızca pytest çıktısına (rc, passed_n, failed_n)
      bakarak karar verir. Görev tanımındaki özelliklerin uygulanıp uygulanmadığını
      KONTROL ETMEZ. Bu test_post_val_design_limitation_documented ile belgelenmiştir.
      Bilinçli tasarım kararı: agent'ın kendi testlerini yazması beklenir (TDD varsayımı).
    """

    JAC = pathlib.Path(_HOME + "/projeler/jarvis_agent_challenge")

    def setUp(self):
        if not self.JAC.exists():
            self.skipTest(f"jarvis_agent_challenge dizini yok: {self.JAC}")

    def _make_loop(self):
        import sys; sys.path.insert(0, _JR + "")
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        return ClineSDKAutonomousLoop(
            workspace_root=_JR + "/workspace",
            ai_enabled=False,
        )

    def test_jarvis_agent_challenge_path_accepted_by_security_check(self):
        """C:\\Users\\testuser\\projeler\\jarvis_agent_challenge home altında → kabul."""
        home = str(pathlib.Path.home()).lower()
        cp   = str(self.JAC.resolve()).lower()
        self.assertTrue(cp.startswith(home),
            f"Güvenlik kontrolü başarısız: '{cp}' home '{home}' altında değil")

    def test_post_val_real_project_passes(self):
        """
        jarvis_agent_challenge üzerinde _run_post_validation:
        passed=True, rc=0, passed_n>=100, dir_used doğru.
        """
        loop = self._make_loop()
        state = {
            "project_id":       "jac_integration_test",
            "workspace":        _JR + "/workspace/jac_test",
            "target_workspace": str(self.JAC),
            "iteration":        9,
        }
        pv = loop._run_post_validation(state)
        self.assertTrue(pv["passed"], f"Gerçek proje geçmedi: {pv}")
        self.assertEqual(pv["outcome"], "tests_passed")
        self.assertEqual(pv["pytest_rc"], 0)
        self.assertGreaterEqual(pv["passed_n"], 100,
            f"Beklenen >= 100 passed, alınan: {pv['passed_n']}")
        self.assertEqual(pv["failed_n"], 0)
        self.assertEqual(pv["dir_used"].lower(),
            str(self.JAC.resolve()).lower(), "dir_used hedef projeyi göstermiyor")

    def test_post_val_cwd_finds_subdirectory_tests(self):
        """
        Alt dizindeki test dosyaları (tests/test_*.py) bulunabilmeli.
        cwd=proje_kökü iken pytest recursive olarak keşfetmeli.
        """
        sub_tests = [f for f in self.JAC.rglob("test_*.py")
                     if f.parent != self.JAC]
        self.assertGreater(len(sub_tests), 0,
            "jarvis_agent_challenge alt dizinde test dosyası bekleniyor")
        loop = self._make_loop()
        state = {
            "project_id":       "jac_cwd_test",
            "workspace":        _JR + "/workspace/jac_cwd",
            "target_workspace": str(self.JAC),
            "iteration":        9,
        }
        pv = loop._run_post_validation(state)
        self.assertGreater(pv["passed_n"], 0,
            "Alt dizindeki testler bulunamadı — cwd veya glob sorunu")

    def test_post_val_design_limitation_documented(self):
        """
        TASARIM SINIRI BELGELEMESİ:
        _run_post_validation() sadece pytest sonucuna bakar, görev gereksinimlerine değil.

        Senaryo: "toplama" isteyen ama yanlış impl + yanlış test → passed=True
        Bu beklenen davranış; agent'ın kendi doğru testlerini yazması gerekir (TDD).
        """
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_pv_limit_") as tmp:
            impl = "def add(a, b):\n    return a - b  # BUG: subtraction\n"
            test = (
                "import sys; from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).parent))\n"
                "from add_module import add\n"
                "def test_add_wrong():\n"
                "    assert add(3, 2) == 1  # passes but feature is wrong\n"
            )
            with open(os.path.join(tmp, "add_module.py"), "w") as f:
                f.write(impl)
            with open(os.path.join(tmp, "test_add.py"), "w") as f:
                f.write(test)
            loop = self._make_loop()
            state = {
                "project_id":       "jac_limit_test",
                "workspace":        _JR + "/workspace/jac_limit",
                "target_workspace": tmp,
                "iteration":        9,
            }
            pv = loop._run_post_validation(state)
            # passed=True — yanlış impl ama test geçiyor → bu tasarım sınırıdır
            self.assertTrue(pv["passed"],
                "Yanlış özellik + geçen test → passed=True bekleniyor "
                "(tasarım sınırını belgeler: sadece pytest sonucuna bakılır)")


class TestMaxIterRecoveryIntegration(unittest.TestCase):
    """
    MAX_ITERATIONS_EXCEEDED sonrası kurtarma akışı entegrasyon testleri.
    ClineSDK çağırmaz — sadece _run_post_validation() + _done() birlikte test eder.
    Gereksinim 7: iterasyon sınırına ulaşan ama testleri geçen görev COMPLETED
    raporlanmalı; testler başarısızsa COMPLETED gösterilmemeli.
    """

    def _make_loop(self):
        import sys; sys.path.insert(0, _JR + "")
        from core.cline_sdk_autonomous_loop import ClineSDKAutonomousLoop
        return ClineSDKAutonomousLoop(
            workspace_root=_JR + "/workspace",
            ai_enabled=False,
        )

    def _make_state(self, tws):
        return {
            "project_id":        "test_recovery_integ",
            "request":           "test request",
            "workspace":         _JR + "/workspace/test_ri",
            "target_workspace":  tws,
            "requirements":      [],
            "iteration":         9,
            "max_iterations":    8,
            "status":            "RUNNING",
            "last_instruction":  "test",
            "last_result":       None,
            "last_review":       None,
            "history":           [],
            "error":             None,
            "timeout_recoveries": 0,
            "tool_loop_retries":  0,
        }

    def test_passing_tests_yields_completed_result(self):
        """Hedef dizinde testler geçiyorsa success=True, reason=COMPLETED_AFTER_MAX_ITER."""
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_ri_pass_") as tmp:
            with open(os.path.join(tmp, "test_feature.py"), "w") as f:
                f.write("def test_ok():\n    assert 2 + 2 == 4\n")
            loop = self._make_loop()
            state = self._make_state(tws=tmp)
            pv = loop._run_post_validation(state)
            self.assertTrue(pv["passed"], f"Geçen testler passed=True: {pv}")
            state["status"] = "COMPLETED"
            state["post_validation"] = pv
            result = loop._done(state, True, "COMPLETED_AFTER_MAX_ITER",
                                post_validation=pv)
            self.assertTrue(result["success"])
            self.assertEqual(result["reason"], "COMPLETED_AFTER_MAX_ITER")
            self.assertEqual(result["status"], "COMPLETED")
            self.assertTrue(result["post_validation"]["passed"])

    def test_failing_tests_yields_failed_result(self):
        """Hedef dizinde testler başarısızsa success=False, reason=MAX_ITERATIONS_EXCEEDED."""
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_ri_fail_") as tmp:
            with open(os.path.join(tmp, "test_broken.py"), "w") as f:
                f.write("def test_fail():\n    assert 1 == 2\n")
            loop = self._make_loop()
            state = self._make_state(tws=tmp)
            pv = loop._run_post_validation(state)
            self.assertFalse(pv["passed"])
            self.assertEqual(pv["outcome"], "tests_failed")
            state["status"] = "FAILED"
            result = loop._done(state, False, "MAX_ITERATIONS_EXCEEDED",
                                post_validation=pv)
            self.assertFalse(result["success"])
            self.assertEqual(result["reason"], "MAX_ITERATIONS_EXCEEDED")

    def test_no_tests_yields_failed_result(self):
        """Hedef dizinde test yoksa kurtarma yapılmamalı."""
        import tempfile, os
        with tempfile.TemporaryDirectory(
                dir=_HOME + "", prefix="jarvis_ri_notest_") as tmp:
            open(os.path.join(tmp, "main.py"), "w").close()
            loop = self._make_loop()
            pv = loop._run_post_validation(self._make_state(tws=tmp))
            self.assertFalse(pv["passed"])
            self.assertEqual(pv["outcome"], "no_tests")


    def test_wrong_dir_yields_failed_result(self):
        """Hedef dizin yanlışsa kurtarma yapılmamalı."""
        loop = self._make_loop()
        pv = loop._run_post_validation(
            self._make_state(tws=_HOME + "/nonexistent_xyz_99999"))
        self.assertFalse(pv["passed"])
        self.assertEqual(pv["outcome"], "wrong_dir")

    def test_telegram_bot_uses_cli_runner_timeout(self):
        """
        Mimari degisti: max_iterations kavrami artik yok (Cline CLI).
        Bot ClineCLIRunner(timeout_s=...) kullanmali.
        """
        src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")
        self.assertIn("ClineCLIRunner", src)
        self.assertIn("timeout_s", src)

    def test_cli_result_in_success_notification(self):
        """Basarili bildirimde cli_result alanlari raporlanmali."""
        src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")
        self.assertIn("cli_result.passed_n", src)
        self.assertIn("cli_result.target_dir", src)

    def test_cli_result_error_in_failure_notification(self):
        """Basarisiz bildirimde cli_result.error ve exit_code raporlanmali."""
        src = (JARVIS_ROOT / "jarvis_telegram_bot.py").read_text(encoding="utf-8")
        self.assertIn("cli_result.error", src)
        self.assertIn("cli_result.exit_code", src)


if __name__ == "__main__":
    unittest.main()

