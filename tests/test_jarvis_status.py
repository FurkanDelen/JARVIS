"""tests/test_jarvis_status.py — jarvis_status.py regresyon testleri."""
import pathlib as _pl_home
_JR = _pl_home.Path(__file__).resolve().parents[1].as_posix()   # JARVIS root (posix)
_JRW = str(_pl_home.Path(__file__).resolve().parents[1])        # JARVIS root (windows)
_HOME = _pl_home.Path.home().as_posix()
_HOMEW = str(_pl_home.Path.home())

import json, pathlib, sys, tempfile, time, unittest
from unittest import mock
ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


def _mk(pid="ab_cd", task_id="ab", outcome="completed_tests_passed",
        success=True, passed_n=13, failed_n=0, pytest_rc=0, duration_s=74.0,
        target_dir=_HOMEW + r"\projeler\jarvis_calc_test",
        model_id="claude-sonnet-4-5", iterations=2):
    return {"schema_version": 2, "pid": pid, "task_id": task_id,
            "cline_session_id": "s", "completed_at": "2026-10-26T01:00:00",
            "outcome": outcome, "success": success,
            "exit_code": 0 if success else 1, "iterations": iterations,
            "say_summary_len": 200, "run_result_text_len": 1800, "report_pages": 1,
            "passed_n": passed_n, "failed_n": failed_n, "pytest_rc": pytest_rc,
            "duration_s": duration_s, "target_dir": target_dir,
            "model_id": model_id, "model_provider": "openai-compatible"}


class TestReadCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tr = pathlib.Path(self.tmp.name) / "tr"
        self.tr.mkdir()
    def tearDown(self): self.tmp.cleanup()
    def _w(self, pid, **kw):
        (self.tr / f"{pid}.json").write_text(json.dumps(_mk(pid=pid, **kw)), "utf-8")

    def test_empty(self):
        import core.jarvis_status as js
        with mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr):
            self.assertEqual(js._read_cli_task_results(), [])

    def test_single(self):
        self._w("p1")
        import core.jarvis_status as js
        with mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr):
            r = js._read_cli_task_results()
        self.assertEqual(r[0]["pid"], "p1")

    def test_newest_first(self):
        self._w("old"); time.sleep(0.06); self._w("new")
        import core.jarvis_status as js
        with mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr):
            r = js._read_cli_task_results()
        self.assertEqual(r[0]["pid"], "new")

    def test_corrupt_skipped(self):
        (self.tr / "bad.json").write_text("X", "utf-8"); self._w("ok")
        import core.jarvis_status as js
        with mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr):
            r = js._read_cli_task_results()
        self.assertEqual(len(r), 1); self.assertEqual(r[0]["pid"], "ok")


class TestCliResultAsStatus(unittest.TestCase):
    def _s(self, **kw):
        import core.jarvis_status as js
        return js._cli_result_as_status(_mk(**kw))

    def test_passed(self):
        st = self._s(passed_n=13, pytest_rc=0)
        self.assertEqual(st["status"], "COMPLETED")
        self.assertIn("13", st["stage"])

    def test_no_tests(self):
        st = self._s(outcome="completed_no_tests", passed_n=0, pytest_rc=-1)
        self.assertEqual(st["status"], "COMPLETED")
        self.assertIn("test", st["stage"].lower())

    def test_validation_error(self):
        st = self._s(outcome="completed_validation_error", pytest_rc=2)
        self.assertEqual(st["status"], "COMPLETED")
        self.assertIn("rc=2", st["stage"])

    def test_killed(self):
        st = self._s(outcome="killed", success=False, duration_s=905.0)
        self.assertEqual(st["status"], "FAILED")
        self.assertIn("905", st["stage"])

    def test_failed(self):
        self.assertEqual(self._s(outcome="failed", success=False)["status"], "FAILED")

    def test_proj_name(self):
        st = self._s(target_dir=_HOMEW + r"\projeler\jarvis_calc_test")
        self.assertEqual(st["project_name"], "jarvis_calc_test")

    def test_no_target(self):
        st = self._s(target_dir="", pid="mypid_x")
        self.assertIn("mypid_x", st["project_name"])

    def test_has_project(self): self.assertTrue(self._s()["has_project"])
    def test_zero_iter(self): self.assertEqual(self._s(iterations=0)["iteration"], 1)

