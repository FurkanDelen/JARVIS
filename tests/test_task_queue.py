"""
tests/test_task_queue.py
========================
PersistentTaskQueue icin regresyon testleri.
Gercek Telegram API veya Cline CLI kullanilmaz.
Gecici dizinler kullanilir.
"""
from __future__ import annotations
import pathlib as _pl_home
_JR = _pl_home.Path(__file__).resolve().parents[1].as_posix()   # JARVIS root (posix)
_JRW = str(_pl_home.Path(__file__).resolve().parents[1])        # JARVIS root (windows)
_HOME = _pl_home.Path.home().as_posix()
_HOMEW = str(_pl_home.Path.home())

import json, threading, pytest
from unittest.mock import patch


@pytest.fixture
def tmp_queue(tmp_path):
    queue_dir  = tmp_path / "task_queue"
    queue_file = queue_dir / "queue.json"
    active_f   = tmp_path / "active_task.json"
    with (
        patch("core.task_queue._QUEUE_DIR",  queue_dir),
        patch("core.task_queue._QUEUE_FILE", queue_file),
        patch("core.task_queue._ACTIVE_FILE", active_f),
        patch("core.task_queue._queue_instance", None),
    ):
        from core.task_queue import PersistentTaskQueue
        yield PersistentTaskQueue(), tmp_path


def test_normal_task_completes(tmp_queue):
    q, _ = tmp_queue
    rec = q.enqueue("abc123", "test gorevi", "/tmp/proj", "chat1")
    assert rec is not None and rec.status == "QUEUED"
    run_rec = q.start_next()
    assert run_rec is not None and run_rec.status == "RUNNING"
    ok = q.finish(rec.task_id, "COMPLETED",
                  outcome="completed_tests_passed", passed_n=5,
                  failed_n=0, pytest_rc=0)
    assert ok
    assert q.get_active() is None
    last = q.get_last_completed()
    assert last is not None and last.passed_n == 5


def test_second_task_queued_not_cancelled(tmp_queue):
    q, _ = tmp_queue
    recA = q.enqueue("hash_a", "gorev A", "/tmp/a", "c1")
    q.start_next()
    recB = q.enqueue("hash_b", "gorev B", "/tmp/b", "c1")
    assert recB is not None
    assert q.get_active().task_id == recA.task_id
    assert q.queue_length() == 1


def test_duplicate_update_no_double_execute(tmp_queue):
    q, _ = tmp_queue
    r1 = q.enqueue("samehash", "ayni istek", "/tmp/p", "c1")
    assert r1 is not None
    r2 = q.enqueue("samehash", "ayni istek", "/tmp/p", "c1")
    assert r2 is None
    data = q._load()
    same = [t for t in data["tasks"] if t["req_hash"] == "samehash"]
    assert len(same) == 1


def test_checkpoint_saved(tmp_queue):
    q, _ = tmp_queue
    rec = q.enqueue("cp_h", "checkpoint testi", "/tmp/cp", "c1")
    q.start_next()
    ok = q.save_checkpoint(rec.task_id, {"stage": "analysis", "step": 3})
    assert ok
    data = q._load()
    t = next(t for t in data["tasks"] if t["task_id"] == rec.task_id)
    assert t["checkpoint"]["stage"] == "analysis"


def test_stale_running_becomes_interrupted(tmp_path):
    from core.task_queue import PersistentTaskQueue
    queue_dir  = tmp_path / "task_queue"
    queue_file = queue_dir / "queue.json"
    active_f   = tmp_path / "active_task.json"
    queue_dir.mkdir(parents=True, exist_ok=True)
    data = {"tasks": [{
        "task_id": "stale_001", "req_hash": "stale_r",
        "prompt": "stale", "target_dir": "/tmp", "chat_id": "c1",
        "created_at": "2020-01-01T00:00:00", "status": "RUNNING",
        "started_at": "2020-01-01T00:00:00", "ended_at": "",
        "error": "", "outcome": "", "exit_code": -1, "pytest_rc": -1,
        "passed_n": 0, "failed_n": 0, "duration_s": 0.0,
        "iterations": 0, "cline_session_id": "",
        "say_summary_len": 0, "report_pages": 0, "checkpoint": {},
    }], "history": []}
    queue_file.write_text(json.dumps(data), encoding="utf-8")
    with (
        patch("core.task_queue._QUEUE_DIR",  queue_dir),
        patch("core.task_queue._QUEUE_FILE", queue_file),
        patch("core.task_queue._ACTIVE_FILE", active_f),
        patch("core.task_queue._queue_instance", None),
    ):
        q2 = PersistentTaskQueue()
        hist = q2._load().get("history", [])
        interrupted = [t for t in hist if t["task_id"] == "stale_001"]
        assert len(interrupted) == 1
        assert interrupted[0]["status"] == "INTERRUPTED"


