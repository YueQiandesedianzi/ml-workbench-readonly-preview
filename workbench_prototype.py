# -*- coding: utf-8 -*-
"""
机器学习建模探索工作台 —— 最小可运行原型
==========================================
演示设计文档第 11~13 节的三个核心机制：
  1. 追加式事件源：Run / Finding / Decision 落为不可变记录，只追加不覆盖；
  2. Harness 工具接口：submit_run / verify_reproducibility / propose_finding /
     confirm_finding / approve_plan / record_decision；
  3. 决策权限：ai_auto（护栏内自主）、joint（AI 提案、人确认）、human_final（人终审）。

运行方式：python workbench_prototype.py
事件日志写入本脚本同目录下的 events.jsonl。

注意：实验指标为「合成占位值」，仅用于演示流程与可复现性，非真实训练结果。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def synthetic_metric(config: dict, seed: int) -> float:
    """合成占位指标：由 config+seed 确定性决定，用于演示可复现性（非真实训练）。"""
    features = config.get("feature_count", 8)
    val = 0.70 + 0.004 * features + (seed % 5) * 0.0004
    return round(min(val, 0.90), 4)


# ------------------------- 实体（对应第 11 节字段模型） -------------------------

@dataclass
class Study:
    id: str
    title: str
    goal: str
    constraints: dict
    success_criteria: dict
    status: str = "active"


@dataclass
class Plan:
    id: str
    study_id: str
    round_no: int
    version: int
    hypotheses: list
    experiment_specs: list
    metrics: list
    success_criteria: dict
    stop_criteria: dict
    rationale: str
    parent_plan_id: str | None
    status: str = "draft"
    created_by: str = "ai"


@dataclass
class Task:
    id: str
    plan_id: str
    round_no: int
    type: str
    goal: str
    input_contract: dict
    output_contract: dict
    assigned_agent_id: str | None = None
    tool_permissions: list = field(default_factory=list)
    status: str = "queued"
    result_refs: list = field(default_factory=list)


@dataclass
class Agent:
    id: str
    type: str
    capability: str
    tool_permissions: list = field(default_factory=list)
    task_queue: list = field(default_factory=list)
    status: str = "idle"


@dataclass
class Run:
    id: str
    plan_id: str
    task_id: str
    hypothesis_id: str
    code_commit: str
    env_hash: str
    data_hash: str
    config_snapshot: dict
    seed: int
    metrics: dict = field(default_factory=dict)
    status: str = "queued"
    reproducible: bool | None = None
    reproducibility_report: str | None = None


@dataclass
class Finding:
    id: str
    plan_id: str
    round_no: int
    run_ids: list
    type: str
    claim: str
    evidence: list
    confidence: str
    status: str = "proposed"
    proposed_by: str = "ai"
    confirmed_by: str | None = None


@dataclass
class Decision:
    id: str
    plan_id: str
    round_no: int
    actor: str
    action: str
    reason: str
    evidence_refs: list
    authority: str


@dataclass
class Round:
    id: str
    study_id: str
    round_no: int
    plan_id: str
    task_ids: list = field(default_factory=list)
    finding_ids: list = field(default_factory=list)
    decision_ids: list = field(default_factory=list)
    next_plan_id: str | None = None
    summary: str = ""


# ------------------------- 追加式事件源 -------------------------

class EventStore:
    """追加式事件源：事件一经写入不覆盖，天然支持审计与回放。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def append(self, event_type: str, payload: dict) -> None:
        record = {"ts": now(), "type": event_type, "payload": payload}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def read_all(self) -> list[dict]:
        if not self.path.exists():
            return []
        text = self.path.read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines() if line.strip()]


# ------------------------- 权限常量（对应第 13 节） -------------------------

AI_AUTO = "ai_auto"          # 护栏内自主
JOINT = "joint"              # AI 提案、人确认
HUMAN_FINAL = "human_final"  # 人终审

HUMAN_FINAL_ACTIONS = {"redirect", "stop", "change_plan", "allocate_resources"}


# ------------------------- Harness（执行底座） -------------------------

