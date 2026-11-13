# -*- coding: utf-8 -*-
"""
机器学习建模探索工作台 —— 更复杂案例：信贷违约风控式基准
=========================================================
在特征工程案例之上叠加多重真实难点，并演练「记录问题」这一核心能力：
  · 类别不平衡（违约率约 6%）→ 需要 PR-AUC 而非 ROC-AUC 作为主指标；
  · 缺失值（收入/就业状态）→ 需要填补；
  · 混合特征（6 数值 + 3 低基数类别 + 1 高基数类别）→ 需要编码；
  · 高基数类别（segment，约 5000 类）→ 朴素目标编码会泄漏验证集标签；
  · 特征构建（比率/交互）与特征选择（互信息 SelectKBest）。

关键剧情：第 3 轮使用全量目标编码（cv=None）→ PR-AUC 异常飙高 →
AI 提出「异常」类 Finding（疑似目标泄漏）→ 人类确认 → 决策修正为
交叉验证式目标编码（cv=5）→ 指标回落到真实水平。这演示了工作台
如何把「问题」当作一等公民记录并驱动下一轮方案。

数据为合成基准（明确标注，非真实业务数据）。
新增依赖：scikit-learn、numpy。
运行方式：python workbench_prototype_credit.py
事件日志写入本脚本同目录下的 events_credit.jsonl。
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
from sklearn.feature_selection import SelectKBest, mutual_info_classif
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import OneHotEncoder, StandardScaler, TargetEncoder


# ------------------------- 数据构造（合成基准） -------------------------

def make_credit_case(n: int = 20000, seed: int = 0):
    """合成信贷违约基准：不平衡 + 缺失 + 混合特征 + 高基数类别 + 交互信号。"""
    rng = np.random.RandomState(seed)
    income = np.exp(rng.normal(3.9, 0.5, n))
    age = rng.randint(20, 70, n).astype(float)
    debt_ratio = rng.beta(2, 5, n)
    num_open = rng.poisson(3, n).astype(float)
    months_since_delinq = rng.poisson(30, n).astype(float)
    credit_age = rng.poisson(60, n).astype(float)

    employment = rng.randint(0, 5, n).astype(float)
    purpose = rng.randint(0, 6, n).astype(float)
    home = rng.randint(0, 4, n).astype(float)
    segment = rng.randint(0, 5000, n).astype(float)   # 高基数、无真实信号

    logit = (
        1.1 * (debt_ratio > 0.55) * (num_open > 4)
        - 0.9 * (np.log(income + 1.0) - 3.9) / 0.5
        + 0.8 * debt_ratio * num_open / 3.0
        - 0.04 * months_since_delinq
        + 0.25 * (employment == 0)
        + 0.20 * (purpose == 2)
        + 0.10 * (credit_age < 12)
    )
    logit = logit - np.mean(logit) - 2.8
    prob = 1.0 / (1.0 + np.exp(-logit))
    y = (rng.rand(n) < prob).astype(int)

    # 缺失值：仅在生成标签之后注入，保证真值 logit 不被 NaN 污染
    income[rng.rand(n) < 0.08] = np.nan
    employment[rng.rand(n) < 0.05] = np.nan

    X_num = np.column_stack([income, age, debt_ratio, num_open, months_since_delinq, credit_age])
    X_cat = np.column_stack([employment, purpose, home, segment])
    X = np.hstack([X_num, X_cat])
    return X, y  # 前 6 列为数值，后 4 列为类别（末列为高基数 segment）


_X, _Y = make_credit_case()
N_NUM = 6
DATA_HASH = hashlib.sha256(
    np.ascontiguousarray(_X).tobytes() + np.ascontiguousarray(_Y).tobytes()
).hexdigest()[:12]
ENV_HASH = hashlib.sha256(f"sklearn=={sklearn.__version__}".encode()).hexdigest()[:12]

# 冻结契约模式：None 表示按既有基线自行划分；否则使用合同冻结的切分。
FROZEN: dict | None = None
_FROZEN_INDEX: tuple[Any, Any] | None = None


def row_ids() -> list[str]:
    """与切分分配文件共享的稳定行标识。"""
    return [f"row-{index:05d}" for index in range(len(_Y))]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _manual_target_encode(X_cat: np.ndarray, y: np.ndarray) -> np.ndarray:
    """朴素目标编码：用全体标签计算每类均值（含验证集 → 泄漏）。"""
    X_cat = np.asarray(X_cat, dtype=float)
    out = np.zeros_like(X_cat, dtype=float)
    for j in range(X_cat.shape[1]):
        col = X_cat[:, j]
        uniq, inv = np.unique(col, return_inverse=True)
        sums = np.zeros(len(uniq))
        counts = np.zeros(len(uniq))
        np.add.at(sums, inv, y.astype(float))
        np.add.at(counts, inv, 1.0)
        out[:, j] = (sums / counts)[inv]
    return out


def eval_pipeline(config: dict, seed: int) -> dict:
    """执行「填补 → 构建 → 编码 → 缩放 → 选择 → 模型」，返回指标字典。

    默认行为与既有基线一致（随机分层划分）；一旦通过 --contract 提供冻结合同，
    切分只能来自冻结的 split_assignments.csv，不再自行随机切分。
    """
    if _FROZEN_INDEX is not None:
        tr_idx, te_idx = _FROZEN_INDEX
        X_tr, X_te = _X[tr_idx], _X[te_idx]
        y_tr, y_te = _Y[tr_idx], _Y[te_idx]
    else:
        X_tr, X_te, y_tr, y_te = train_test_split(
            _X, _Y, test_size=0.4, random_state=seed, stratify=_Y
        )
    X_num_tr, X_num_te = X_tr[:, :N_NUM], X_te[:, :N_NUM]
    X_cat_tr, X_cat_te = X_tr[:, N_NUM:], X_te[:, N_NUM:]
    X_cat_low_tr, X_cat_low_te = X_cat_tr[:, :3], X_cat_te[:, :3]
    seg_tr, seg_te = X_cat_tr[:, 3:4], X_cat_te[:, 3:4]

    # 1) 填补
    imp_num = SimpleImputer(strategy="median")
    X_num_tr = imp_num.fit_transform(X_num_tr)
    X_num_te = imp_num.transform(X_num_te)
    imp_cat = SimpleImputer(strategy="most_frequent")
    X_cat_low_tr = imp_cat.fit_transform(X_cat_low_tr)
    X_cat_low_te = imp_cat.transform(X_cat_low_te)

    # 2) 特征构建（比率/交互）
    if config.get("construct", False):
        def build(M):
            return np.column_stack([
                M[:, 2] * M[:, 3],                    # 负债率 × 账户数
                M[:, 0] / (M[:, 3] + 1.0),            # 收入 / 账户数
                M[:, 1] * M[:, 2],                    # 年龄 × 负债率
                (M[:, 4] == 0).astype(float),         # 从未逾期标志
            ])
        X_num_tr = np.hstack([X_num_tr, build(X_num_tr)])
        X_num_te = np.hstack([X_num_te, build(X_num_te)])

    # 3) 编码类别
    encode = config.get("encode", "onehot")
    if encode == "onehot":
        ohe = OneHotEncoder(handle_unknown="ignore", sparse_output=False)
        cat_tr = ohe.fit_transform(X_cat_low_tr)
        cat_te = ohe.transform(X_cat_low_te)
        # 高基数 segment 直接丢弃（常见的高基数处理方式）
    elif encode == "target_leaky":
        # 泄漏：低基数 + 高基数 segment 都用全体标签编码（segment 几乎逐样本泄漏）
        X_cat_all = np.hstack([X_cat_low_tr, seg_tr])
        X_cat_te_all = np.hstack([X_cat_low_te, seg_te])
        X_cat_all_rows = np.vstack([X_cat_all, X_cat_te_all])
        y_all = np.concatenate([y_tr, y_te])
        enc = _manual_target_encode(X_cat_all_rows, y_all)
        cat_tr = enc[: X_cat_all.shape[0]]
        cat_te = enc[X_cat_all.shape[0]:]
    elif encode == "target_oof":
        # 正确：仅低基数类别做交叉验证式目标编码，丢弃无信号的高基数 segment
        te = TargetEncoder(cv=5, smooth="auto", target_type="binary")
        te.fit(X_cat_low_tr, y_tr)
        cat_tr = te.transform(X_cat_low_tr)
        cat_te = te.transform(X_cat_low_te)
    else:
        raise ValueError(encode)

    # 4) 缩放数值
    scaler = StandardScaler()
    X_num_tr = scaler.fit_transform(X_num_tr)
    X_num_te = scaler.transform(X_num_te)

    # 5) 合并 + 选择
    X_tr = np.hstack([X_num_tr, cat_tr])
    X_te = np.hstack([X_num_te, cat_te])
    sel = config.get("selection")
    if sel:
        method, k = sel.split(":")
        k = int(k)
        selector = SelectKBest(partial(mutual_info_classif, random_state=seed), k=k)
        X_tr = selector.fit_transform(X_tr, y_tr)
        X_te = selector.transform(X_te)

    # 6) 模型
    model = LogisticRegression(C=config.get("C", 1.0), max_iter=5000, solver="lbfgs",
                               class_weight=config.get("class_weight"))
    model.fit(X_tr, y_tr)
    proba = model.predict_proba(X_te)[:, 1]
    return {
        "pr_auc": round(float(average_precision_score(y_te, proba)), 4),
        "roc_auc": round(float(roc_auc_score(y_te, proba)), 4),
        "n_features": int(X_tr.shape[1]),
    }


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
        payload = asdict(run)
        if FROZEN is not None:
            payload["contract"] = FROZEN["_stamp"]
        self.store.append("run.completed", payload)
        return run

    def verify_reproducibility(self, run: Run) -> bool:
        m = eval_pipeline(run.config_snapshot, run.seed)
        ok = (abs(m["pr_auc"] - run.metrics["pr_auc"]) < 1e-9
              and m["n_features"] == run.metrics["n_features"])
        run.reproducible = ok
        run.reproducibility_report = (f"重建 pr_auc={m['pr_auc']}（维度 {m['n_features']}），一致={ok}")
        self.store.append("run.reproducibility_verified", {"run_id": run.id, "ok": ok})
        return ok

    def propose_finding(self, plan: Plan, round_no: int, run: Run, claim: str,
                        ftype: str, confidence: str, *, agent_id: str) -> Finding:
        f = Finding(
            id=new_id(), plan_id=plan.id, round_no=round_no, run_ids=[run.id],
            type=ftype, claim=claim,
            evidence=[{"run_id": run.id, "pr_auc": run.metrics["pr_auc"],
                       "roc_auc": run.metrics["roc_auc"], "n_features": run.metrics["n_features"]}],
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
    ("基线：OneHot + 逻辑回归（ROC-AUC 视角）",
     {"encode": "onehot", "construct": False, "selection": None, "class_weight": None}),
    ("修正：改 PR-AUC + 类别平衡 + 特征构建",
     {"encode": "onehot", "construct": True, "selection": None, "class_weight": "balanced"}),
    ("构建+目标编码（全量标签，疑似泄漏）",
     {"encode": "target_leaky", "construct": True, "selection": None, "class_weight": "balanced"}),
    ("修正泄漏：交叉验证目标编码(仅低基数) + 互信息选择",
     {"encode": "target_oof", "construct": True, "selection": "mi:10", "class_weight": "balanced"}),
]

class Orchestrator:
    def __init__(self, harness: Harness):
        self.harness = harness
        self.honest_roc_best = 0.0

    def run_round(self, study: Study, round_no: int, parent_plan_id: str | None,
                  prev_findings: list, strategy_name: str, strategy_config: dict, *,
                  human: str) -> Round:
        rationale = "初始基线" if not prev_findings else f"依据上轮结论，尝试：{strategy_name}"
        plan = Plan(
            id=new_id(), study_id=study.id, round_no=round_no, version=1,
            hypotheses=[{"id": new_id(), "statement": strategy_name}],
            experiment_specs=[{"config": strategy_config, "seed": 42}],
            metrics=[{"name": "pr_auc", "direction": "max", "target": study.success_criteria.get("pr_auc", 0.18)}],
            success_criteria=study.success_criteria, stop_criteria={"max_rounds": len(STRATEGIES)},
            rationale=rationale, parent_plan_id=parent_plan_id,
        )
        self.harness._put("plan", plan)
        self.harness.store.append("plan.proposed", asdict(plan))
        self.harness.approve_plan(plan, actor=human)

        agent = Agent(id=new_id(), type="executor", capability="数据清洗、编码、特征工程与评估",
                      tool_permissions=["submit_run", "verify_reproducibility"])
        self.harness._put("agent", agent)
        task = Task(id=new_id(), plan_id=plan.id, round_no=round_no, type="experiment",
                    goal="执行风控建模流水线并评估 PR-AUC",
                    input_contract={"hypothesis_id": plan.hypotheses[0]["id"]},
                    output_contract={"artifacts": ["run"]},
                    assigned_agent_id=agent.id, tool_permissions=agent.tool_permissions)
        self.harness._put("task", task)
        self.harness.store.append("task.created", asdict(task))

        cfg = plan.experiment_specs[0]["config"]
        seed = plan.experiment_specs[0]["seed"]
        run = self.harness.submit_run(plan, task, cfg, seed, agent_id=agent.id)
        self.harness.verify_reproducibility(run)

        pr = run.metrics["pr_auc"]
        roc = run.metrics["roc_auc"]
        nf = run.metrics["n_features"]

        # 异常检测：ROC-AUC 相对历史最优骤升（或 PR-AUC 绝对异常高）→ 疑似泄漏
        is_anomaly = (self.honest_roc_best > 0 and roc > self.honest_roc_best + 0.15) or pr > 0.9
        if is_anomaly:
            claim = (f"ROC-AUC 由历史最优 {self.honest_roc_best:.4f} 骤升至 {roc:.4f}"
                     f"（PR-AUC={pr}），疑似目标编码泄漏了验证集标签")
            finding = self.harness.propose_finding(plan, round_no, run, claim, "anomaly", "high", agent_id=agent.id)
        else:
            self.honest_roc_best = max(self.honest_roc_best, roc)
            claim = (f"{strategy_name}：PR-AUC={pr}（ROC-AUC={roc}），特征维度={nf}")
            finding = self.harness.propose_finding(plan, round_no, run, claim, "conclusion", "medium", agent_id=agent.id)
        self.harness.confirm_finding(finding, actor=human)

        target = plan.success_criteria.get("pr_auc", 0.18)
        if is_anomaly:
            action, reason = "redirect", "确认目标泄漏，修正为交叉验证式目标编码"
        elif pr >= target:
            action, reason = "stop", f"PR-AUC 达到目标 {target}"
        elif round_no >= plan.stop_criteria["max_rounds"]:
            action, reason = "stop", "达到最大轮次"
        else:
            action, reason = "redirect", "未达目标，下一轮更换建模策略"
        decision = self.harness.record_decision(plan, round_no, action, reason, [finding.id], actor=human)

        next_plan_id = None if action == "stop" else new_id()
        round_ = Round(id=new_id(), study_id=study.id, round_no=round_no, plan_id=plan.id,
                       task_ids=[task.id], finding_ids=[finding.id], decision_ids=[decision.id],
                       next_plan_id=next_plan_id,
                       summary=f"pr_auc={pr}，roc_auc={roc}，决策={action}")
        self.harness._put("round", round_)
        self.harness.store.append("round.closed", asdict(round_))
        return round_


# ------------------------- 演示 -------------------------

def banner(text: str) -> None:
    print("\n" + "=" * 70)
    print(text)
    print("=" * 70)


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
    parser = argparse.ArgumentParser(description="信贷违约复杂案例（可选：MMS 冻结合同模式）")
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
        print(f"[contract] 冻结切分：训练 {len(tr_idx)} 行 / 评估 {len(te_idx)} 行（不再随机划分）", flush=True)

    log_path = Path(__file__).resolve().with_name("events_credit.jsonl")
    if log_path.exists():
        log_path.unlink()
    store = EventStore(log_path)
    harness = Harness(store)
    orchestrator = Orchestrator(harness)

    base_rate = float(_Y.mean())
    # 合同模式跑完预声明的 4 个候选（对应 MMS R7 的候选对照），不受演示阈值提前终止影响；
    # 既有基线模式仍沿用 PR-AUC ≥ 0.18 的停止条件。
    success_target = 0.9 if FROZEN is not None else 0.18
    study = Study(
        id=new_id(), title="案例：信贷违约风控式基准",
        goal=("在冻结合同下对照四个预声明候选" if FROZEN is not None else "在类别不平衡与泄漏风险下，使真实 PR-AUC ≥ 0.18"),
        constraints={"max_rounds": len(STRATEGIES), "budget": "demo"},
        success_criteria={"pr_auc": success_target},
    )

    banner("机器学习建模探索工作台 · 信贷违约复杂案例")
    print(f"课题：{study.title}")
    print(f"数据：合成基准 {_X.shape[0]} 例 × {_X.shape[1]} 维；违约率 {base_rate:.3f}")
    print(f"特征：6 数值 + 3 低基数类别 + 1 高基数类别（segment≈5000 类，无真实信号）")
    print(f"数据哈希：{DATA_HASH}；环境哈希：{ENV_HASH}（sklearn {sklearn.__version__}）")

    prev, parent = [], None
    for r in range(1, len(STRATEGIES) + 1):
        name, cfg = STRATEGIES[r - 1]
        round_ = orchestrator.run_round(study, r, parent, prev, name, cfg, human="human-研究员")
        run = harness.registry["run"][harness.registry["task"][round_.task_ids[0]].result_refs[0]]
        finding = harness.registry["finding"][round_.finding_ids[0]]
        decision = harness.registry["decision"][round_.decision_ids[0]]
        banner(f"第 {r} 轮 · {name}")
        print(f"  PR-AUC  : {run.metrics['pr_auc']}（ROC-AUC {run.metrics['roc_auc']}，维度 {run.metrics['n_features']}）")
        print(f"  可复现  : {run.reproducibility_report}")
        print(f"  Finding : [{finding.type}] {finding.claim}")
        print(f"  决策    : [{decision.authority}] {decision.action} —— {decision.reason}")
        prev = [finding]
        parent = round_.plan_id
        if decision.action == "stop":
            break

    events = store.read_all()
    banner("追加式事件源回放")
    print(f"事件日志：{store.path}")
    print(f"共 {len(events)} 条不可变事件")


if __name__ == "__main__":
    main()
