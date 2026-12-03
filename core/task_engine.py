"""
JARVIS CORE v2.3 - TaskEngine
Kullanici istegini adımlara böler, sırayla çalıştırır.
Her adım policy'den geçer. LOCAL/RULE-BASED.
"""

import time
import uuid
from core.logger import log, log_blocked
from core.jarvis_paths import JARVIS_ROOT
from core.policy import check, PolicyResult
from core.task_result import StepResult, TaskResult
from core.natural_router import analyze, execute_natural, Intent, NaturalResult
from core.security_patterns import check_chain_block, check_input_length

MAX_STEPS = 10

MULTI_STEP_PATTERNS = [
    {
        "triggers": ["bul ve listele", "ara ve listele", "bul ve göster",
                     "bul ve goster"],
        "steps": [
            {"intent": Intent.PROJECT_INFO, "action": "info",
             "agent": "ProjectManager", "param": "project_from_input"},
            {"intent": Intent.FILE_SEARCH, "action": "search",
             "agent": "FileAgent", "param": "pattern_from_input"},
        ]
    },
    {
        "triggers": ["projesini kontrol et", "projesini incele",
                     "projeyi kontrol et", "projeyi incele",
                     "projesini analiz et"],
        "steps": [
            {"intent": Intent.PROJECT_INFO, "action": "info",
             "agent": "ProjectManager", "param": "project_from_input"},
            {"intent": Intent.FILE_LIST, "action": "list",
             "agent": "FileAgent", "param": "path_from_project"},
        ]
    },
    {
        "triggers": ["projelerimi listele", "tüm projeleri listele",
                     "tum projeleri listele", "projeleri listele",
                     "projelerimi göster", "projelerimi goster"],
        "steps": [
            {"intent": Intent.PROJECT_INFO, "action": "list_all",
             "agent": "ProjectManager", "param": None},
        ]
    },
    {
        "triggers": ["kaç python", "kac python", "kaç .py", "kac .py",
                     "kaç dosya var", "kac dosya var", "kaç adet", "kac adet"],
        "steps": [
            {"intent": Intent.FILE_SEARCH, "action": "search",
             "agent": "FileAgent", "param": "pattern_from_input"},
            {"intent": "COUNT", "action": "count",
             "agent": "Internal", "param": "count_from_prev"},
        ]
    },
    {
        "triggers": ["sürümünü kontrol et ve git", "python ve git durumu",
                     "sistem bilgisi ve git"],
        "steps": [
            {"intent": Intent.SYSTEM_INFO, "action": "python",
             "agent": "SystemAgent", "param": None},
            {"intent": Intent.EXECUTE_ALLOWED, "action": "git status",
             "agent": "Executor", "param": None},
        ]
    },
]

# CHAIN_BLOCK_KEYWORDS artik security_patterns.py'de tanimli — oradan import ediliyor.
# Geriye donuk uyumluluk icin alias:
from core.security_patterns import CHAIN_BLOCK_KEYWORDS


def _detect_chain_block(user_input: str) -> tuple[bool, str]:
    """Merkezi security_patterns.check_chain_block kullaniyor."""
    return check_chain_block(user_input)


def _match_multi_step(user_input: str) -> list | None:
    lower = user_input.lower()
    for pattern in MULTI_STEP_PATTERNS:
        for trigger in pattern["triggers"]:
            if trigger in lower:
                return pattern["steps"]
    return None


def _extract_project_name(user_input: str) -> str:
    lower = user_input.lower()
    for name in ["goldbot", "linguaforge", "hafiza_sarayi", "english-game",
                 "local-ai", "xauusd", "dilermetmir", "magazine"]:
        if name in lower:
            return name
    return ""