class TestCliPriority(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tr = pathlib.Path(self.tmp.name) / "tr"
        self.tr.mkdir()
    def tearDown(self): self.tmp.cleanup()
    def _w(self, pid="cli_001", **kw):
        (self.tr / f"{pid}.json").write_text(json.dumps(_mk(pid=pid, **kw)), "utf-8")

    def _no_tq(self):
        """task_queue bos mock — sadece CLI/SDK kaynaklarini test et."""
        from unittest.mock import MagicMock
        tq = MagicMock()
        tq.get_active.return_value = None
        tq.get_last_completed.return_value = None
        tq.get_last_failed.return_value = None
        tq.queue_length.return_value = 0
        import core.task_queue as tqm
        return mock.patch.object(tqm, "get_task_queue", return_value=tq)

    def test_cli_used(self):
        self._w("cli_001")
        import core.jarvis_status as js
        with self._no_tq(), mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE",
                               pathlib.Path(self.tmp.name) / "no_active.json"):
            st = js.get_current_status()
        self.assertEqual(st["engine"], "Cline CLI")
        self.assertEqual(st["project_id"], "cli_001")

    def test_cli_beats_sdk(self):
        self._w("cli_new")
        import core.jarvis_status as js
        ff = pathlib.Path(self.tmp.name) / "f.json"
        ff.write_text("{}", "utf-8")
        fsdk = [{"project_id": "sdk_old", "status": "FAILED", "created_at": 0,
                 "request": "old", "error": "IDENTICAL_FIX_LOOP", "_file": ff}]
        with self._no_tq(), mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE",
                               pathlib.Path(self.tmp.name) / "no_active.json"), \
             mock.patch.object(js, "_read_sdk_states", return_value=fsdk):
            st = js.get_current_status()
        self.assertEqual(st["engine"], "Cline CLI")
        self.assertNotEqual(st.get("project_id"), "sdk_old")

    def test_fallback_to_sdk(self):
        e = pathlib.Path(self.tmp.name) / "e"; e.mkdir()
        ff = pathlib.Path(self.tmp.name) / "s.json"
        ff.write_text(json.dumps({"project_id": "sdk_fb", "status": "COMPLETED",
                                   "created_at": 0, "request": "t"}), "utf-8")
        fsdk = [{"project_id": "sdk_fb", "status": "COMPLETED",
                 "created_at": 0, "request": "t", "_file": ff}]
        import core.jarvis_status as js
        with self._no_tq(), mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", e), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE",
                               pathlib.Path(self.tmp.name) / "no_active.json"), \
             mock.patch.object(js, "_read_sdk_states", return_value=fsdk), \
             mock.patch.object(js, "_read_native_states", return_value=[]), \
             mock.patch.object(js, "_read_active_project", return_value=None):
            st = js.get_current_status()
        self.assertEqual(st.get("project_id"), "sdk_fb")

    def test_no_data(self):
        e = pathlib.Path(self.tmp.name) / "e2"; e.mkdir()
        import core.jarvis_status as js
        with self._no_tq(), mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", e), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE",
                               pathlib.Path(self.tmp.name) / "no_active.json"), \
             mock.patch.object(js, "_read_sdk_states", return_value=[]), \
             mock.patch.object(js, "_read_native_states", return_value=[]), \
             mock.patch.object(js, "_read_active_project", return_value=None):
            self.assertFalse(js.get_current_status().get("has_project", True))


