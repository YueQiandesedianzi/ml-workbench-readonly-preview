# -*- coding: utf-8 -*-
"""
机器学习建模探索工作台 —— 方案推荐 + 多方案试错案例
==================================================
与前几个案例不同，本例聚焦「推荐与试错」这一机制本身：

  1. 任务画像（Diagnosis）：快速跑一次线性模型与随机森林的探针，
     用两者 AUC 差距估计「非线性程度」，据此决定推荐方向；
  2. 多方案批量尝试：每一轮一个 Plan 内含多个候选实验（多个 Run），
     并行评估；结果写入同一轮，形成可比较的证据；
  3. 试错与裁剪（Trial-and-error）：按「历史最优 - 阈值」裁剪表现差的
     方案家族，对最优家族做超参变体精修，再进入下一轮；
  4. 收敛判定：连续精修增益低于阈值即停止，避免无限试错。

数据为合成非线性二分类基准（明确标注，非真实数据）：
  目标由 sin(x0·x1)、x2²、x3·x4 符号、cos(x6)·x7 等非线性项决定，
  线性模型只能捕获少量线性项，树/提升模型可捕获非线性——因此
  「推荐非线性模型优先」这一画像结论是真实有效的。

新增依赖：scikit-learn、numpy。
运行方式：python workbench_prototype_meta.py
事件日志写入本脚本同目录下的 events_meta.jsonl。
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
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.feature_selection import SelectKBest, mutual_info_classif
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import PolynomialFeatures, StandardScaler


# ------------------------- 数据构造（合成非线性基准） -------------------------

def make_nonlinear_case(n: int = 6000, seed: int = 0):
    rng = np.random.RandomState(seed)
    X = rng.standard_normal((n, 10))
    logit = (1.5 * np.sin(X[:, 0] * X[:, 1])
             + 0.8 * X[:, 2] ** 2
             + 1.0 * (X[:, 3] * X[:, 4] > 0)
             + 0.6 * X[:, 5]
             + 0.5 * np.cos(X[:, 6]) * X[:, 7]
             - 0.4 * X[:, 8] ** 2
             + 0.3 * X[:, 9])
    logit = logit - np.mean(logit)
    prob = 1.0 / (1.0 + np.exp(-logit))
    y = (rng.rand(n) < prob).astype(int)
    return X, y


_X, _Y = make_nonlinear_case()
DATA_HASH = hashlib.sha256(
    np.ascontiguousarray(_X).tobytes() + np.ascontiguousarray(_Y).tobytes()
).hexdigest()[:12]
ENV_HASH = hashlib.sha256(f"sklearn=={sklearn.__version__}".encode()).hexdigest()[:12]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def eval_pipeline(config: dict, seed: int) -> dict:
    X_tr, X_te, y_tr, y_te = train_test_split(
        _X, _Y, test_size=0.3, random_state=seed, stratify=_Y
    )
    if config.get("feat") == "poly2":
        poly = PolynomialFeatures(degree=2, include_bias=False)
        X_tr, X_te = poly.fit_transform(X_tr), poly.transform(X_te)
    scaler = StandardScaler()
    X_tr = scaler.fit_transform(X_tr)
    X_te = scaler.transform(X_te)
    sel = config.get("select_k")
    if sel:
        k = min(sel, X_tr.shape[1])
        selector = SelectKBest(partial(mutual_info_classif, random_state=seed), k=k)
        X_tr = selector.fit_transform(X_tr, y_tr)
        X_te = selector.transform(X_te)
    m = config.get("model")
    if m == "lr":
        model = LogisticRegression(C=config.get("C", 1.0), max_iter=5000, solver="lbfgs")
    elif m == "rf":
        model = RandomForestClassifier(n_estimators=config.get("n_estimators", 200),
                                       max_depth=config.get("max_depth"),
                                       random_state=seed, n_jobs=1)
    elif m == "gbm":
        model = GradientBoostingClassifier(n_estimators=config.get("n_estimators", 200),
                                           learning_rate=config.get("lr", 0.1),
                                           max_depth=config.get("max_depth", 3),
                                           random_state=seed)
    else:
        raise ValueError(m)
    model.fit(X_tr, y_tr)
    proba = model.predict_proba(X_te)[:, 1]
    return {"roc_auc": round(float(roc_auc_score(y_te, proba)), 4),
            "n_features": int(X_tr.shape[1])}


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
        run.metrics = eval_pipeline(config, seed)
        run.status = "succeeded"
        task.status = "completed"
        task.result_refs.append(run.id)
        self._put("run", run)
        self.store.append("run.completed", asdict(run))
        return run

    def verify_reproducibility(self, run: Run) -> bool:
        m = eval_pipeline(run.config_snapshot, run.seed)
        ok = abs(m["roc_auc"] - run.metrics["roc_auc"]) < 1e-9
        run.reproducible = ok
        run.reproducibility_report = f"重建 roc_auc={m['roc_auc']}，一致={ok}"
        self.store.append("run.reproducibility_verified", {"run_id": run.id, "ok": ok})
        return ok

    def propose_finding(self, plan: Plan, round_no: int, runs: list, claim: str,
                        ftype: str, confidence: str, *, agent_id: str) -> Finding:
        evidence = [{"name": name, "roc_auc": run.metrics["roc_auc"], "run_id": run.id}
                    for name, _cfg, run in runs]
        f = Finding(
            id=new_id(), plan_id=plan.id, round_no=round_no,
            run_ids=[r.id for _n, _c, r in runs], type=ftype, claim=claim,
            evidence=evidence, confidence=confidence, status="proposed", proposed_by=agent_id,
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


# ------------------------- 任务画像与推荐器 -------------------------

BASE_CANDIDATES = [
    ("线性基线", "linear", {"model": "lr", "feat": "raw", "C": 1.0}),
    ("线性+L2强正则", "linear", {"model": "lr", "feat": "raw", "C": 0.01}),
    ("随机森林", "tree", {"model": "rf", "feat": "raw", "n_estimators": 150}),
    ("梯度提升", "boost", {"model": "gbm", "feat": "raw", "n_estimators": 100, "lr": 0.1, "max_depth": 3}),
    ("线性+多项式2", "feateng", {"model": "lr", "feat": "poly2", "C": 1.0, "select_k": 60}),
]

VARIANTS = {
    "boost": [
        ("GBM·浅(深度2)", "boost", {"model": "gbm", "feat": "raw", "n_estimators": 120, "lr": 0.05, "max_depth": 2}),
        ("GBM·深(深度5)", "boost", {"model": "gbm", "feat": "raw", "n_estimators": 80, "lr": 0.1, "max_depth": 5}),
        ("GBM·低学习率", "boost", {"model": "gbm", "feat": "raw", "n_estimators": 150, "lr": 0.03, "max_depth": 3}),
    ],
    "tree": [
        ("RF·更多树", "tree", {"model": "rf", "feat": "raw", "n_estimators": 200}),
        ("RF·限深度6", "tree", {"model": "rf", "feat": "raw", "n_estimators": 150, "max_depth": 6}),
    ],
    "feateng": [
        ("线性+poly2·选30", "feateng", {"model": "lr", "feat": "poly2", "C": 1.0, "select_k": 30}),
        ("线性+poly2·选120", "feateng", {"model": "lr", "feat": "poly2", "C": 0.5, "select_k": 120}),
    ],
    "linear": [
        ("线性·C=0.1", "linear", {"model": "lr", "feat": "raw", "C": 0.1}),
    ],
}

PRUNE_MARGIN = 0.06   # 试错裁剪：低于历史最优的该幅度则裁剪家族
CONVERGE_EPS = 0.003  # 收敛：精修增益低于该阈值即停止


class Recommender:
    def __init__(self):
        self.history: list[tuple[str, str, dict, float]] = []

    def diagnose(self) -> tuple[dict, str]:
        X_tr, X_te, y_tr, y_te = train_test_split(_X, _Y, test_size=0.3, random_state=0, stratify=_Y)
        sc = StandardScaler()
        lr = LogisticRegression(max_iter=5000, solver="lbfgs").fit(sc.fit_transform(X_tr), y_tr)
        lin = roc_auc_score(y_te, lr.predict_proba(sc.transform(X_te))[:, 1])
        rf = RandomForestClassifier(n_estimators=100, random_state=0, n_jobs=1).fit(X_tr, y_tr)
        tree = roc_auc_score(y_te, rf.predict_proba(X_te)[:, 1])
        profile = {"linear_auc": round(lin, 4), "rf_auc": round(tree, 4),
                   "gap": round(tree - lin, 4)}
        if profile["gap"] > 0.10:
            rationale = (f"非线性探针：线性 {lin:.3f} vs RF {tree:.3f}，gap={tree-lin:.3f} → "
                         "非线性信号强，优先树/提升模型，线性模型作为基线与特征工程对照")
        else:
            rationale = (f"非线性探针：线性 {lin:.3f} vs RF {tree:.3f}，gap={tree-lin:.3f} → "
                         "非线性增益有限，优先轻量线性模型并辅以特征工程")
        return profile, rationale

    def initial_batch(self, profile: dict) -> list[tuple[str, str, dict]]:
        return list(BASE_CANDIDATES)

    def record(self, runs: list[tuple[str, str, dict, float]]) -> None:
        self.history.extend(runs)

    def next_batch(self) -> tuple[list[tuple[str, str, dict]], str]:
        best = max(self.history, key=lambda t: t[3])
        best_family_auc = {fam: max([a for _n, f, _c, a in self.history if f == fam], default=-1)
                           for fam in {f for _n, f, _c, _a in self.history}}
        kept = {fam for fam, a in best_family_auc.items() if a >= best[3] - PRUNE_MARGIN}
        pruned = sorted({f for _n, f, _c, _a in self.history} - kept)
        # 保留最优的两个家族做精修
        top2 = sorted(kept, key=lambda f: best_family_auc[f], reverse=True)[:2]
        batch = []
        for fam in top2:
            batch.extend(VARIANTS.get(fam, []))
        rationale = (f"裁剪表现 < 历史最优 {best[3]} - {PRUNE_MARGIN} 的家族：{pruned or '无'}；"
                     f"对最优家族 {top2} 做超参变体精修")
        return batch, rationale


# ------------------------- Orchestrator（批量轮） -------------------------

class Orchestrator:
    def __init__(self, harness: Harness):
        self.harness = harness

    def run_batch_round(self, study: Study, round_no: int, parent_plan_id: str | None,
                        candidates: list[tuple[str, str, dict]], rationale: str,
                        prev_best: float | None, *, human: str) -> tuple[Round, float]:
        names = [n for n, _f, _c in candidates]
        hyps = [{"id": new_id(), "statement": n} for n in names]
        plan = Plan(
            id=new_id(), study_id=study.id, round_no=round_no, version=1,
            hypotheses=hyps,
            experiment_specs=[{"config": c, "seed": 42, "name": n} for n, _f, c in candidates],
            metrics=[{"name": "roc_auc", "direction": "max"}],
            success_criteria=study.success_criteria, stop_criteria={"max_rounds": 3},
            rationale=rationale, parent_plan_id=parent_plan_id,
        )
        self.harness._put("plan", plan)
        self.harness.store.append("plan.proposed", asdict(plan))
        self.harness.approve_plan(plan, actor=human)

        agent = Agent(id=new_id(), type="executor", capability="多方案并行评估",
                      tool_permissions=["submit_run", "verify_reproducibility"])
        self.harness._put("agent", agent)

        runs: list[tuple[str, str, dict, Any]] = []
        for (name, family, cfg), h in zip(candidates, hyps):
            task = Task(id=new_id(), plan_id=plan.id, round_no=round_no, type="experiment",
                        goal=f"评估候选方案：{name}",
                        input_contract={"hypothesis_id": h["id"]},
                        output_contract={"artifacts": ["run"]},
                        assigned_agent_id=agent.id, tool_permissions=agent.tool_permissions)
            self.harness._put("task", task)
            self.harness.store.append("task.created", asdict(task))
            run = self.harness.submit_run(plan, task, cfg, 42, agent_id=agent.id)
            self.harness.verify_reproducibility(run)
            runs.append((name, family, cfg, run))

        best = max(runs, key=lambda t: t[3].metrics["roc_auc"])
        best_auc = best[3].metrics["roc_auc"]
        summary = "；".join(f"{n}={r.metrics['roc_auc']}" for n, _f, _c, r in runs)
        claim = f"本轮尝试 {len(runs)} 个方案：{summary}；最优 {best[0]}={best_auc}"
        finding = self.harness.propose_finding(
            plan, round_no, [(n, c, r) for n, _f, c, r in runs], claim, "conclusion", "medium", agent_id=agent.id)
        self.harness.confirm_finding(finding, actor=human)

        # 决策：第一轮必 redirect；之后按收敛判定
        if round_no == 1:
            action, reason = "redirect", "多方案初探完成，下一轮精修最优家族"
        elif prev_best is not None and best_auc - prev_best < CONVERGE_EPS:
            action, reason = "stop", f"精修增益 {best_auc-prev_best:.4f} < {CONVERGE_EPS}，已收敛"
        else:
            action, reason = "redirect", "继续精修最优家族"
        decision = self.harness.record_decision(plan, round_no, action, reason, [finding.id], actor=human)

        next_plan_id = None if action == "stop" else new_id()
        round_ = Round(id=new_id(), study_id=study.id, round_no=round_no, plan_id=plan.id,
                       task_ids=[t.id for t in self.harness.registry["task"].values()
                                 if getattr(t, "plan_id", None) == plan.id],
                       finding_ids=[finding.id], decision_ids=[decision.id],
                       next_plan_id=next_plan_id,
                       summary=f"最优 {best[0]}={best_auc}，决策={action}")
        self.harness._put("round", round_)
        self.harness.store.append("round.closed", asdict(round_))
        return round_, best_auc


# ------------------------- 演示 -------------------------

def banner(text: str) -> None:
    print("\n" + "=" * 72)
    print(text)
    print("=" * 72)


def main() -> None:
    log_path = Path(__file__).resolve().with_name("events_meta.jsonl")
    if log_path.exists():
        log_path.unlink()
    store = EventStore(log_path)
    harness = Harness(store)
    orchestrator = Orchestrator(harness)
    recommender = Recommender()

    study = Study(
        id=new_id(), title="案例：非线性二分类 · 方案推荐与多方案试错",
        goal="在多方案并行探索中收敛到最优建模方案",
        constraints={"max_rounds": 3, "budget": "demo"},
        success_criteria={"roc_auc": 0.85},
    )

    banner("机器学习建模探索工作台 · 方案推荐 + 多方案试错案例")
    print(f"课题：{study.title}")
    print(f"数据：合成非线性基准 {_X.shape[0]} 例 × {_X.shape[1]} 维（目标含 sin/平方/交互项）")

    profile, diag_rationale = recommender.diagnose()
    print(f"任务画像：{profile}")
    print(f"画像结论：{diag_rationale}")

    prev_best = None
    parent = None
    for r in range(1, 4):
        if r == 1:
            candidates = recommender.initial_batch(profile)
            batch_rationale = diag_rationale
        else:
            candidates, batch_rationale = recommender.next_batch()
        round_, best_auc = orchestrator.run_batch_round(
            study, r, parent, candidates, batch_rationale, prev_best, human="human-研究员")

        banner(f"第 {r} 轮 · 批量尝试 {len(candidates)} 个方案")
        print(f"  推荐理由 : {batch_rationale}")
        plan = harness.registry["plan"][round_.plan_id]
        for name, family, cfg in candidates:
            task = [t for t in harness.registry["task"].values() if getattr(t, "plan_id", None) == plan.id
                    and t.goal == f"评估候选方案：{name}"][0]
            run = harness.registry["run"][task.result_refs[0]]
            print(f"    · {name:<16} roc_auc={run.metrics['roc_auc']:<8} 可复现={run.reproducible}")
        decision = harness.registry["decision"][round_.decision_ids[0]]
        print(f"  本轮最优 : {best_auc}")
        print(f"  决策     : [{decision.authority}] {decision.action} —— {decision.reason}")

        # 记录历史并更新推荐器
        for name, family, cfg in candidates:
            task = [t for t in harness.registry["task"].values() if getattr(t, "plan_id", None) == plan.id
                    and t.goal == f"评估候选方案：{name}"][0]
            run = harness.registry["run"][task.result_refs[0]]
            recommender.record([(name, family, cfg, run.metrics["roc_auc"])])

        prev_best = best_auc
        parent = plan.id
        if decision.action == "stop":
            break

    events = store.read_all()
    banner("追加式事件源回放")
    print(f"事件日志：{store.path}")
    print(f"共 {len(events)} 条不可变事件")


if __name__ == "__main__":
    main()
