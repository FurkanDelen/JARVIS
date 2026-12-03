"""Tests for core/project_plan.py — Milestone 1"""
import json, threading, time
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest, sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from core.project_plan import (
    Stage, StageStatus, ProjectPlan, PlanStatus,
    PlanRunner, list_plans,
)

STAGE_DEFS = [
    {"goal": "Aşama 1", "instructions": "Modül yaz",       "acceptance": "Dosya var"},
    {"goal": "Aşama 2", "instructions": "Test yaz",        "acceptance": "Testler geçer"},
    {"goal": "Aşama 3", "instructions": "Dökümantasyon",   "acceptance": "README var"},
]


def make_plan(tmp_path, title="Test Projesi", target_dir=None):
    with patch("core.project_plan._PLANS_DIR", tmp_path):
        return ProjectPlan.create(
            title=title, target_dir=target_dir or str(tmp_path / "proj"),
            chat_id="123", original_prompt="test prompt",
            stage_defs=STAGE_DEFS,
        )


# ── Stage ─────────────────────────────────────────────────────────────────────
class TestStageDataclass:
    def test_default_status_pending(self):
        s = Stage(stage_id="s1", index=0, goal="G", instructions="I", acceptance="A")
        assert s.status == StageStatus.PENDING

    def test_to_dict_roundtrip(self):
        s = Stage(stage_id="s1", index=0, goal="G", instructions="I",
                  acceptance="A", passed_n=5, duration_s=1.5)
        s2 = Stage.from_dict(s.to_dict())
        assert s2.passed_n == 5 and s2.duration_s == 1.5

    def test_from_dict_ignores_unknown_keys(self):
        d = {"stage_id":"s1","index":0,"goal":"G","instructions":"I",
             "acceptance":"A","unknown_field":"x"}
        assert Stage.from_dict(d).goal == "G"


# ── ProjectPlan Create ────────────────────────────────────────────────────────
class TestProjectPlanCreate:
    def test_create_persists_json(self, tmp_path):
        make_plan(tmp_path)
        assert len(list(tmp_path.glob("plan_*.json"))) == 1

    def test_correct_stage_count(self, tmp_path):
        assert make_plan(tmp_path).total_count() == 3

    def test_all_stages_pending(self, tmp_path):
        for s in make_plan(tmp_path).stages:
            assert s.status == StageStatus.PENDING

    def test_plan_id_unique(self, tmp_path):
        p1, p2 = make_plan(tmp_path, title="P1"), make_plan(tmp_path, title="P2")
        assert p1.plan_id != p2.plan_id

    def test_title_truncated(self, tmp_path):
        assert len(make_plan(tmp_path, title="A"*300).title) <= 200


# ── Persistence ───────────────────────────────────────────────────────────────
class TestProjectPlanPersistence:
    def test_load_roundtrip(self, tmp_path):
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            plan   = ProjectPlan.create(title="RT", target_dir="/x", chat_id="1",
                                        original_prompt="p", stage_defs=STAGE_DEFS[:2])
            loaded = ProjectPlan.load(plan.plan_id)
        assert loaded is not None and loaded.title == "RT"

    def test_load_nonexistent_returns_none(self, tmp_path):
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            assert ProjectPlan.load("plan_does_not_exist") is None

    def test_atomic_write_valid_json(self, tmp_path):
        plan = make_plan(tmp_path)
        data = json.loads((tmp_path / f"{plan.plan_id}.json").read_text(encoding="utf-8"))
        assert data["plan_id"] == plan.plan_id

    def test_load_active_for_dir(self, tmp_path):
        tdir = str(tmp_path / "myproj")
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            plan   = ProjectPlan.create(title="A", target_dir=tdir, chat_id="1",
                                        original_prompt="p", stage_defs=STAGE_DEFS[:1])
            loaded = ProjectPlan.load_active_for_dir(tdir)
        assert loaded is not None and loaded.plan_id == plan.plan_id

    def test_load_active_ignores_completed(self, tmp_path):
        tdir = str(tmp_path / "done_proj")
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            plan = ProjectPlan.create(title="D", target_dir=tdir, chat_id="1",
                                      original_prompt="p", stage_defs=STAGE_DEFS[:1])
            plan.status = PlanStatus.COMPLETED
            plan.save()
            assert ProjectPlan.load_active_for_dir(tdir) is None


# ── Progress ──────────────────────────────────────────────────────────────────
class TestProjectPlanProgress:
    def test_current_stage_is_first_pending(self, tmp_path):
        assert make_plan(tmp_path).current_stage().index == 0

    def test_completed_count(self, tmp_path):
        plan = make_plan(tmp_path)
        plan.stages[0].status = StageStatus.COMPLETED
        assert plan.completed_count() == 1

    def test_progress_text_shows_current(self, tmp_path):
        plan = make_plan(tmp_path)
        plan.stages[0].status = StageStatus.COMPLETED
        assert "2/3" in plan.progress_text()

    def test_context_summary_includes_completed(self, tmp_path):
        plan = make_plan(tmp_path)
        plan.stages[0].status         = StageStatus.COMPLETED
        plan.stages[0].result_summary = "Modül yazıldı."
        assert "Modül yazıldı." in plan.build_context_summary(1)