def _execute_step(step_def: dict, user_input: str,
                  prev_output: dict, step_idx: int) -> StepResult:
    """Tek bir adımı çalıştır, policy kontrolü yap."""
    t_start = time.time()
    action = step_def["action"]
    agent  = step_def["agent"]
    intent = step_def["intent"]

    policy_map = {
        Intent.FILE_LIST: "file_read", Intent.FILE_READ: "file_read",
        Intent.FILE_SEARCH: "file_read", Intent.FILE_INFO: "file_read",
        Intent.SYSTEM_INFO: "read_only", Intent.EXECUTE_ALLOWED: "git_status",
        Intent.PROJECT_INFO: "file_read", Intent.MEMORY: "file_read",
        "COUNT": "read_only",
    }
    decision = check(policy_map.get(intent, "read_only"))
    if decision.result == PolicyResult.BLOCKED:
        dur = (time.time() - t_start) * 1000
        return StepResult(step_index=step_idx, action=action, agent=agent,
                          success=False, blocked=True,
                          block_reason=decision.reason, duration_ms=dur)

    output = {}; error = ""; success = True
    try:
        if intent == Intent.PROJECT_INFO and action == "info":
            from core.project_manager import get_project
            pname = _extract_project_name(user_input)
            p = get_project(pname) if pname else None
            if p:
                output = {"project": p, "path": p.get("path", "")}
            else:
                success = False; error = f"Proje bulunamadi: '{pname}'"

        elif intent == Intent.PROJECT_INFO and action == "list_all":
            from core.project_manager import list_projects
            projects = list_projects()
            output = {"projects": projects, "count": len(projects)}

        elif intent == Intent.FILE_LIST:
            from core.agents import dispatch_file
            path = (prev_output.get("path") or
                    prev_output.get("project", {}).get("path") or
                    JARVIS_ROOT.as_posix())
            result = dispatch_file("list", path=path)
            output = result; success = result.get("success", False)
            error = result.get("error", "")

        elif intent == Intent.FILE_SEARCH:
            from core.agents import dispatch_file
            from core.natural_router import _extract_path, _extract_pattern
            root = (prev_output.get("path") or
                    prev_output.get("project", {}).get("path") or
                    _extract_path(user_input) or JARVIS_ROOT.as_posix())
            pattern = _extract_pattern(user_input) or ".py"
            result = dispatch_file("search", root=root, pattern=pattern)
            output = result; success = result.get("success", False)
            error = result.get("error", "")

        elif intent == "COUNT":
            matches = prev_output.get("matches", [])
            count = prev_output.get("count", len(matches))
            output = {"count": count, "items": matches}

        elif intent == Intent.SYSTEM_INFO:
            from core.agents import dispatch_system
            output = dispatch_system(action); success = True

        elif intent == Intent.EXECUTE_ALLOWED:
            from core.executor import run_allowed
            result = run_allowed(action)
            output = result; success = result.get("success", False)
            error = result.get("stderr", "")

    except Exception as e:
        success = False; error = str(e)

    dur = (time.time() - t_start) * 1000
    return StepResult(step_index=step_idx, action=action, agent=agent,
                      success=success, output=output, error=error, duration_ms=dur)


def run_task(user_input: str) -> TaskResult:
    """Kullanici istegini task olarak calistir."""
    task_id = str(uuid.uuid4())[:8]
    task = TaskResult(task_id=task_id, original_request=user_input, success=False)

    log(action=f"task_engine.start: {user_input[:50]}",
        category="GENERAL", risk="LOW", result="RUNNING", detail=f"id={task_id}")

    # 0. Input uzunluk kontrolu
    too_long, len_reason = check_input_length(user_input)
    if too_long:
        log_blocked(f"task_engine.input_too_long", len_reason)
        task.finish(success=False, blocked=True, block_reason=len_reason)
        return task

    # 1. Zincir güvenlik bloğu
    blocked, reason = _detect_chain_block(user_input)
    if blocked:
        log_blocked(f"task_engine.chain_block: {user_input[:50]}", reason)
        task.finish(success=False, blocked=True, block_reason=reason)
        return task

    # 2. Çok adımlı pattern?
    steps_def = _match_multi_step(user_input)

    if steps_def:
        if len(steps_def) > MAX_STEPS:
            task.finish(success=False, error=f"Max adim siniri: {len(steps_def)}")
            return task
        prev_output = {}
        for i, step_def in enumerate(steps_def):
            step_result = _execute_step(step_def, user_input, prev_output, i + 1)
            task.add_step(step_result)
            if step_result.blocked:
                log_blocked(f"task_engine.step{i+1}.blocked",
                            step_result.block_reason)
                task.finish(success=False, blocked=True,
                            block_reason=step_result.block_reason)
                return task
            if not step_result.success:
                task.finish(success=False,
                            error=f"Adim {i+1}: {step_result.error}")
                return task
            prev_output = step_result.output
        task.finish(success=True, final_output=prev_output)

    else:
        # Tek adımlı — NaturalRouter'a devret
        nr = analyze(user_input)
        if nr.blocked:
            task.finish(success=False, blocked=True,
                        block_reason=nr.block_reason)
            return task
        if nr.intent == Intent.UNKNOWN:
            task.finish(success=False,
                        error="Komut anlasilamadi. /help yazin.")
            return task
        t_start = time.time()
        result = execute_natural(nr)
        dur = (time.time() - t_start) * 1000
        # success key yoksa ama sonuç dolu ve hata yok ise başarılı say
        is_success = result.get("success", None)
        if is_success is None:
            # SYSTEM_INFO gibi agentlar success key dönmeyebilir
            is_success = bool(result) and not result.get("error") and not result.get("blocked")
        step = StepResult(
            step_index=1, action=nr.action, agent=nr.agent,
            success=is_success,
            output=result, error=result.get("error", ""),
            blocked=result.get("blocked", False),
            block_reason=result.get("reason", ""),
            duration_ms=dur)
        task.add_step(step)
        if step.blocked:
            task.finish(success=False, blocked=True,
                        block_reason=step.block_reason)
        elif step.success:
            task.finish(success=True, final_output=result)
        else:
            task.finish(success=False, error=step.error)

    log(action=f"task_engine.done: {task.summary()}",
        category="GENERAL", risk="LOW",
        result="OK" if task.success else "FAIL")
    return task