class TestFormatMsg(unittest.TestCase):
    def _fmt(self, **kw):
        import core.jarvis_status as js
        return js.format_durum_message(js._cli_result_as_status(_mk(**kw)))

    def test_passed_shown(self):
        msg = self._fmt(passed_n=13, pytest_rc=0)
        self.assertIn("13", msg); self.assertIn("pytest_rc=0", msg)

    def test_no_block_negative_rc(self):
        self.assertNotIn("pytest_rc=-1",
                         self._fmt(outcome="killed", success=False, pytest_rc=-1))

    def test_failed_shown(self):
        self.assertIn("pytest_rc=1",
                      self._fmt(outcome="failed", success=False, failed_n=3, pytest_rc=1))

    def test_engine(self): self.assertIn("Cline CLI", self._fmt())

    def test_no_project(self):
        import core.jarvis_status as js
        self.assertIn("aktif proje yok",
                      js.format_durum_message({"has_project": False}))

    def test_secret_redacted(self):
        import core.jarvis_status as js
        st = js._cli_result_as_status(_mk())
        st["last_activity"] = "api_key=sk-secret123"
        self.assertNotIn("sk-secret123", js.format_durum_message(st))


class TestAcceptance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tr = pathlib.Path(self.tmp.name) / "tr"
        self.tr.mkdir()
    def tearDown(self): self.tmp.cleanup()
    def _w(self, pid, passed_n):
        (self.tr / f"{pid}.json").write_text(
            json.dumps(_mk(pid=pid, passed_n=passed_n,
                           task_id=pid.split("_")[0])), "utf-8")

    def _no_tq(self):
        from unittest.mock import MagicMock
        tq = MagicMock()
        tq.get_active.return_value = None
        tq.get_last_completed.return_value = None
        tq.get_last_failed.return_value = None
        tq.queue_length.return_value = 0
        import core.task_queue as tqm
        return mock.patch.object(tqm, "get_task_queue", return_value=tq)

    def test_b_after_a(self):
        self._w("ta_u1", 5); time.sleep(0.06); self._w("tb_u2", 12)
        import core.jarvis_status as js
        no_atf = pathlib.Path(self.tmp.name) / "no_active.json"
        with self._no_tq(), \
             mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE", no_atf):
            st = js.get_current_status()
        self.assertEqual(st["project_id"], "tb_u2")
        self.assertEqual(st["passed_n"], 12)

    def test_no_mix(self):
        self._w("tx_a", 7); time.sleep(0.06); self._w("ty_b", 3)
        import core.jarvis_status as js
        no_atf = pathlib.Path(self.tmp.name) / "no_active.json"
        with self._no_tq(), \
             mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE", no_atf):
            st = js.get_current_status()
        self.assertEqual(st["passed_n"], 3)