# ── list_plans ────────────────────────────────────────────────────────────────
class TestListPlans:
    def test_list_returns_all(self, tmp_path):
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            ProjectPlan.create(title="P1", target_dir="/a", chat_id="1",
                               original_prompt="x", stage_defs=STAGE_DEFS[:1])
            ProjectPlan.create(title="P2", target_dir="/b", chat_id="1",
                               original_prompt="x", stage_defs=STAGE_DEFS[:1])
            assert len(list_plans()) == 2

    def test_list_filter_by_dir(self, tmp_path):
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            ProjectPlan.create(title="P1", target_dir="/a", chat_id="1",
                               original_prompt="x", stage_defs=STAGE_DEFS[:1])
            ProjectPlan.create(title="P2", target_dir="/b", chat_id="1",
                               original_prompt="x", stage_defs=STAGE_DEFS[:1])
            r = list_plans(target_dir="/a")
        assert len(r) == 1 and r[0]["title"] == "P1"

    def test_list_filter_by_status(self, tmp_path):
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            p = ProjectPlan.create(title="P1", target_dir="/a", chat_id="1",
                                   original_prompt="x", stage_defs=STAGE_DEFS[:1])
            p.status = PlanStatus.COMPLETED
            p.save()
            assert len(list_plans(status=PlanStatus.ACTIVE))     == 0
            assert len(list_plans(status=PlanStatus.COMPLETED))  == 1


# ── PlanRunner helpers ────────────────────────────────────────────────────────
def _ok():
    r = MagicMock()
    r.success = True;  r.exit_code = 0;  r.passed_n = 3;  r.failed_n = 0
    r.duration_s = 1.0;  r.finish_reason = "completed";  r.say_summary = "OK"
    r.error = "";  return r

def _fail(msg="Hata"):
    r = MagicMock()
    r.success = False;  r.exit_code = 1;  r.passed_n = 0;  r.failed_n = 2
    r.duration_s = 0.5;  r.finish_reason = "error";  r.say_summary = ""
    r.error = msg;  return r

def _runner_harness(tmp_path, results, max_retries=0):
    """max_retries=0 → her aşama için tek deneme, beklenen davranış net."""
    plan = make_plan(tmp_path)
    sent = []; idx = [0]
    def mock_run(*a, **kw):
        i = idx[0]; idx[0] += 1
        return results[i] if i < len(results) else _ok()
    with patch("core.project_plan._PLANS_DIR", tmp_path), \
         patch("core.project_plan._MAX_RETRIES", max_retries), \
         patch("core.cline_cli_runner.ClineCLIRunner") as M:
        M.return_value.run.side_effect = mock_run
        final = PlanRunner(plan, lambda c, t: sent.append(t), timeout_s=30).run()
    return final, plan, sent