class Harness:
    """自主研究执行底座：智能体的一切有副作用动作都经由这里并计入事件源。"""

    def __init__(self, store: EventStore):
        self.store = store
        self.registry: dict[str, dict[str, Any]] = {}

    def _put(self, kind: str, obj) -> None:
        self.registry.setdefault(kind, {})[obj.id] = obj

    def submit_run(self, plan: Plan, task: Task, config: dict, seed: int, *, agent_id: str) -> Run:
        assert plan.status == "approved", f"护栏拦截：方案 {plan.id} 未获批，禁止执行"
        assert task.assigned_agent_id == agent_id, "护栏拦截：任务未被该智能体认领"
        run = Run(
            id=new_id(), plan_id=plan.id, task_id=task.id,
            hypothesis_id=task.input_contract.get("hypothesis_id", ""),
            code_commit="abc1234",
            env_hash=hashlib.sha256(b"env:py3.12").hexdigest()[:10],
            data_hash=hashlib.sha256(b"data:v1").hexdigest()[:10],
            config_snapshot=config, seed=seed, status="running",
        )
        run.metrics = {"val_auc": synthetic_metric(config, seed)}
        run.status = "succeeded"
        task.status = "completed"
        task.result_refs.append(run.id)
        self._put("run", run)
        self.store.append("run.completed", asdict(run))
        return run

    def verify_reproducibility(self, run: Run) -> bool:
        recomputed = synthetic_metric(run.config_snapshot, run.seed)
        ok = abs(recomputed - run.metrics["val_auc"]) < 1e-9
        run.reproducible = ok
        run.reproducibility_report = f"重建指标={recomputed}，一致={ok}"
        self.store.append("run.reproducibility_verified", {"run_id": run.id, "ok": ok})
        return ok

    def propose_finding(self, plan: Plan, round_no: int, run: Run, claim: str,
                        confidence: str, *, agent_id: str) -> Finding:
        f = Finding(
            id=new_id(), plan_id=plan.id, round_no=round_no, run_ids=[run.id],
            type="conclusion", claim=claim,
            evidence=[{"run_id": run.id, "metric": "val_auc", "value": run.metrics["val_auc"]}],
            confidence=confidence, status="proposed", proposed_by=agent_id,
        )
        self._put("finding", f)
        self.store.append("finding.proposed", asdict(f))
        return f

    def confirm_finding(self, finding: Finding, *, actor: str) -> Finding:
        assert actor.startswith("human"), "权限拦截：结论确认需要人类（joint 模式）"
        finding.status = "confirmed"
        finding.confirmed_by = actor
        self.store.append("finding.confirmed", {"finding_id": finding.id, "by": actor})
        return finding

    def approve_plan(self, plan: Plan, *, actor: str) -> Plan:
        assert actor.startswith("human"), "权限拦截：方案审批需要人类"
        plan.status = "approved"
        self.store.append("plan.approved", {"plan_id": plan.id, "by": actor})
        return plan

    def record_decision(self, plan: Plan, round_no: int, action: str, reason: str,
                        evidence_refs: list, *, actor: str) -> Decision:
        if action in HUMAN_FINAL_ACTIONS:
            authority = HUMAN_FINAL
            assert actor.startswith("human"), f"权限拦截：动作 {action} 需要人类终审"
        elif action == "continue":
            authority = AI_AUTO
        else:
            authority = JOINT
        d = Decision(id=new_id(), plan_id=plan.id, round_no=round_no, actor=actor,
                     action=action, reason=reason, evidence_refs=evidence_refs, authority=authority)
        self._put("decision", d)
        self.store.append("decision.recorded", asdict(d))
        return d


# ------------------------- Orchestrator（单循环编排器骨架） -------------------------

class Orchestrator:
    """Super-Agent 编排器骨架：规划 → 委派 → 执行 → 分析 → 决策 → 回流。"""

    def __init__(self, harness: Harness):
        self.harness = harness

    def run_round(self, study: Study, round_no: int, parent_plan_id: str | None,
                  prev_findings: list, *, human: str) -> Round:
        # 1. AI 起草方案
        feature_count = 8 + (round_no - 1) * 4
        rationale = "初始探索" if not prev_findings else f"依据上轮结论，将 feature_count 调整为 {feature_count}"
        plan = Plan(
            id=new_id(), study_id=study.id, round_no=round_no, version=1,
            hypotheses=[{"id": new_id(), "statement": f"feature_count={feature_count} 可提升 val_auc"}],
            experiment_specs=[{"config": {"feature_count": feature_count, "regularization": 0.001}, "seed": 42}],
            metrics=[{"name": "val_auc", "direction": "max", "target": study.success_criteria.get("val_auc", 0.75)}],
            success_criteria=study.success_criteria, stop_criteria={"max_rounds": 3},
            rationale=rationale, parent_plan_id=parent_plan_id,
        )
        self.harness._put("plan", plan)
        self.harness.store.append("plan.proposed", asdict(plan))

        # 2. 人类审批
        self.harness.approve_plan(plan, actor=human)

        # 3. 分解任务 + 指派智能体
        agent = Agent(id=new_id(), type="executor", capability="运行实验",
                      tool_permissions=["submit_run", "verify_reproducibility"])
        self.harness._put("agent", agent)
        task = Task(id=new_id(), plan_id=plan.id, round_no=round_no, type="experiment",
                    goal="运行一次对照实验",
                    input_contract={"hypothesis_id": plan.hypotheses[0]["id"]},
                    output_contract={"artifacts": ["run"]},
                    assigned_agent_id=agent.id, tool_permissions=agent.tool_permissions)
        self.harness._put("task", task)
        self.harness.store.append("task.created", asdict(task))

        # 4. 执行实验（合成指标）
        cfg = plan.experiment_specs[0]["config"]
        seed = plan.experiment_specs[0]["seed"]
        run = self.harness.submit_run(plan, task, cfg, seed, agent_id=agent.id)

        # 5. 可复现校验
        self.harness.verify_reproducibility(run)

        # 6. AI 提出结论草案
        claim = (f"feature_count={cfg['feature_count']} 时 val_auc={run.metrics['val_auc']}，"
                 f"可复现校验={'通过' if run.reproducible else '失败'}")
        finding = self.harness.propose_finding(plan, round_no, run, claim, "medium", agent_id=agent.id)

        # 7. 人类确认
        self.harness.confirm_finding(finding, actor=human)

        # 8. 决策 + 生成下一轮
        target = plan.success_criteria.get("val_auc", 0.75)
        if run.metrics["val_auc"] >= target:
            action, reason = "stop", f"val_auc 达到目标 {target}"
        elif round_no >= plan.stop_criteria["max_rounds"]:
            action, reason = "stop", "达到最大轮次"
        else:
            action, reason = "redirect", "未达目标，下一轮增大特征规模"
        decision = self.harness.record_decision(plan, round_no, action, reason, [finding.id], actor=human)

        next_plan_id = None if action == "stop" else new_id()
        round_ = Round(id=new_id(), study_id=study.id, round_no=round_no, plan_id=plan.id,
                       task_ids=[task.id], finding_ids=[finding.id], decision_ids=[decision.id],
                       next_plan_id=next_plan_id,
                       summary=f"val_auc={run.metrics['val_auc']}，决策={action}")
        self.harness._put("round", round_)
        self.harness.store.append("round.closed", asdict(round_))
        return round_


