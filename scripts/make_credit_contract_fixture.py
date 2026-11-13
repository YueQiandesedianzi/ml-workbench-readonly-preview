# -*- coding: utf-8 -*-
"""生成阶段 2 使用的冻结契约 fixture（tests/fixtures/mms_credit*）。

为什么需要脚本：split_assignments.csv 必须与原型合成数据的行标识一一对应，
因此它不是手写文件，而是从同一数据生成过程派生出来的冻结工件。

用法：python scripts/make_credit_contract_fixture.py
"""
from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def load_credit_module():
    spec = importlib.util.spec_from_file_location("credit_prototype", ROOT / "workbench_prototype_credit.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module  # dataclass 需要模块已注册
    spec.loader.exec_module(module)
    return module


def segment_ids(credit) -> list[str]:
    """把高基数 segment 作为分组键：泛化目标是「未见过的客群段」。"""
    return [f"seg-{int(value)}" for value in credit._X[:, credit.N_NUM + 3]]


def write_assignments(path: Path, segments: list[str], *, leak: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["row_id", "segment_id", "outer_role"])
        for index, segment in enumerate(segments):
            role = "outer_test" if int(segment.split("-")[1]) % 5 == 0 else "outer_train"
            if leak and index % 977 == 0:
                role = "outer_train"  # 同一 segment 同时出现在训练与评估角色中
            writer.writerow([f"row-{index:05d}", segment, role])


PROTOCOL = {
    "protocol_id": "credit-protocol-v1",
    "inference_target": "custom",
    "inference_target_definition": "泛化到训练中未见过的客群段（segment），而非同一客群段内的新个体。",
    "outer_split": {
        "strategy": "group holdout by segment_id",
        "group_keys": ["segment_id"],
        "held_out_groups": [],
        "n_splits": 1,
    },
    "inner_split": {"strategy": "none", "note": "本原型不做超参搜索；候选配置是预声明的。"},
    "pipeline_scope": {
        "preprocessing": "inner_train_only",
        "feature_selection": "inner_train_only",
        "augmentation": "disabled",
        "representation_learning": "disabled",
    },
    "blind_sets": [],
    "metrics": ["pr_auc", "roc_auc"],
    "status": "FROZEN",
    "frozen_at": "2026-11-13T00:00:00+00:00",
    "frozen_by": "human-研究员",
    "protocol_hash": None,
}

CONTRACT = {
    "contract_id": "credit-contract-v1",
    "protocol_id": "credit-protocol-v1",
    "feature_set_id": "credit-features-v1",
    "task_type": "classification",
    "targets": [{"name": "default", "unit": None, "direction": "maximize"}],
    "row_id": "row_id",
    "split_assignments": "planning/validation/split_assignments.csv",
    "outer_role_column": "outer_role",
    "inner_role_column": None,
    "group_keys": ["segment_id"],
    "blind_role": None,
    "allowed_model_families": ["linear", "tree"],
    "required_package_skills": ["scikit-learn"],
    "forbidden_operations": [
        "random_train_test_split",
        "global_preprocessing_before_cv",
        "blind_set_tuning",
    ],
    "required_outputs": ["run_summary.json", "fold_predictions.csv", "fold_metrics.csv"],
    "status": "READY",
}

MANIFEST = {
    "schema_version": 1,
    "project_id": "credit-leakage-workbench",
    "domain_profile": "tabular_credit_synthetic",
    "mode": "lean",
    "current_gate": "R6",
    "status": "contract_ready_running",
    "inference_target": "custom",
    "artifacts": {
        "research_manifest": "planning/research_manifest.json",
        "split_protocol": "planning/validation/split_protocol.json",
        "split_assignments": "planning/validation/split_assignments.csv",
        "model_execution_contract": "planning/model_execution_contract.json",
        "decisions": "planning/decisions.jsonl",
        "sample_registry": "data/registry/sample_registry.csv",
        "lineage_graph": "data/registry/lineage_graph.json",
        "feature_manifest": "data/features/feature_manifest.json",
    },
    "allowed": {
        "feature_building": True,
        "model_training": True,
        "external_claims": False,
        "next_batch_design": False,
        "paper_claim_freeze": False,
    },
    "blockers": ["尚未记录外部验证；不得据此提出对外泛化 claim"],
    "next_action": {
        "owner": "human",
        "skill": "small-sample-model-benchmarker",
        "reason": "冻结切分已就绪，需要在同一分组协议下比较基线与候选",
    },
    "updated_at": "2026-11-13T00:00:00+00:00",
}

DECISIONS = [
    {"ts": "2026-11-13T00:00:00+00:00", "actor": "human-研究员", "decision": "冻结推理目标：未见客群段",
     "reason": "业务要求对新客群段生效，而非同一段内插值"},
    {"ts": "2026-11-13T00:05:00+00:00", "actor": "human-研究员", "decision": "批准按 segment_id 分组留出",
     "reason": "防止高基数目标编码把验证段标签泄漏进训练"},
]

FEATURE_MANIFEST = {
    "feature_set_id": "credit-features-v1",
    "features": [
        {"name": "income", "source_type": "measured", "unit": "1e3 CNY", "fold_rule": "median impute inner train only",
         "leakage_risk": "low"},
        {"name": "debt_ratio", "source_type": "measured", "unit": "ratio", "fold_rule": "passthrough", "leakage_risk": "low"},
        {"name": "segment_te", "source_type": "derived", "unit": None,
         "fold_rule": "target encoding inner train only", "leakage_risk": "high if fitted on full labels"},
    ],
}

LINEAGE_GRAPH = {
    "nodes": [{"id": "synthetic-source", "kind": "source"}, {"id": "seg-0", "kind": "segment"}],
    "edges": [{"from": "synthetic-source", "to": "seg-0", "relation": "generates"}],
    "note": "合成数据：不包含任何真实客户或个人信息。",
}

SAMPLE_REGISTRY_HEADER = ["row_id", "source_id", "formulation_id", "batch_id", "specimen_id", "measurement_id",
                          "replicate_type", "independence_unit", "target_name", "quality_status"]


def write_project(target: Path, segments: list[str], *, leak: bool) -> None:
    (target / "planning" / "validation").mkdir(parents=True, exist_ok=True)
    (target / "data" / "registry").mkdir(parents=True, exist_ok=True)
    (target / "data" / "features").mkdir(parents=True, exist_ok=True)
    write_assignments(target / "planning" / "validation" / "split_assignments.csv", segments, leak=leak)

    protocol = json.loads(json.dumps(PROTOCOL))
    protocol["protocol_hash"] = ("leaky-" if leak else "frozen-") + "credit-protocol-v1"
    (target / "planning" / "validation" / "split_protocol.json").write_text(
        json.dumps(protocol, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "planning" / "model_execution_contract.json").write_text(
        json.dumps(CONTRACT, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = json.loads(json.dumps(MANIFEST))
    if leak:
        manifest["status"] = "protocol_violation_demo"
        manifest["blockers"] = ["分配文件故意让同一 segment 跨角色，用于演示拒绝运行"]
    (target / "planning" / "research_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "planning" / "decisions.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in DECISIONS), encoding="utf-8")
    (target / "data" / "features" / "feature_manifest.json").write_text(
        json.dumps(FEATURE_MANIFEST, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "data" / "registry" / "lineage_graph.json").write_text(
        json.dumps(LINEAGE_GRAPH, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (target / "data" / "registry" / "sample_registry.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(SAMPLE_REGISTRY_HEADER)
        for index in range(12):
            writer.writerow([f"row-{index:05d}", "synthetic-source", "credit-formulation-1", "batch-1",
                             f"specimen-{index}", f"measurement-{index}", "independent", "measurement",
                             "default", "usable"])


def write_ensemble_project(target: Path, *, rows: int) -> None:
    """CV/集成案例的冻结工件：按 series 分组留出，内层 CV 只在训练组内进行。"""
    (target / "planning" / "validation").mkdir(parents=True, exist_ok=True)
    (target / "data" / "registry").mkdir(parents=True, exist_ok=True)
    (target / "data" / "features").mkdir(parents=True, exist_ok=True)
    with (target / "planning" / "validation" / "split_assignments.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["row_id", "series_id", "outer_role"])
        for index in range(rows):
            series = f"series-{index % 25:02d}"
            role = "outer_test" if (index % 25) % 5 == 0 else "outer_train"
            writer.writerow([f"row-{index:05d}", series, role])

    protocol = {
        "protocol_id": "ensemble-protocol-v1",
        "inference_target": "custom",
        "inference_target_definition": "泛化到未参与模型选择的 series；留出集只用于最终评估。",
        "outer_split": {"strategy": "group holdout by series_id", "group_keys": ["series_id"], "held_out_groups": [], "n_splits": 1},
        "inner_split": {"strategy": "3-fold stratified CV inside outer_train", "n_splits": 3},
        "pipeline_scope": {"preprocessing": "inner_train_only", "feature_selection": "inner_train_only",
                            "augmentation": "disabled", "representation_learning": "disabled"},
        "blind_sets": [],
        "metrics": ["roc_auc", "roc_auc_std", "roc_auc_holdout"],
        "status": "FROZEN",
        "frozen_at": "2026-11-13T00:00:00+00:00",
        "frozen_by": "human-研究员",
        "protocol_hash": "frozen-ensemble-protocol-v1",
    }
    (target / "planning" / "validation" / "split_protocol.json").write_text(
        json.dumps(protocol, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    contract = {
        "contract_id": "ensemble-contract-v1",
        "protocol_id": "ensemble-protocol-v1",
        "feature_set_id": "nonlinear-features-v1",
        "task_type": "classification",
        "targets": [{"name": "label", "unit": None, "direction": "maximize"}],
        "row_id": "row_id",
        "split_assignments": "planning/validation/split_assignments.csv",
        "outer_role_column": "outer_role",
        "inner_role_column": None,
        "group_keys": ["series_id"],
        "blind_role": None,
        "allowed_model_families": ["linear", "tree"],
        "required_package_skills": ["scikit-learn"],
        "forbidden_operations": ["random_train_test_split", "global_preprocessing_before_cv", "blind_set_tuning"],
        "required_outputs": ["run_summary.json", "fold_predictions.csv", "fold_metrics.csv"],
        "status": "READY",
    }
    (target / "planning" / "model_execution_contract.json").write_text(
        json.dumps(contract, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    manifest = {
        "schema_version": 1,
        "project_id": "ensemble-cv-workbench",
        "domain_profile": "tabular_nonlinear_synthetic",
        "mode": "lean",
        "current_gate": "R7",
        "status": "internal_benchmark_running",
        "inference_target": "custom",
        "artifacts": {
            "research_manifest": "planning/research_manifest.json",
            "split_protocol": "planning/validation/split_protocol.json",
            "split_assignments": "planning/validation/split_assignments.csv",
            "model_execution_contract": "planning/model_execution_contract.json",
            "decisions": "planning/decisions.jsonl",
        },
        "allowed": {"feature_building": True, "model_training": True, "external_claims": False,
                     "next_batch_design": False, "paper_claim_freeze": False},
        "blockers": ["留出集尚未做外部验证；不得把留出 AUC 表述为泛化保证"],
        "next_action": {"owner": "human", "skill": "uncertainty-external-validation-auditor",
                         "reason": "内部 benchmark 完成后需要判断不确定性边界"},
        "updated_at": "2026-11-13T00:00:00+00:00",
    }
    (target / "planning" / "research_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "planning" / "decisions.jsonl").write_text(
        json.dumps({"ts": "2026-11-13T00:00:00+00:00", "actor": "human-研究员",
                    "decision": "留出集只用于最终评估，不参与模型选择",
                    "reason": "盲测集一旦用于选择就不再是盲测"}, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    credit = load_credit_module()
    segments = segment_ids(credit)
    write_project(FIXTURES / "mms_credit", segments, leak=False)
    rows = len(segments)
    size = (FIXTURES / "mms_credit" / "planning" / "validation" / "split_assignments.csv").stat().st_size
    write_ensemble_project(FIXTURES / "mms_ensemble", rows=4000)
    print(f"credit fixture：{rows} 行分配，{size} 字节；ensemble fixture：4000 行。泄漏变体由测试在临时目录派生，不入库。")


if __name__ == "__main__":
    main()
