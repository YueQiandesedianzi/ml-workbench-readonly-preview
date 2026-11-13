# -*- coding: utf-8 -*-
"""
机器学习建模探索工作台 —— 交叉验证 + 多方案搜索 + 集成融合
==========================================================
在「方案推荐与试错」案例之上新增两层机制：

  1. 交叉验证（3 折 CV）：用 StratifiedKFold 的均值 AUC 替代单一划分，
     并报告标准差，避免单次划分的方差偏差；
  2. 集成融合（Ensemble）：搜索收敛后，不取单一最优模型，而是把
     「不同家族的最优模型」的袋外(OOF)预测概率做平均融合，
     得到比任一单模型更高的 AUC——体现模型多样性互补。

工作流：
  第 1 轮  多方案批量探索（5 个多样化候选，3 折 CV）
  第 2 轮  裁剪弱家族、精修最优家族（超参变体，3 折 CV）
  第 3 轮  集成融合：取前三个家族最优模型的 OOF 预测平均 → 最终 AUC

数据为合成非线性二分类基准（明确标注，非真实数据）。
新增依赖：scikit-learn、numpy。
运行方式：python workbench_prototype_ensemble.py
事件日志写入本脚本同目录下的 events_ensemble.jsonl。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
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
from sklearn.model_selection import StratifiedKFold, train_test_split
from sklearn.preprocessing import PolynomialFeatures, StandardScaler


def make_nonlinear_case(n: int = 4000, seed: int = 0):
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

# 冻结契约模式：None 表示按既有基线自行分折；否则只用合同冻结的切分。
FROZEN: dict | None = None
_FROZEN_INDEX: tuple[Any, Any] | None = None


def row_ids() -> list[str]:
    """与切分分配文件共享的稳定行标识。"""
    return [f"row-{index:05d}" for index in range(len(_Y))]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _build_model(config: dict, seed: int):
    m = config.get("model")
    if m == "lr":
        return LogisticRegression(C=config.get("C", 1.0), max_iter=5000, solver="lbfgs")
    if m == "rf":
        return RandomForestClassifier(n_estimators=config.get("n_estimators", 150),
                                      max_depth=config.get("max_depth"),
                                      random_state=seed, n_jobs=1)
    if m == "gbm":
        return GradientBoostingClassifier(n_estimators=config.get("n_estimators", 80),
                                          learning_rate=config.get("lr", 0.1),
                                          max_depth=config.get("max_depth", 3),
                                          random_state=seed)
    raise ValueError(m)


def _fit_predict(config: dict, seed: int, X_tr, y_tr, X_te):
    """在给定训练/评估矩阵上执行完整管线，返回 (评估集概率, 特征维度)。"""
    if config.get("feat") == "poly2":
        poly = PolynomialFeatures(degree=2, include_bias=False)
        X_tr = poly.fit_transform(X_tr)
        X_te = poly.transform(X_te)
    scaler = StandardScaler()
    X_tr = scaler.fit_transform(X_tr)
    X_te = scaler.transform(X_te)
    sel = config.get("select_k")
    if sel:
        k = min(sel, X_tr.shape[1])
        selector = SelectKBest(partial(mutual_info_classif, random_state=seed), k=k)
        X_tr = selector.fit_transform(X_tr, y_tr)
        X_te = selector.transform(X_te)
    model = _build_model(config, seed)
    model.fit(X_tr, y_tr)
    return model.predict_proba(X_te)[:, 1], X_tr.shape[1]


def eval_pipeline(config: dict, seed: int) -> dict:
    """3 折 CV 评估，返回平均 AUC、标准差、特征维度与 OOF 预测。

    冻结合同模式下：内层 CV 只在 outer_train 内进行，另在 outer_test 上做一次
    未被模型选择污染的留出评估（roc_auc_holdout），不再对全体数据随机分折。
    """
    if _FROZEN_INDEX is None:
        splits = list(StratifiedKFold(n_splits=3, shuffle=True, random_state=seed).split(_X, _Y))
        outer = None
    else:
        train_idx, outer = _FROZEN_INDEX
        inner = StratifiedKFold(n_splits=3, shuffle=True, random_state=seed).split(_X[train_idx], _Y[train_idx])
        splits = [(train_idx[a], train_idx[b]) for a, b in inner]

    oof = np.zeros(len(_Y))
    aucs = []
    n_feat = 0
    for tr_idx, te_idx in splits:
        proba, n_feat = _fit_predict(config, seed, _X[tr_idx], _Y[tr_idx], _X[te_idx])
        oof[te_idx] = proba
        aucs.append(roc_auc_score(_Y[te_idx], proba))
    metrics = {"roc_auc": round(float(np.mean(aucs)), 4),
               "roc_auc_std": round(float(np.std(aucs)), 4),
               "n_features": int(n_feat),
               "oof_proba": oof}
    if outer is not None:
        train_idx, test_idx = _FROZEN_INDEX
        holdout_proba, n_feat = _fit_predict(config, seed, _X[train_idx], _Y[train_idx], _X[test_idx])
        metrics["roc_auc_holdout"] = round(float(roc_auc_score(_Y[test_idx], holdout_proba)), 4)
        metrics["holdout_proba"] = holdout_proba
        metrics["n_features"] = int(n_feat)
    return metrics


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


AI_AUTO = "ai_auto"
JOINT = "joint"
HUMAN_FINAL = "human_final"
HUMAN_FINAL_ACTIONS = {"redirect", "stop", "change_plan", "allocate_resources"}


# ------------------------- Harness -------------------------

class Harness:
    def __init__(self, store: EventStore):
        self.store = store
        self.registry: dict[str, dict[str, Any]] = {}
        self.oof_preds: dict[str, np.ndarray] = {}
        self.holdout_preds: dict[str, np.ndarray] = {}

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
        result = eval_pipeline(config, seed)
        run.metrics = {"roc_auc": result["roc_auc"], "roc_auc_std": result["roc_auc_std"],
                       "n_features": result["n_features"]}
        if "roc_auc_holdout" in result:
            run.metrics["roc_auc_holdout"] = result["roc_auc_holdout"]
        run.status = "succeeded"
        task.status = "completed"
        task.result_refs.append(run.id)
        self.oof_preds[run.id] = result["oof_proba"]
        if "holdout_proba" in result:
            self.holdout_preds[run.id] = result["holdout_proba"]
        self._put("run", run)
        payload = asdict(run)
        if FROZEN is not None:
            payload["contract"] = FROZEN["_stamp"]
        self.store.append("run.completed", payload)
        return run

    def verify_reproducibility(self, run: Run) -> bool:
        m = eval_pipeline(run.config_snapshot, run.seed)
        ok = abs(m["roc_auc"] - run.metrics["roc_auc"]) < 1e-9
        run.reproducible = ok
        run.reproducibility_report = f"重建 3 折均值={m['roc_auc']}，一致={ok}"
        self.store.append("run.reproducibility_verified", {"run_id": run.id, "ok": ok})
        return ok

    def propose_finding(self, plan: Plan, round_no: int, runs: list, claim: str,
                        ftype: str, confidence: str, *, agent_id: str) -> Finding:
        evidence = [{"name": name, "roc_auc": run.metrics["roc_auc"],
                     "std": run.metrics["roc_auc_std"], "run_id": run.id}
                    for name, _cfg, run in runs]
        f = Finding(id=new_id(), plan_id=plan.id, round_no=round_no,
                    run_ids=[r.id for _n, _c, r in runs], type=ftype, claim=claim,
                    evidence=evidence, confidence=confidence, status="proposed", proposed_by=agent_id)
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


# ------------------------- 候选与推荐 -------------------------

BASE_CANDIDATES = [
    ("线性基线", "linear", {"model": "lr", "feat": "raw", "C": 1.0}),
    ("线性+多项式2", "feateng", {"model": "lr", "feat": "poly2", "C": 1.0, "select_k": 60}),
    ("随机森林", "tree", {"model": "rf", "feat": "raw", "n_estimators": 150}),
    ("梯度提升", "boost", {"model": "gbm", "feat": "raw", "n_estimators": 80, "lr": 0.1}),
    ("梯度提升+多项式2", "boostfe", {"model": "gbm", "feat": "poly2", "n_estimators": 80, "lr": 0.1}),
]

VARIANTS = {
    "boost": [
        ("GBM·低学习率", "boost", {"model": "gbm", "feat": "raw", "n_estimators": 100, "lr": 0.05}),
        ("GBM·限深度3", "boost", {"model": "gbm", "feat": "raw", "n_estimators": 80, "lr": 0.1, "max_depth": 3}),
    ],
    "boostfe": [
        ("GBM+poly2·选30", "boostfe", {"model": "gbm", "feat": "poly2", "n_estimators": 80, "select_k": 30}),
    ],
    "feateng": [
        ("线性+poly2·选120", "feateng", {"model": "lr", "feat": "poly2", "C": 0.5, "select_k": 120}),
        ("线性+poly2·选30", "feateng", {"model": "lr", "feat": "poly2", "C": 1.0, "select_k": 30}),
    ],
    "tree": [
        ("RF·更多树", "tree", {"model": "rf", "feat": "raw", "n_estimators": 250}),
    ],
}

PRUNE_MARGIN = 0.05


def next_batch(history: list) -> tuple[list[tuple[str, str, dict]], str]:
    best = max(history, key=lambda t: t[3])
    fam_auc = {f: max([a for _n, ff, _c, a, _rid in history if ff == f], default=-1)
               for f in {ff for _n, ff, _c, _a, _rid in history}}
    kept = {f for f, a in fam_auc.items() if a >= best[3] - PRUNE_MARGIN}
    pruned = sorted({f for _n, f, _c, _a, _rid in history} - kept)
    top2 = sorted(kept, key=lambda f: fam_auc[f], reverse=True)[:2]
    batch = [v for f in top2 for v in VARIANTS.get(f, [])]
    return batch, f"裁剪家族 {pruned or '无'}；精修最优家族 {top2}"


# ------------------------- Orchestrator -------------------------

class Orchestrator:
    def __init__(self, harness: Harness):
        self.harness = harness

    def run_batch_round(self, study: Study, round_no: int, parent_plan_id: str | None,
                        candidates: list[tuple[str, str, dict]], rationale: str, *,
                        human: str) -> tuple[Round, float, list]:
        hyps = [{"id": new_id(), "statement": n} for n, _f, _c in candidates]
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
        agent = Agent(id=new_id(), type="executor", capability="3 折 CV 评估",
                      tool_permissions=["submit_run", "verify_reproducibility"])
        self.harness._put("agent", agent)

        runs = []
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
        summary = "；".join(f"{n}={r.metrics['roc_auc']}±{r.metrics['roc_auc_std']}"
                            for n, _f, _c, r in runs)
        claim = f"3 折 CV：{summary}；最优 {best[0]}={best_auc}"
        finding = self.harness.propose_finding(
            plan, round_no, [(n, c, r) for n, _f, c, r in runs], claim, "conclusion", "medium", agent_id=agent.id)
        self.harness.confirm_finding(finding, actor=human)

        if round_no == 1:
            action, reason = "redirect", "多方案初探完成，下一轮精修最优家族"
        else:
            action, reason = "redirect", "继续精修最优家族"
        decision = self.harness.record_decision(plan, round_no, action, reason, [finding.id], actor=human)
        round_ = Round(id=new_id(), study_id=study.id, round_no=round_no, plan_id=plan.id,
                       task_ids=[t.id for t in self.harness.registry["task"].values()
                                 if getattr(t, "plan_id", None) == plan.id],
                       finding_ids=[finding.id], decision_ids=[decision.id],
                       next_plan_id=new_id(), summary=f"最优 {best[0]}={best_auc}")
        self.harness._put("round", round_)
        self.harness.store.append("round.closed", asdict(round_))
        return round_, best_auc, runs

    def ensemble_round(self, study: Study, round_no: int, history: list[tuple[str, str, dict, float, str]], *,
                       human: str) -> tuple[Round, float]:
        """取前三个不同家族的最优模型，融合其 OOF 预测概率。"""
        plan = Plan(id=new_id(), study_id=study.id, round_no=round_no, version=1,
                    hypotheses=[{"id": new_id(), "statement": "集成融合前三个家族最优模型"}],
                    experiment_specs=[], metrics=[{"name": "roc_auc", "direction": "max"}],
                    success_criteria=study.success_criteria, stop_criteria={},
                    rationale="搜索收敛，融合不同家族最优模型以利用多样性互补", parent_plan_id=None)
        self.harness._put("plan", plan)
        self.harness.store.append("plan.proposed", asdict(plan))
        self.harness.approve_plan(plan, actor=human)

        fam_best = {}
        for name, family, cfg, auc, run_id in history:
            if family not in fam_best or auc > fam_best[family][3]:
                fam_best[family] = (name, family, cfg, auc, run_id)
        top3 = sorted(fam_best.values(), key=lambda t: t[3], reverse=True)[:3]
        if FROZEN is not None and all(run_id in self.harness.holdout_preds for _n, _f, _c, _a, run_id in top3):
            proba = np.mean([self.harness.holdout_preds[run_id] for _n, _f, _c, _a, run_id in top3], axis=0)
            blended_auc = round(float(roc_auc_score(_Y[_FROZEN_INDEX[1]], proba)), 4)
            blend_note = "冻结留出集（outer_test）平均融合"
        else:
            proba = np.mean([self.harness.oof_preds[run_id] for _n, _f, _c, _a, run_id in top3], axis=0)
            blended_auc = round(float(roc_auc_score(_Y, proba)), 4)
            blend_note = "融合 OOF 预测"
        claim = ("集成融合前三个家族最优模型：" + "、".join(n for n, _f, _c, _a, _r in top3)
                 + f"；{blend_note} AUC={blended_auc}")
        # 结论型 Finding（分析步骤，非新实验）
        f = Finding(id=new_id(), plan_id=plan.id, round_no=round_no,
                    run_ids=[r for _n, _f, _c, _a, r in top3], type="conclusion",
                    claim=claim, evidence=[{"name": n, "roc_auc": a} for n, _f, _c, a, _r in top3],
                    confidence="high", status="proposed", proposed_by="ai")
        self.harness._put("finding", f)
        self.harness.store.append("finding.proposed", asdict(f))
        self.harness.confirm_finding(f, actor=human)
        decision = self.harness.record_decision(plan, round_no, "stop", "集成融合完成，探索结束", [f.id], actor=human)
        round_ = Round(id=new_id(), study_id=study.id, round_no=round_no, plan_id=plan.id,
                       finding_ids=[f.id], decision_ids=[decision.id],
                       summary=f"集成 AUC={blended_auc}")
        self.harness._put("round", round_)
        self.harness.store.append("round.closed", asdict(round_))
        return round_, blended_auc


# ------------------------- 演示 -------------------------

def banner(text: str) -> None:
    print("\n" + "=" * 72)
    print(text)
    print("=" * 72)


def _load_contract_helper():
    """延迟导入，保证未使用 --contract 时脚本仍可独立运行。"""
    try:
        import workbench_contract  # type: ignore
        return workbench_contract
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import workbench_contract  # type: ignore
        return workbench_contract


def main() -> None:
    parser = argparse.ArgumentParser(description="CV 搜索 + 集成融合案例（可选：MMS 冻结合同模式）")
    parser.add_argument("--contract", help="planning/model_execution_contract.json 路径；提供后按冻结合同切分")
    parser.add_argument("--contract-root", help="合同所属项目根目录（默认取合同的上两级）")
    args = parser.parse_args()

    global FROZEN, _FROZEN_INDEX
    if args.contract:
        helper = _load_contract_helper()
        try:
            FROZEN = helper.prepare(args.contract, args.contract_root)
            tr_idx, te_idx = helper.frozen_split(FROZEN["_assignments"], row_ids())
        except helper.ContractError as exc:
            print("[contract] 拒绝运行：" + str(exc), file=sys.stderr)
            raise SystemExit(2) from exc
        _FROZEN_INDEX = (np.asarray(tr_idx, dtype=int), np.asarray(te_idx, dtype=int))
        print(f"[contract] 冻结切分：内层 CV 仅用 {len(tr_idx)} 行，留出 {len(te_idx)} 行不参与选择", flush=True)

    log_path = Path(__file__).resolve().with_name("events_ensemble.jsonl")
    if log_path.exists():
        log_path.unlink()
    store = EventStore(log_path)
    harness = Harness(store)
    orchestrator = Orchestrator(harness)

    study = Study(id=new_id(), title="案例：非线性二分类 · CV 搜索 + 集成融合",
                  goal="通过 3 折 CV 多方案搜索与集成融合，取得稳定高 AUC",
                  constraints={"max_rounds": 3, "budget": "demo"},
                  success_criteria={"roc_auc": 0.80})

    banner("机器学习建模探索工作台 · CV 搜索 + 集成融合案例")
    print(f"课题：{study.title}")
    print(f"数据：合成非线性基准 {_X.shape[0]} 例 × {_X.shape[1]} 维（3 折 CV，均值±标准差）")

    history: list[tuple[str, str, dict, float, str]] = []
    parent = None
    for r in (1, 2):
        candidates, rationale = (BASE_CANDIDATES, "首轮多方案探索") if r == 1 else next_batch(history)
        round_, best_auc, runs = orchestrator.run_batch_round(study, r, parent, candidates, rationale, human="human-研究员")
        banner(f"第 {r} 轮 · 批量尝试 {len(candidates)} 个方案（3 折 CV）")
        print(f"  推荐理由 : {rationale}")
        for name, family, cfg, run in runs:
            print(f"    · {name:<20} roc_auc={run.metrics['roc_auc']}±{run.metrics['roc_auc_std']}")
        decision = harness.registry["decision"][round_.decision_ids[0]]
        print(f"  本轮最优 : {best_auc}")
        print(f"  决策     : [{decision.authority}] {decision.action} —— {decision.reason}")
        for name, family, cfg, run in runs:
            history.append((name, family, cfg, run.metrics["roc_auc"], run.id))
        parent = round_.plan_id

    round3, blended = orchestrator.ensemble_round(study, 3, history, human="human-研究员")
    banner("第 3 轮 · 集成融合")
    print(f"  集成 AUC : {blended}（前三个家族最优模型的 OOF 预测平均）")
    decision = harness.registry["decision"][round3.decision_ids[0]]
    print(f"  决策     : [{decision.authority}] {decision.action} —— {decision.reason}")

    events = store.read_all()
    banner("追加式事件源回放")
    print(f"事件日志：{store.path}")
    print(f"共 {len(events)} 条不可变事件")


if __name__ == "__main__":
    main()
