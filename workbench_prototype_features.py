# -*- coding: utf-8 -*-
"""
机器学习建模探索工作台 —— 特征构建 + 特征选择 复杂案例
=======================================================
案例目标：在「高维 + 交互项 + 大量噪声特征」的合成基准上，演示
特征构建（多项式交互/平方）与特征选择（互信息 SelectKBest）如何
共同提升性能，并让编排器在特征工程策略空间里迭代搜索。

数据构造（明确标注为合成基准，非真实数据）：
  · 52 个原始特征 = 12 个信号特征 + 40 个纯噪声特征；
  · 真实标签由若干交互项/平方项决定（x0*x1、x2^2、x3*x4、x5*x6
    及少量线性项），线性模型直接拟合原始特征会漏掉信号；
  · 因此：原始特征 + 线性模型 → 中等 AUC；多项式构建 + 选择 → 显著提升。

新增依赖：scikit-learn、numpy。
运行方式：python workbench_prototype_features.py
事件日志写入本脚本同目录下的 events_features.jsonl。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_selection import SelectKBest, mutual_info_classif, f_classif
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import PolynomialFeatures, StandardScaler


# ------------------------- 数据构造（合成基准） -------------------------

def make_benchmark(n_samples: int = 4000):
    """合成基准：目标取决于交互/平方项，线性模型无法直接从原始特征捕获。"""
    rng = np.random.RandomState(0)
    n_base, n_noise = 12, 40
    Xb = rng.standard_normal((n_samples, n_base))
    Xn = rng.standard_normal((n_samples, n_noise))
    X = np.hstack([Xb, Xn])
    logit = (2.0 * Xb[:, 0] * Xb[:, 1]
             - 1.5 * Xb[:, 2] ** 2
             + 1.2 * Xb[:, 3] * Xb[:, 4]
             + 0.9 * Xb[:, 5] * Xb[:, 6]
             + 0.7 * Xb[:, 7] - 0.6 * Xb[:, 8] + 0.5 * Xb[:, 9])
    prob = 1.0 / (1.0 + np.exp(-logit))
    y = (rng.rand(n_samples) < prob).astype(int)
    return X, y


_X, _Y = make_benchmark()
DATA_HASH = hashlib.sha256(
    np.ascontiguousarray(_X).tobytes() + np.ascontiguousarray(_Y).tobytes()
).hexdigest()[:12]
ENV_HASH = hashlib.sha256(f"sklearn=={sklearn.__version__}".encode()).hexdigest()[:12]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def eval_pipeline(config: dict, seed: int) -> tuple[float, int]:
    """按 config 执行「构建 → 缩放 → 选择 → 模型」，返回 (val_auc, 特征维度)。"""
    X_tr, X_te, y_tr, y_te = train_test_split(
        _X, _Y, test_size=0.4, random_state=seed, stratify=_Y
    )

    # 1) 特征构建
    if config.get("construct") == "poly2":
        poly = PolynomialFeatures(degree=2, interaction_only=False, include_bias=False)
        X_tr, X_te = poly.fit_transform(X_tr), poly.transform(X_te)

    # 2) 缩放
    if config.get("scale", True):
        scaler = StandardScaler()
        X_tr = scaler.fit_transform(X_tr)
        X_te = scaler.transform(X_te)

    # 3) 特征选择
    sel = config.get("selection")
    if sel:
        method, k = sel.split(":")
        k = int(k)
        score = (partial(mutual_info_classif, random_state=seed) if method == "mi"
                 else f_classif)
        selector = SelectKBest(score, k=k)
        X_tr = selector.fit_transform(X_tr, y_tr)
        X_te = selector.transform(X_te)

    # 4) 模型
    if config.get("model") == "rf":
        model = RandomForestClassifier(n_estimators=150, random_state=seed, n_jobs=-1)
    else:
        model = LogisticRegression(C=config.get("C", 1.0), max_iter=5000, solver="lbfgs")
    model.fit(X_tr, y_tr)
    proba = model.predict_proba(X_te)[:, 1]
    auc = round(float(roc_auc_score(y_te, proba)), 4)
    return auc, int(X_tr.shape[1])


# ------------------------- 实体（同前） -------------------------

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


# ------------------------- 权限常量 -------------------------

AI_AUTO = "ai_auto"
JOINT = "joint"
HUMAN_FINAL = "human_final"
HUMAN_FINAL_ACTIONS = {"redirect", "stop", "change_plan", "allocate_resources"}


# ------------------------- Harness -------------------------

class Harness:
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
            code_commit="abc1234", env_hash=ENV_HASH, data_hash=DATA_HASH,
            config_snapshot=config, seed=seed, status="running",
        )
        auc, n_features = eval_pipeline(config, seed)
        run.metrics = {"val_auc": auc, "n_features": n_features}
        run.status = "succeeded"
        task.status = "completed"
        task.result_refs.append(run.id)
        self._put("run", run)
        self.store.append("run.completed", asdict(run))
        return run

    def verify_reproducibility(self, run: Run) -> bool:
        auc, n_features = eval_pipeline(run.config_snapshot, run.seed)
        ok = abs(auc - run.metrics["val_auc"]) < 1e-9 and n_features == run.metrics["n_features"]
        run.reproducible = ok
        run.reproducibility_report = f"重建 val_auc={auc}（特征维度 {n_features}），一致={ok}"
        self.store.append("run.reproducibility_verified", {"run_id": run.id, "ok": ok})
        return ok

    def propose_finding(self, plan: Plan, round_no: int, run: Run, claim: str,
                        confidence: str, *, agent_id: str) -> Finding:
        f = Finding(
            id=new_id(), plan_id=plan.id, round_no=round_no, run_ids=[run.id],
            type="conclusion", claim=claim,
            evidence=[{"run_id": run.id, "metric": "val_auc", "value": run.metrics["val_auc"],
                       "n_features": run.metrics["n_features"]}],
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


# ------------------------- Orchestrator -------------------------

STRATEGIES = [
    ("基线：原始 52 特征 + 线性模型",
     {"construct": None, "selection": None, "scale": True, "model": "logreg", "C": 1.0}),
    ("构建：多项式(度2，含平方) + 全量特征",
     {"construct": "poly2", "selection": None, "scale": True, "model": "logreg", "C": 1.0}),
    ("构建+选择：多项式(度2) + 互信息 k=50",
     {"construct": "poly2", "selection": "mi:50", "scale": True, "model": "logreg", "C": 1.0}),
    ("构建+选择：多项式(度2) + 互信息 k=30",
     {"construct": "poly2", "selection": "mi:30", "scale": True, "model": "logreg", "C": 1.0}),
    ("非线性基线：随机森林 + 原始特征",
     {"construct": None, "selection": None, "scale": False, "model": "rf"}),
]


class Orchestrator:
    def __init__(self, harness: Harness):
        self.harness = harness

    def run_round(self, study: Study, round_no: int, parent_plan_id: str | None,
                  prev_findings: list, strategy_name: str, strategy_config: dict, *,
                  human: str) -> Round:
        rationale = "初始基线" if not prev_findings else f"依据上轮结论，尝试：{strategy_name}"
        plan = Plan(
            id=new_id(), study_id=study.id, round_no=round_no, version=1,
            hypotheses=[{"id": new_id(), "statement": strategy_name}],
            experiment_specs=[{"config": strategy_config, "seed": 42}],
            metrics=[{"name": "val_auc", "direction": "max", "target": study.success_criteria.get("val_auc", 0.88)}],
            success_criteria=study.success_criteria, stop_criteria={"max_rounds": len(STRATEGIES)},
            rationale=rationale, parent_plan_id=parent_plan_id,
        )
        self.harness._put("plan", plan)
        self.harness.store.append("plan.proposed", asdict(plan))
        self.harness.approve_plan(plan, actor=human)

        agent = Agent(id=new_id(), type="executor", capability="构建特征、选择特征并评估",
                      tool_permissions=["submit_run", "verify_reproducibility"])
        self.harness._put("agent", agent)
        task = Task(id=new_id(), plan_id=plan.id, round_no=round_no, type="experiment",
                    goal="执行特征工程流水线并评估 AUC",
                    input_contract={"hypothesis_id": plan.hypotheses[0]["id"]},
                    output_contract={"artifacts": ["run"]},
                    assigned_agent_id=agent.id, tool_permissions=agent.tool_permissions)
        self.harness._put("task", task)
        self.harness.store.append("task.created", asdict(task))

        cfg = plan.experiment_specs[0]["config"]
        seed = plan.experiment_specs[0]["seed"]
        run = self.harness.submit_run(plan, task, cfg, seed, agent_id=agent.id)
        self.harness.verify_reproducibility(run)

        claim = (f"{strategy_name}：val_auc={run.metrics['val_auc']}，"
                 f"进入模型特征维度={run.metrics['n_features']}")
        finding = self.harness.propose_finding(plan, round_no, run, claim, "medium", agent_id=agent.id)
        self.harness.confirm_finding(finding, actor=human)

        target = plan.success_criteria.get("val_auc", 0.88)
        if run.metrics["val_auc"] >= target:
            action, reason = "stop", f"val_auc 达到目标 {target}"
        elif round_no >= plan.stop_criteria["max_rounds"]:
            action, reason = "stop", "达到最大轮次"
        else:
            action, reason = "redirect", "未达目标，下一轮更换特征工程策略"
        decision = self.harness.record_decision(plan, round_no, action, reason, [finding.id], actor=human)

        next_plan_id = None if action == "stop" else new_id()
        round_ = Round(id=new_id(), study_id=study.id, round_no=round_no, plan_id=plan.id,
                       task_ids=[task.id], finding_ids=[finding.id], decision_ids=[decision.id],
                       next_plan_id=next_plan_id,
                       summary=f"val_auc={run.metrics['val_auc']}，特征维度={run.metrics['n_features']}，决策={action}")
        self.harness._put("round", round_)
        self.harness.store.append("round.closed", asdict(round_))
        return round_


# ------------------------- 演示 -------------------------

def banner(text: str) -> None:
    print("\n" + "=" * 70)
    print(text)
    print("=" * 70)


def main() -> None:
    log_path = Path(__file__).resolve().with_name("events_features.jsonl")
    if log_path.exists():
        log_path.unlink()
    store = EventStore(log_path)
    harness = Harness(store)
    orchestrator = Orchestrator(harness)

    study = Study(
        id=new_id(), title="案例：高维交互特征 + 噪声特征",
        goal="通过特征构建与选择，使 val_auc ≥ 0.88",
        constraints={"max_rounds": len(STRATEGIES), "budget": "demo"},
        success_criteria={"val_auc": 0.88},
    )

    banner("机器学习建模探索工作台 · 特征构建与选择案例")
    print(f"课题：{study.title}")
    print(f"数据：合成基准（{_X.shape[0]} 例 × {_X.shape[1]} 维；12 信号 + 40 噪声；目标含交互/平方项）")
    print(f"数据哈希：{DATA_HASH}；环境哈希：{ENV_HASH}（sklearn {sklearn.__version__}）")

    prev, parent = [], None
    for r in range(1, len(STRATEGIES) + 1):
        name, cfg = STRATEGIES[r - 1]
        round_ = orchestrator.run_round(study, r, parent, prev, name, cfg, human="human-研究员")
        plan = harness.registry["plan"][round_.plan_id]
        run = harness.registry["run"][harness.registry["task"][round_.task_ids[0]].result_refs[0]]
        finding = harness.registry["finding"][round_.finding_ids[0]]
        decision = harness.registry["decision"][round_.decision_ids[0]]
        banner(f"第 {r} 轮 · {name}")
        print(f"  流水线   : {cfg}")
        print(f"  val_auc  : {run.metrics['val_auc']}（进入模型特征维度 {run.metrics['n_features']}）")
        print(f"  可复现   : {run.reproducibility_report}")
        print(f"  决策     : [{decision.authority}] {decision.action} —— {decision.reason}")
        prev = [finding]
        parent = plan.id
        if decision.action == "stop":
            break

    events = store.read_all()
    banner("追加式事件源回放")
    print(f"事件日志：{store.path}")
    print(f"共 {len(events)} 条不可变事件")


if __name__ == "__main__":
    main()
