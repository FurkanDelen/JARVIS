"""
JARVIS — ProjectPlan  (Milestone 1)
=====================================
Büyük projeleri bağımsız, sıralı aşamalara böler.
Her aşama mevcut ClineCLIRunner üzerinden çalıştırılır.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from core.jarvis_paths import JARVIS_ROOT
from core.logger import log

_PLANS_DIR   = JARVIS_ROOT / "workspace" / "project_plans"
_MAX_SUMMARY = 800
_MAX_RETRIES = 2


class StageStatus:
    PENDING   = "PENDING"
    RUNNING   = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED    = "FAILED"
    SKIPPED   = "SKIPPED"


class PlanStatus:
    ACTIVE    = "ACTIVE"
    COMPLETED = "COMPLETED"
    FAILED    = "FAILED"
    CANCELLED = "CANCELLED"


def _now_iso() -> str:
    return datetime.now().isoformat()


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


@dataclass
class Stage:
    stage_id:       str
    index:          int
    goal:           str
    instructions:   str
    acceptance:     str
    status:         str   = StageStatus.PENDING
    started_at:     str   = ""
    ended_at:       str   = ""
    error:          str   = ""
    retry_count:    int   = 0
    result_summary: str   = ""
    exit_code:      int   = -1
    passed_n:       int   = 0
    failed_n:       int   = 0
    duration_s:     float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Stage":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: d[k] for k in d if k in known})


@dataclass
class ProjectPlan:
    plan_id:         str
    title:           str
    target_dir:      str
    chat_id:         str
    original_prompt: str
    stages:          List[Stage] = field(default_factory=list)
    status:          str         = PlanStatus.ACTIVE
    created_at:      str         = ""
    updated_at:      str         = ""
    error:           str         = ""

    @classmethod
    def create(cls, title: str, target_dir: str, chat_id: str,
               original_prompt: str, stage_defs: list) -> "ProjectPlan":
        plan_id = "plan_" + uuid.uuid4().hex[:10]
        stages  = [
            Stage(
                stage_id     = f"{plan_id}_s{i}",
                index        = i,
                goal         = sd.get("goal", f"Aşama {i+1}"),
                instructions = sd.get("instructions", ""),
                acceptance   = sd.get("acceptance", ""),
            )
            for i, sd in enumerate(stage_defs)
        ]
        now  = _now_iso()
        plan = cls(plan_id=plan_id, title=title[:200], target_dir=target_dir,
                   chat_id=chat_id, original_prompt=original_prompt[:500],
                   stages=stages, created_at=now, updated_at=now)
        plan.save()
        log(action=f"project_plan.create:{plan_id}:stages={len(stages)}",
            category="CODE", risk="LOW", result="OK")
        return plan

    def _path(self) -> Path:
        return _PLANS_DIR / f"{self.plan_id}.json"

    def save(self) -> None:
        self.updated_at = _now_iso()
        _atomic_write(self._path(), {
            "plan_id": self.plan_id, "title": self.title,
            "target_dir": self.target_dir, "chat_id": self.chat_id,
            "original_prompt": self.original_prompt,
            "stages": [s.to_dict() for s in self.stages],
            "status": self.status, "created_at": self.created_at,
            "updated_at": self.updated_at, "error": self.error,
        })

    @classmethod
    def load(cls, plan_id: str) -> Optional["ProjectPlan"]:
        path = _PLANS_DIR / f"{plan_id}.json"
        if not path.exists():
            return None
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            stages = [Stage.from_dict(sd) for sd in d.get("stages", [])]
            return cls(
                plan_id=d["plan_id"], title=d.get("title", ""),
                target_dir=d.get("target_dir", ""), chat_id=d.get("chat_id", ""),
                original_prompt=d.get("original_prompt", ""), stages=stages,
                status=d.get("status", PlanStatus.ACTIVE),
                created_at=d.get("created_at", ""), updated_at=d.get("updated_at", ""),
                error=d.get("error", ""),
            )
        except Exception as exc:
            log(action=f"project_plan.load_error:{plan_id}",
                category="CODE", risk="MEDIUM", result=f"ERR:{exc}")
            return None

    @classmethod
    def load_active_for_dir(cls, target_dir: str) -> Optional["ProjectPlan"]:
        _PLANS_DIR.mkdir(parents=True, exist_ok=True)
        for p in sorted(_PLANS_DIR.glob("plan_*.json"),
                        key=lambda f: f.stat().st_mtime, reverse=True):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                if d.get("target_dir") == target_dir and d.get("status") == PlanStatus.ACTIVE:
                    return cls.load(d["plan_id"])
            except Exception:
                continue
        return None

    def current_stage(self) -> Optional[Stage]:
        for s in self.stages:
            if s.status in (StageStatus.PENDING, StageStatus.RUNNING):
                return s
        return None

    def completed_count(self) -> int:
        return sum(1 for s in self.stages if s.status == StageStatus.COMPLETED)

    def total_count(self) -> int:
        return len(self.stages)

    def progress_text(self) -> str:
        done  = self.completed_count()
        total = self.total_count()
        cur   = self.current_stage()
        if cur:
            return f"Aşama {cur.index + 1}/{total}: {cur.goal[:80]}"
        return f"Tamamlandı {done}/{total}"

    def build_context_summary(self, up_to_index: int) -> str:
        lines = [f"Proje: {self.title}", f"Hedef dizin: {self.target_dir}", ""]
        for s in self.stages[:up_to_index]:
            if s.status == StageStatus.COMPLETED and s.result_summary:
                lines.append(f"Aşama {s.index+1} ({s.goal}) — TAMAMLANDI:")
                lines.append(s.result_summary[:_MAX_SUMMARY])
                lines.append("")
        summary = "\n".join(lines)
        if len(summary) > 3000:
            summary = summary[:2960] + "\n...[önceki bağlam kısaltıldı]"
        return summary


class PlanRunner:
    """Bir ProjectPlan'ı aşama aşama çalıştırır."""

    def __init__(self, plan: ProjectPlan, send_fn, timeout_s: int = 1200):
        self.plan     = plan
        self._send    = send_fn
        self._timeout = timeout_s
        self._cancel  = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> str:
        from core.cline_cli_runner import ClineCLIRunner
        plan  = self.plan
        total = plan.total_count()

        for stage in plan.stages:
            if stage.status == StageStatus.COMPLETED:
                continue
            if stage.status == StageStatus.SKIPPED:
                continue
            if self._cancel.is_set():
                plan.status = PlanStatus.CANCELLED
                plan.save()
                self._send(plan.chat_id,
                           f"🛑 <b>Plan iptal edildi</b>\n"
                           f"Tamamlanan: {plan.completed_count()}/{total}")
                return PlanStatus.CANCELLED

            self._send(plan.chat_id,
                       f"⚙️ <b>Aşama {stage.index+1}/{total}</b>\n"
                       f"📌 <i>{stage.goal[:120]}</i>\n"
                       f"Plan: <code>{plan.plan_id}</code>")

            ctx    = plan.build_context_summary(stage.index)
            prompt = self._build_prompt(stage, ctx)
            result = None
            attempt = 0

            while attempt <= _MAX_RETRIES:
                if self._cancel.is_set():
                    break
                stage.status      = StageStatus.RUNNING
                stage.started_at  = _now_iso()
                stage.retry_count = attempt
                plan.save()
                try:
                    runner = ClineCLIRunner(timeout_s=self._timeout)
                    result = runner.run(
                        task_id    = stage.stage_id,
                        target_dir = plan.target_dir,
                        prompt     = prompt,
                    )
                except Exception as exc:
                    stage.error = f"{type(exc).__name__}: {str(exc)[:200]}"
                    result = None
                if result and result.success:
                    break
                if result and not result.success:
                    stage.error = (result.error[:300] if result.error
                                   else "Bilinmeyen hata")
                    log(action=f"plan_runner.stage_fail:{stage.stage_id}",
                        category="CODE", risk="MEDIUM", result="FAIL")
                    if attempt >= _MAX_RETRIES:
                        break
                    attempt += 1
                    time.sleep(3)
                else:
                    break

            stage.ended_at = _now_iso()
            if result and result.success:
                stage.status         = StageStatus.COMPLETED
                stage.exit_code      = result.exit_code
                stage.passed_n       = result.passed_n
                stage.failed_n       = result.failed_n
                stage.duration_s     = result.duration_s
                stage.result_summary = self._make_summary(result)
                stage.error          = ""
                plan.save()
                test_line = (f"\n🧪 {stage.passed_n} test geçti"
                             if stage.passed_n else "")
                self._send(plan.chat_id,
                           f"✅ <b>Aşama {stage.index+1}/{total} tamamlandı</b>\n"
                           f"{stage.goal[:100]}{test_line}")
            else:
                stage.status = StageStatus.FAILED
                plan.status  = PlanStatus.FAILED
                plan.error   = f"Aşama {stage.index+1} başarısız: {stage.error}"
                plan.save()
                log(action=f"plan_runner.plan_fail:{plan.plan_id}:s={stage.index}",
                    category="CODE", risk="HIGH", result="FAIL")
                self._send(plan.chat_id,
                           f"❌ <b>Plan başarısız — Aşama {stage.index+1}/{total}</b>\n"
                           f"Hedef: {stage.goal[:100]}\n"
                           f"Hata: {stage.error[:200]}\n"
                           f"Plan ID: <code>{plan.plan_id}</code>")
                return PlanStatus.FAILED

        if self._cancel.is_set():
            plan.status = PlanStatus.CANCELLED
        else:
            plan.status = PlanStatus.COMPLETED
        plan.save()
        if plan.status == PlanStatus.COMPLETED:
            log(action=f"plan_runner.plan_done:{plan.plan_id}",
                category="CODE", risk="LOW", result="OK")
            self._send(plan.chat_id,
                       f"🎉 <b>Plan tamamlandı</b>\n\n"
                       f"📋 {plan.title}\n"
                       f"✅ {plan.completed_count()}/{total} aşama\n"
                       f"🎯 {plan.target_dir}\n"
                       f"Plan ID: <code>{plan.plan_id}</code>")
            return PlanStatus.COMPLETED
        return PlanStatus.CANCELLED

    def _build_prompt(self, stage: Stage, context: str) -> str:
        parts = []
        if context.strip():
            parts.append("=== Önceki Aşama Özeti ===")
            parts.append(context)
            parts.append("=== Bu Aşamanın Görevi ===")
        parts.append(stage.instructions or stage.goal)
        if stage.acceptance:
            parts.append(f"\nKabul kriteri: {stage.acceptance}")
        return "\n\n".join(parts)

    def _make_summary(self, result) -> str:
        parts = []
        if result.say_summary:
            parts.append(result.say_summary[:_MAX_SUMMARY])
        if result.passed_n:
            parts.append(f"{result.passed_n} test geçti, {result.failed_n} başarısız.")
        if result.finish_reason:
            parts.append(f"finishReason={result.finish_reason}")
        return " | ".join(parts)[:_MAX_SUMMARY]


def list_plans(target_dir: str = None, status: str = None) -> list:
    _PLANS_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for p in sorted(_PLANS_DIR.glob("plan_*.json"),
                    key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if target_dir and d.get("target_dir") != target_dir:
                continue
            if status and d.get("status") != status:
                continue
            results.append({
                "plan_id":    d.get("plan_id"),
                "title":      d.get("title"),
                "status":     d.get("status"),
                "target_dir": d.get("target_dir"),
                "stages":     len(d.get("stages", [])),
                "updated_at": d.get("updated_at"),
            })
        except Exception:
            continue
    return results