class TestActiveTask(unittest.TestCase):
    """active_task.json tabanlı RUNNING görev tespiti testleri."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.atf = pathlib.Path(self.tmp.name) / "active_task.json"
        self.tr  = pathlib.Path(self.tmp.name) / "tr"
        self.tr.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _write_active(self, req_hash="abc123456789", request="test görevi",
                      target_dir=_HOMEW + r"\projeler\silver_bullet_v4",
                      started_at=None):
        d = {"req_hash": req_hash, "request": request, "target_dir": target_dir,
             "started_at": started_at or time.strftime("%Y-%m-%dT%H:%M:%S"),
             "status": "RUNNING"}
        self.atf.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")

    def _write_cli(self, pid="old_task_u1", passed_n=13):
        (self.tr / f"{pid}.json").write_text(
            json.dumps(_mk(pid=pid, passed_n=passed_n,
                           task_id=pid.split("_")[0])), "utf-8")

    def _no_tq(self):
        from unittest.mock import MagicMock
        tq = MagicMock()
        tq.get_active.return_value = None
        tq.get_last_completed.return_value = None
        tq.get_last_failed.return_value = None
        tq.queue_length.return_value = 0
        import core.task_queue as tqm
        return mock.patch.object(tqm, "get_task_queue", return_value=tq)

    def test_active_task_returns_running(self):
        self._write_active()
        import core.jarvis_status as js
        with self._no_tq(), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf), \
             mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr):
            st = js.get_current_status()
        self.assertEqual(st["status"], "RUNNING")
        self.assertEqual(st["engine"], "Cline CLI")

    def test_active_beats_old_cli(self):
        """Aktif görev varken eski task_results'a düşmemeli."""
        self._write_active(req_hash="newrequesthash",
                           target_dir=_JRW + r"\workspace\silver_bullet_v4")
        self._write_cli("old_f6c46d_fe69", passed_n=13)
        import core.jarvis_status as js
        with self._no_tq(), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf), \
             mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr):
            st = js.get_current_status()
        self.assertEqual(st["status"], "RUNNING")
        self.assertNotEqual(st.get("project_id"), "old_f6c46d_fe69")
        self.assertNotIn("jarvis_calc_test", st.get("project_name", ""))

    def test_project_name_from_dir(self):
        self._write_active(target_dir=_JRW + r"\workspace\silver_bullet_v4")
        import core.jarvis_status as js
        with mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf):
            st = js._active_task_as_status(js._read_active_task())
        self.assertEqual(st["project_name"], "silver_bullet_v4")

    def test_is_active_running_flag(self):
        self._write_active()
        import core.jarvis_status as js
        with mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf):
            st = js._active_task_as_status(js._read_active_task())
        self.assertTrue(st.get("_is_active_running"))
        self.assertFalse(st.get("_is_last_completed", False))

    def test_cli_result_has_last_completed_flag(self):
        self._write_cli("cli_result_001", passed_n=5)
        import core.jarvis_status as js
        nonexist = pathlib.Path(self.tmp.name) / "no.json"
        with self._no_tq(), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE", nonexist), \
             mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr):
            st = js.get_current_status()
        self.assertTrue(st.get("_is_last_completed"))
        self.assertFalse(st.get("_is_active_running", False))

    def test_stale_active_task_ignored(self):
        """2 saatten eski active_task.json stale sayılmalı."""
        self._write_active()
        import os
        old_time = time.time() - 3 * 3600
        os.utime(str(self.atf), (old_time, old_time))
        self._write_cli("cli_recent", passed_n=7)
        import core.jarvis_status as js
        with self._no_tq(), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf), \
             mock.patch.object(js, "_CLI_TASK_RESULTS_DIR", self.tr):
            st = js.get_current_status()
        self.assertNotEqual(st.get("status"), "RUNNING")
        self.assertEqual(st.get("project_id"), "cli_recent")

    def test_format_running_shows_aktif_gorev(self):
        """RUNNING görev 'AKTİF GÖREV' başlığı göstermeli."""
        self._write_active(target_dir=_JRW + r"\workspace\silver_bullet_v4")
        import core.jarvis_status as js
        with mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf):
            st = js._active_task_as_status(js._read_active_task())
            msg = js.format_durum_message(st)
        self.assertIn("AKTİF GÖREV", msg)
        self.assertNotIn("Son Tamamlanan", msg)

    def test_format_last_completed_label(self):
        """Tamamlanan görev 'Son Tamamlanan Görev' göstermeli."""
        import core.jarvis_status as js
        st = js._cli_result_as_status(_mk(passed_n=13))
        st["_is_last_completed"] = True
        msg = js.format_durum_message(st)
        self.assertIn("Son Tamamlanan", msg)
        self.assertNotIn("AKTİF GÖREV", msg)

    def test_no_active_task_file_returns_none(self):
        """active_task.json yoksa None dönmeli."""
        import core.jarvis_status as js
        nonexist = pathlib.Path(self.tmp.name) / "nonexistent.json"
        with mock.patch.object(js, "_ACTIVE_TASK_FILE", nonexist):
            self.assertIsNone(js._read_active_task())