# ------------------------- 演示 -------------------------

def banner(text: str) -> None:
    print("\n" + "=" * 68)
    print(text)
    print("=" * 68)


def main() -> None:
    store = EventStore(Path(__file__).resolve().with_name("events.jsonl"))
    harness = Harness(store)
    orchestrator = Orchestrator(harness)

    study = Study(
        id=new_id(), title="示例课题：表格数据二分类",
        goal="寻找 val_auc ≥ 0.75 的模型配置",
        constraints={"max_rounds": 3, "budget": "demo"},
        success_criteria={"val_auc": 0.75},
    )

    banner("机器学习建模探索工作台 · 最小原型演示")
    print(f"课题：{study.title}")
    print(f"目标：{study.goal}（合成占位指标，非真实训练）")

    rounds, prev, parent = [], [], None
    for r in range(1, 4):
        round_ = orchestrator.run_round(study, r, parent, prev, human="human-研究员")
        rounds.append(round_)
        banner(f"第 {r} 轮闭环")
        plan = harness.registry["plan"][round_.plan_id]
        run = harness.registry["run"][harness.registry["task"][round_.task_ids[0]].result_refs[0]]
        finding = harness.registry["finding"][round_.finding_ids[0]]
        decision = harness.registry["decision"][round_.decision_ids[0]]
        print(f"  方案理由 : {plan.rationale}")
        print(f"  实验指标 : val_auc = {run.metrics['val_auc']}（seed={run.seed}）")
        print(f"  可复现   : {run.reproducibility_report}")
        print(f"  结论状态 : {finding.status}（{finding.claim}）")
        print(f"  决策     : [{decision.authority}] {decision.action} —— {decision.reason}")
        prev = [finding]
        parent = plan.id
        if decision.action == "stop":
            break

    # 权限机制演示
    banner("决策权限演示（对应第 13 节）")
    draft_plan = Plan(id=new_id(), study_id=study.id, round_no=99, version=1,
                      hypotheses=[], experiment_specs=[], metrics=[],
                      success_criteria={}, stop_criteria={}, rationale="未审批草案",
                      parent_plan_id=None, status="draft")
    harness._put("plan", draft_plan)
    dummy_task = Task(id=new_id(), plan_id=draft_plan.id, round_no=99, type="experiment",
                      goal="", input_contract={}, output_contract={}, assigned_agent_id="ai-1")
    harness._put("task", dummy_task)

    try:
        harness.submit_run(draft_plan, dummy_task, {"feature_count": 1}, 0, agent_id="ai-1")
    except AssertionError as e:
        print("  护栏拦截（未审批方案不得执行）:", e)

    finding = Finding(id=new_id(), plan_id=draft_plan.id, round_no=99, run_ids=[],
                      type="conclusion", claim="占位结论", evidence=[], confidence="low")
    harness._put("finding", finding)
    try:
        harness.confirm_finding(finding, actor="ai")
    except AssertionError as e:
        print("  权限拦截（AI 不得确认结论）:", e)

    try:
        harness.record_decision(draft_plan, 99, "stop", "演示", [], actor="ai")
    except AssertionError as e:
        print("  权限拦截（AI 不得做终审决策）:", e)

    # 事件源回放
    events = store.read_all()
    banner("追加式事件源回放")
    print(f"事件日志：{store.path}")
    print(f"共 {len(events)} 条不可变事件，类型序列：")
    print("  " + " → ".join(e["type"] for e in events))


if __name__ == "__main__":
    main()