def test_external_abort_reported_as_failed(tmp_queue):
    q, _ = tmp_queue
    rec = q.enqueue("ext_h", "abort testi", "/tmp/e", "c1")
    q.start_next()
    q.finish(rec.task_id, "FAILED", error="external_abort: process killed")
    last_fail = q.get_last_failed()
    assert last_fail is not None
    assert "external_abort" in last_fail.error


def test_timeout_not_false_success(tmp_queue):
    q, _ = tmp_queue
    rec = q.enqueue("to_h", "timeout testi", "/tmp/t", "c1")
    q.start_next()
    q.finish(rec.task_id, "TIMED_OUT", error="1200s timeout")
    assert q.get_last_completed() is None
    assert q.get_last_failed() is not None


def test_no_stale_active_when_empty(tmp_queue):
    q, _ = tmp_queue
    assert q.get_active() is None
    assert q.queue_length() == 0


def test_target_dir_preserved(tmp_queue):
    q, _ = tmp_queue
    target = "C:\\Users\\testuser\\projeler\\jarvis_agent_challenge"
    rec = q.enqueue("td_h", "hedef test", target, "c1")
    run = q.start_next()
    assert run.target_dir == target


def test_two_workers_cannot_own_same_task(tmp_queue):
    q, _ = tmp_queue
    q.enqueue("lock_h", "lock testi", "/tmp/l", "c1")
    results = []
    barrier = threading.Barrier(2)

    def try_start():
        barrier.wait()
        results.append(q.start_next())

    t1 = threading.Thread(target=try_start)
    t2 = threading.Thread(target=try_start)
    t1.start(); t2.start()
    t1.join();  t2.join()
    non_none = [r for r in results if r is not None]
    assert len(non_none) == 1


def test_corrupted_result_not_completed(tmp_queue):
    q, _ = tmp_queue
    rec = q.enqueue("corrupt_h", "bozuk test", "/tmp/c", "c1")
    q.start_next()
    q.finish(rec.task_id, "FAILED", error="unexpected exit code 2")
    assert q.get_last_completed() is None
    assert q.get_last_failed() is not None


def test_history_survives_restart(tmp_path):
    from core.task_queue import PersistentTaskQueue
    queue_dir  = tmp_path / "task_queue"
    queue_file = queue_dir / "queue.json"
    active_f   = tmp_path / "active_task.json"
    with (
        patch("core.task_queue._QUEUE_DIR",  queue_dir),
        patch("core.task_queue._QUEUE_FILE", queue_file),
        patch("core.task_queue._ACTIVE_FILE", active_f),
        patch("core.task_queue._queue_instance", None),
    ):
        q1 = PersistentTaskQueue()
        r = q1.enqueue("hist_h", "gecmis test", "/tmp/h", "c1")
        q1.start_next()
        q1.finish(r.task_id, "COMPLETED", outcome="completed_no_tests")
    with (
        patch("core.task_queue._QUEUE_DIR",  queue_dir),
        patch("core.task_queue._QUEUE_FILE", queue_file),
        patch("core.task_queue._ACTIVE_FILE", active_f),
        patch("core.task_queue._queue_instance", None),
    ):
        q2 = PersistentTaskQueue()
        last = q2.get_last_completed()
        assert last is not None
        assert last.outcome == "completed_no_tests"


def test_completed_task_can_rerun(tmp_queue):
    """Terminal durumdan sonra ayni hash yeniden enqueue edilebilir."""
    q, _ = tmp_queue
    rec = q.enqueue("done_h", "tamamlanan test", "/tmp/d", "c1")
    q.start_next()
    q.finish(rec.task_id, "COMPLETED")
    rec2 = q.enqueue("done_h", "tamamlanan test tekrar", "/tmp/d", "c1")
    assert rec2 is not None
    assert rec2.task_id != rec.task_id


def test_status_reads_from_task_queue(tmp_path):
    from core.task_queue import PersistentTaskQueue
    queue_dir  = tmp_path / "task_queue"
    queue_file = queue_dir / "queue.json"
    active_f   = tmp_path / "active_task.json"
    tr_dir     = tmp_path / "task_results"
    with (
        patch("core.task_queue._QUEUE_DIR",   queue_dir),
        patch("core.task_queue._QUEUE_FILE",  queue_file),
        patch("core.task_queue._ACTIVE_FILE", active_f),
        patch("core.task_queue._queue_instance", None),
        patch("core.jarvis_status._CLI_TASK_RESULTS_DIR", tr_dir),
        patch("core.jarvis_status._ACTIVE_TASK_FILE",     active_f),
    ):
        q = PersistentTaskQueue()
        rec = q.enqueue("st_h", "status test", "/tmp/statusproj", "c1")
        q.start_next()
        from core.jarvis_status import get_current_status
        with patch("core.task_queue.get_task_queue", return_value=q):
            st = get_current_status()
        assert st.get("has_project") is True
        assert st.get("status") == "RUNNING"
        assert st.get("_is_active_running") is True