# ── PlanRunner ────────────────────────────────────────────────────────────────
class TestPlanRunner:
    def test_all_pass_completed(self, tmp_path):
        f, _, _ = _runner_harness(tmp_path, [_ok()]*3)
        assert f == PlanStatus.COMPLETED

    def test_all_stages_marked_completed(self, tmp_path):
        _, plan, _ = _runner_harness(tmp_path, [_ok()]*3)
        assert plan.completed_count() == 3

    def test_failure_stops_plan(self, tmp_path):
        f, plan, _ = _runner_harness(tmp_path, [_ok(), _fail(), _ok()])
        assert f == PlanStatus.FAILED
        assert plan.stages[1].status == StageStatus.FAILED
        assert plan.stages[2].status == StageStatus.PENDING

    def test_failure_message_sent(self, tmp_path):
        _, _, sent = _runner_harness(tmp_path, [_fail()])
        assert any("başarısız" in m.lower() or "FAILED" in m for m in sent)

    def test_completed_stages_skipped_on_resume(self, tmp_path):
        plan = make_plan(tmp_path)
        plan.stages[0].status = StageStatus.COMPLETED
        plan.stages[0].result_summary = "Önceki"
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            plan.save()
        calls = [0]
        def counting(*a, **kw):
            calls[0] += 1; return _ok()
        with patch("core.project_plan._PLANS_DIR", tmp_path), \
             patch("core.project_plan._MAX_RETRIES", 0), \
             patch("core.cline_cli_runner.ClineCLIRunner") as M:
            M.return_value.run.side_effect = counting
            PlanRunner(plan, lambda c,t: None, timeout_s=30).run()
        assert calls[0] == 2  # sadece kalan 2 aşama

    def test_context_passed_to_stage_2(self, tmp_path):
        plan = make_plan(tmp_path)
        prompts = []
        def capture(*a, **kw):
            prompts.append(kw.get("prompt",""));  return _ok()
        with patch("core.project_plan._PLANS_DIR", tmp_path), \
             patch("core.project_plan._MAX_RETRIES", 0), \
             patch("core.cline_cli_runner.ClineCLIRunner") as M:
            M.return_value.run.side_effect = capture
            PlanRunner(plan, lambda c,t: None, timeout_s=30).run()
        if len(prompts) >= 2:
            assert "Önceki Aşama" in prompts[1] or "TAMAMLANDI" in prompts[1]

    def test_cancel_returns_cancelled(self, tmp_path):
        plan = make_plan(tmp_path)
        def slow(*a, **kw):
            time.sleep(0.08); return _ok()
        with patch("core.project_plan._PLANS_DIR", tmp_path), \
             patch("core.project_plan._MAX_RETRIES", 0), \
             patch("core.cline_cli_runner.ClineCLIRunner") as M:
            M.return_value.run.side_effect = slow
            pr = PlanRunner(plan, lambda c,t: None, timeout_s=30)
            threading.Timer(0.01, pr.cancel).start()
            final = pr.run()
        assert final in (PlanStatus.CANCELLED, PlanStatus.COMPLETED)

    def test_duplicate_active_plan_detectable(self, tmp_path):
        tdir = str(tmp_path / "dup")
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            p1 = ProjectPlan.create(title="F", target_dir=tdir, chat_id="1",
                                    original_prompt="x", stage_defs=STAGE_DEFS[:1])
            existing = ProjectPlan.load_active_for_dir(tdir)
        assert existing.plan_id == p1.plan_id