class TestStaleDetection(unittest.TestCase):
    """Task A senaryosu: RUNNING ama active_task.json yok ve target_dir bos."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tr  = pathlib.Path(self.tmp.name) / "tr"
        self.tr.mkdir()
        self.atf = pathlib.Path(self.tmp.name) / "active_task.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _mk_tq_active(self, task_id="3e24172f696a_7df7371b",
                      req_hash="3e24172f696a", target_dir=""):
        rec = mock.MagicMock()
        rec.task_id    = task_id
        rec.req_hash   = req_hash
        rec.target_dir = target_dir
        rec.started_at = "2026-10-26T11:54:18"
        rec.status     = "RUNNING"
        rec.elapsed_s.return_value = 2000.0
        return rec

    def _mk_tq(self, active_rec=None, q_len=1):
        tq = mock.MagicMock()
        tq.get_active.return_value         = active_rec
        tq.get_last_completed.return_value = None
        tq.get_last_failed.return_value    = None
        tq.queue_length.return_value       = q_len
        return tq

    def test_empty_target_dir_is_stale(self):
        """target_dir bos RUNNING gorev STALE olmali."""
        import core.jarvis_status as js
        rec = self._mk_tq_active(target_dir="")
        tq  = self._mk_tq(active_rec=rec)
        with mock.patch("core.task_queue.get_task_queue", return_value=tq), \
             mock.patch("core.jarvis_status.get_task_queue", return_value=tq,
                        create=True), \
             mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf):
            # get_current_status içinde lazy import var — doğrudan inject
            import core.task_queue as ctq
            orig = ctq.get_task_queue
            try:
                ctq.get_task_queue = lambda: tq
                st = js.get_current_status()
            finally:
                ctq.get_task_queue = orig
        self.assertEqual(st["status"], "STALE")
        self.assertTrue(st.get("_is_stale"))
        self.assertFalse(st.get("_is_active_running"))

    def test_stale_error_message_informative(self):
        """STALE gorev icin anlamli hata mesaji olmali."""
        import core.jarvis_status as js
        import core.task_queue as ctq
        rec = self._mk_tq_active(target_dir="")
        tq  = self._mk_tq(active_rec=rec)
        orig = ctq.get_task_queue
        try:
            ctq.get_task_queue = lambda: tq
            with mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf):
                st = js.get_current_status()
        finally:
            ctq.get_task_queue = orig
        self.assertIn("Hedef dizin", st.get("error", ""))

    def test_running_with_valid_target_not_stale(self):
        """Gecerli target_dir ve taze active_task.json varsa RUNNING olmali."""
        import core.jarvis_status as js
        import core.task_queue as ctq
        self.atf.write_text(json.dumps({
            "req_hash": "abc", "request": "test",
            "target_dir": _HOMEW + r"\projeler\jarvis_calc_test",
            "started_at": "2026-10-26T12:00:00", "status": "RUNNING",
        }), "utf-8")
        rec = self._mk_tq_active(
            target_dir=_HOMEW + r"\projeler\jarvis_calc_test",
            req_hash="abc")
        rec.elapsed_s.return_value = 120.0
        tq  = self._mk_tq(active_rec=rec)
        orig = ctq.get_task_queue
        try:
            ctq.get_task_queue = lambda: tq
            with mock.patch.object(js, "_ACTIVE_TASK_FILE", self.atf):
                st = js.get_current_status()
        finally:
            ctq.get_task_queue = orig
        self.assertEqual(st["status"], "RUNNING")
        self.assertFalse(st.get("_is_stale", False))
        self.assertTrue(st.get("_is_active_running"))

    def test_format_stale_shows_warning(self):
        """STALE gorev format_durum_message'da uyari gostermeli."""
        import core.jarvis_status as js
        st = {
            "has_project": True, "project_id": "3e24172f696a_7df7371b",
            "project_name": "3e24172f696a", "status": "STALE",
            "engine": "Cline CLI", "iteration": 1,
            "timeout_recoveries": 0, "tool_loop_retries": 0,
            "human_intervention": 0, "duration_s": 2000.0,
            "last_activity": "Baslatildi: 2026-10-26T11:54:18",
            "workspace": None, "experiments": None,
            "error": "Hedef dizin bos", "stage": "STALE: Hedef dizin bos",
            "progress_pct": None, "passed_n": None, "failed_n": None,
            "pytest_rc": None, "_is_active_running": False, "_is_stale": True,
        }
        msg = js.format_durum_message(st)
        self.assertIn("STALE", msg)
        self.assertNotIn("AKTİF GÖREV", msg)