# ── Yeni testler: duplicate rejection + bos target_dir ───────────────────────

def test_empty_target_dir_raises_value_error(tmp_queue):
    """Bos target_dir enqueue'da ValueError firlatmali."""
    q, _ = tmp_queue
    import pytest
    with pytest.raises(ValueError, match="Hedef dizin"):
        q.enqueue("empty_td", "test", "", "c1")


def test_empty_target_dir_whitespace_raises(tmp_queue):
    """Sadece bosluk iceren target_dir de reddedilmeli."""
    q, _ = tmp_queue
    import pytest
    with pytest.raises(ValueError):
        q.enqueue("ws_td", "test", "   ", "c1")


def test_same_prompt_different_target_dir_not_duplicate(tmp_queue):
    """Ayni prompt + farkli target_dir -> yeni gorev (duplikasyon degil)."""
    q, _ = tmp_queue
    r1 = q.enqueue("same_hash", "hesap makinesi yaz",
                   r"C:\projeler\proj_a", "c1")
    assert r1 is not None
    # Ayni req_hash, farkli target_dir -> kabul edilmeli
    r2 = q.enqueue("same_hash", "hesap makinesi yaz",
                   r"C:\projeler\proj_b", "c1")
    assert r2 is not None
    assert r1.task_id != r2.task_id
    assert q.queue_length() == 2


def test_same_prompt_same_target_dir_is_duplicate(tmp_queue):
    """Ayni prompt + ayni target_dir -> duplikasyon, None donmeli."""
    q, _ = tmp_queue
    r1 = q.enqueue("dup_hash", "hesap makinesi yaz",
                   r"C:\projeler\same_proj", "c1")
    assert r1 is not None
    r2 = q.enqueue("dup_hash", "hesap makinesi yaz",
                   r"C:\projeler\same_proj", "c1")
    assert r2 is None
    assert q.queue_length() == 1


def test_failed_task_allows_reenqueue_same_target(tmp_queue):
    """FAILED gorev sonrasi ayni hash+target_dir yeniden kuyruğa alinabilir."""
    q, _ = tmp_queue
    r1 = q.enqueue("retry_h", "test", r"C:\proj\x", "c1")
    q.start_next()
    q.finish(r1.task_id, "FAILED", error="test error")
    # FAILED terminal -> yeniden kabul edilmeli
    r2 = q.enqueue("retry_h", "test", r"C:\proj\x", "c1")
    assert r2 is not None
    assert r2.task_id != r1.task_id


def test_failed_then_new_with_dir_not_blocked(tmp_queue):
    """FAILED gorev (bos target) sonrasi --dir ile yeni gorev bloklamamali."""
    q, _ = tmp_queue
    # Bos target_dir -> ValueError (kuyruga giremiyor)
    import pytest
    with pytest.raises(ValueError):
        q.enqueue("calc_h", "hesap makinesi yaz", "", "c1")
    # --dir ile gonderilen -> kabul edilmeli
    r = q.enqueue("calc_h", "hesap makinesi yaz",
                  _HOMEW + r"\projeler\jarvis_calc_test", "c1")
    assert r is not None
    assert r.target_dir == _HOMEW + r"\projeler\jarvis_calc_test"


def test_duplicate_rejection_message_on_same_dir(tmp_queue):
    """Ayni istek iki kez: ikincisi None donmeli (cift mesaj engeli)."""
    q, _ = tmp_queue
    target = _HOMEW + r"\projeler\jarvis_calc_test"
    r1 = q.enqueue("msg_h", "hesap makinesi yaz", target, "c1")
    assert r1 is not None
    r2 = q.enqueue("msg_h", "hesap makinesi yaz", target, "c1")
    assert r2 is None  # Duplicate rejection
    assert q.queue_length() == 1


def test_no_empty_target_dir_in_queue_after_fix(tmp_queue):
    """Kuyrukta hicbir gorev bos target_dir ile olamaz."""
    q, _ = tmp_queue
    import pytest
    with pytest.raises(ValueError):
        q.enqueue("h1", "gorev 1", "", "c1")
    with pytest.raises(ValueError):
        q.enqueue("h2", "gorev 2", "  ", "c1")
    # Gecerli gorev girebilmeli
    r = q.enqueue("h3", "gorev 3", r"C:\proj\valid", "c1")
    assert r is not None
    # Kuyrukta hicbir gorev bos target_dir'e sahip olmasin
    data = q._load()
    for t in data["tasks"]:
        assert t.get("target_dir", "").strip() != ""