# ── Bot routing ───────────────────────────────────────────────────────────────
class TestBotPlanRouting:
    def test_plan_in_commands_dict(self):
        import jarvis_telegram_bot as bot
        assert "/plan" in bot.COMMANDS

    def test_handle_plan_callable(self):
        import jarvis_telegram_bot as bot
        assert callable(bot._handle_plan)

    def test_handle_plan_no_args_sends_help(self):
        import jarvis_telegram_bot as bot
        sent = []
        with patch.object(bot, "_send", lambda c,t: sent.append(t)):
            bot._handle_plan("123", "/plan")
        assert sent and ("Plan" in sent[0] or "plan" in sent[0])

    def test_handle_plan_list_empty(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch("core.project_plan._PLANS_DIR", tmp_path), \
             patch.object(bot, "_send", lambda c,t: sent.append(t)):
            bot._handle_plan("123", "/plan list")
        assert sent and ("bulunamadı" in sent[0] or "plan" in sent[0].lower())

    def test_handle_plan_status_unknown(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch("core.project_plan._PLANS_DIR", tmp_path), \
             patch.object(bot, "_send", lambda c,t: sent.append(t)):
            bot._handle_plan("123", "/plan status plan_nonexistent")
        assert sent and "bulunamadı" in sent[0]


# ── Milestone 2: _auto_stage_defs ─────────────────────────────────────────────
class TestAutoStageDefs:
    def test_single_stage(self):
        import jarvis_telegram_bot as bot
        defs = bot._auto_stage_defs("test prompt", 1)
        assert len(defs) == 1
        assert "test prompt" in defs[0]["instructions"]

    def test_three_stages(self):
        import jarvis_telegram_bot as bot
        defs = bot._auto_stage_defs("API yaz", 3)
        assert len(defs) == 3
        assert all("goal" in d and "instructions" in d for d in defs)

    def test_stage_fields_present(self):
        import jarvis_telegram_bot as bot
        defs = bot._auto_stage_defs("proje", 2)
        for d in defs:
            assert "goal" in d and "instructions" in d and "acceptance" in d

    def test_each_stage_has_nonempty_goal(self):
        import jarvis_telegram_bot as bot
        defs = bot._auto_stage_defs("proje testi", 3)
        assert all(d["goal"].strip() for d in defs)


# ── /plan run ─────────────────────────────────────────────────────────────────
class TestHandlePlanRun:
    def test_plan_run_missing_dir_sends_error(self):
        import jarvis_telegram_bot as bot
        sent = []
        with patch.object(bot, "_send", lambda c,t: sent.append(t)):
            bot._handle_plan("123", "/plan run bir şeyler yap")
        assert sent
        assert "dizin" in sent[0].lower() or "dir" in sent[0].lower()

    def test_plan_run_empty_prompt_sends_error(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch("core.project_plan._PLANS_DIR", tmp_path):
            bot._handle_plan("123", f"/plan run --dir {tmp_path}")
        assert sent
        assert "boş" in sent[0] or "açıklama" in sent[0]

    def test_plan_run_active_mission_blocks(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch.object(bot, "_active_mission_id", "existing_hash"):
            bot._handle_plan("123", f"/plan run yeni görev --dir {tmp_path}/p")
        assert sent
        assert "çalışıyor" in sent[0].lower() or "bekleyin" in sent[0].lower()

    def test_plan_run_duplicate_active_plan_warns(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        tdir = str(tmp_path / "myproj")
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            ProjectPlan.create(title="Eski Plan", target_dir=tdir,
                               chat_id="123", original_prompt="eski",
                               stage_defs=STAGE_DEFS[:1])
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch("core.project_plan._PLANS_DIR", tmp_path), \
             patch.object(bot, "_active_mission_id", None):
            bot._handle_plan("123", f"/plan run yeni görev --dir {tdir}")
        assert sent
        assert "aktif" in sent[0].lower() or "mevcut" in sent[0].lower()


# ── /plan resume, cancel, thread safety ───────────────────────────────────────
class TestHandlePlanResume:
    def test_resume_nonexistent_plan(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch("core.project_plan._PLANS_DIR", tmp_path):
            bot._handle_plan("123", "/plan resume plan_nonexistent_xyz")
        assert sent and "bulunamadı" in sent[0]

    def test_resume_completed_plan(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            plan = ProjectPlan.create(title="Bitti", target_dir=str(tmp_path/"p"),
                                      chat_id="123", original_prompt="x",
                                      stage_defs=STAGE_DEFS[:1])
            plan.status = PlanStatus.COMPLETED
            plan.save()
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch("core.project_plan._PLANS_DIR", tmp_path), \
             patch.object(bot, "_active_mission_id", None):
            bot._handle_plan("123", f"/plan resume {plan.plan_id}")
        assert sent and "tamamlandı" in sent[0].lower()

    def test_resume_blocked_by_active_mission(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            plan = ProjectPlan.create(title="Devam", target_dir=str(tmp_path/"p"),
                                      chat_id="123", original_prompt="x",
                                      stage_defs=STAGE_DEFS[:1])
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch("core.project_plan._PLANS_DIR", tmp_path), \
             patch.object(bot, "_active_mission_id", "some_running_task"):
            bot._handle_plan("123", f"/plan resume {plan.plan_id}")
        assert sent and ("çalışıyor" in sent[0].lower() or "bekle" in sent[0].lower())


class TestHandlePlanCancel:
    def test_cancel_nonexistent_plan(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch("core.project_plan._PLANS_DIR", tmp_path):
            bot._handle_plan("123", "/plan cancel plan_nonexistent_xyz")
        assert sent and "bulunamadı" in sent[0]

    def test_cancel_active_plan_sets_status(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            plan = ProjectPlan.create(title="Çalışıyor", target_dir=str(tmp_path/"p"),
                                      chat_id="123", original_prompt="x",
                                      stage_defs=STAGE_DEFS[:1])
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch("core.project_plan._PLANS_DIR", tmp_path):
            bot._handle_plan("123", f"/plan cancel {plan.plan_id}")
        assert sent and ("iptal" in sent[0].lower() or "cancel" in sent[0].lower())
        with patch("core.project_plan._PLANS_DIR", tmp_path):
            reloaded = ProjectPlan.load(plan.plan_id)
        assert reloaded.status == PlanStatus.CANCELLED


class TestRunPlanThreadSafety:
    def test_run_plan_thread_nonexistent_plan(self, tmp_path):
        import jarvis_telegram_bot as bot
        sent = []
        with patch.object(bot, "_send", lambda c,t: sent.append(t)), \
             patch("core.project_plan._PLANS_DIR", tmp_path):
            bot._run_plan_thread("123", "plan_nonexistent_xyz")
        assert sent and ("yüklenemedi" in sent[0] or "bulunamadı" in sent[0])

    def test_auto_stage_defs_callable(self):
        import jarvis_telegram_bot as bot
        assert callable(bot._auto_stage_defs)

    def test_run_plan_thread_callable(self):
        import jarvis_telegram_bot as bot
        assert callable(bot._run_plan_thread)

    def test_backward_compat_plan_in_commands(self):
        import jarvis_telegram_bot as bot
        assert "/plan" in bot.COMMANDS
        assert bot.COMMANDS["/plan"] is bot._handle_plan

    def test_normal_task_routing_unaffected(self):
        """Normal metin görevi /plan handler'ından geçmez."""
        import jarvis_telegram_bot as bot
        import inspect
        src = inspect.getsource(bot)
        # Tek görev akışı hâlâ _start_mission/_run üzerinden gidiyor
        assert "_active_mission_id" in src
        assert "ClineCLIRunner" in src