class TestEmptyTargetDirValidation(unittest.TestCase):
    """Bos target_dir gorev olusturmayi engellemeli (Fix 2)."""

    def _make_tq(self, td_path):
        """Global queue dosyasini gecici dizine yonlendirir."""
        import core.task_queue as ctq
        tmp_dir  = td_path / "task_queue"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_file = tmp_dir / "queue.json"
        orig_dir  = ctq._QUEUE_DIR
        orig_file = ctq._QUEUE_FILE
        ctq._QUEUE_DIR  = tmp_dir
        ctq._QUEUE_FILE = tmp_file
        tq = ctq.PersistentTaskQueue()
        return tq, orig_dir, orig_file

    def _restore_tq(self, orig_dir, orig_file):
        import core.task_queue as ctq
        ctq._QUEUE_DIR  = orig_dir
        ctq._QUEUE_FILE = orig_file

    def test_empty_target_dir_raises_before_enqueue(self):
        """Bos target_dir: enqueue() ValueError firlatmali, kuyruga girmemeli."""
        with tempfile.TemporaryDirectory() as td:
            tq, od, of = self._make_tq(pathlib.Path(td))
            try:
                with self.assertRaises(ValueError) as ctx:
                    tq.enqueue(req_hash="emptytargettest", prompt="test",
                               target_dir="", chat_id="999")
                self.assertIn("Hedef dizin", str(ctx.exception))
                # Kuyruk temiz kalmali
                self.assertIsNone(tq.get_active())
                self.assertEqual(tq.queue_length(), 0)
            finally:
                self._restore_tq(od, of)

    def test_queued_task_preserved_after_failed_running(self):
        """RUNNING gorev FAILED olunca QUEUED gorev kuyrukta kalmali."""
        with tempfile.TemporaryDirectory() as td:
            tq, od, of = self._make_tq(pathlib.Path(td))
            try:
                # Artik gecerli target_dir gerekiyor
                tq.enqueue(req_hash="taskA", prompt="gorev A",
                           target_dir=r"C:\proj\a", chat_id="1")
                tq.enqueue(req_hash="taskB", prompt="hesap makinesi yaz",
                           target_dir=r"C:\proj\b", chat_id="2")
                a = tq.start_next()
                self.assertEqual(a.req_hash, "taskA")
                self.assertEqual(tq.queue_length(), 1)
                tq.finish(a.task_id, "FAILED",
                          error="Hedef dizin belirtilmedi",
                          outcome="failed_no_target_dir")
                self.assertEqual(tq.queue_length(), 1)
                b = tq.start_next()
                self.assertIsNotNone(b)
                self.assertEqual(b.req_hash, "taskB")
            finally:
                self._restore_tq(od, of)

    def test_running_state_never_orphaned(self):
        """RUNNING gorev exception ile de FAILED bitmeli."""
        with tempfile.TemporaryDirectory() as td:
            tq, od, of = self._make_tq(pathlib.Path(td))
            try:
                # Gecerli target_dir ile olustur
                tq.enqueue(req_hash="orphantest", prompt="test",
                           target_dir=r"C:\proj\orphan", chat_id="1")
                r = tq.start_next()
                self.assertEqual(r.status, "RUNNING")
                tq.finish(r.task_id, "FAILED",
                          error="Exception: test error",
                          outcome="exception")
                self.assertIsNone(tq.get_active())
            finally:
                self._restore_tq(od, of)


if __name__ == "__main__":
    unittest.main(verbosity=2)

