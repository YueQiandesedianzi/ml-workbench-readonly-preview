# -*- coding: utf-8 -*-
"""v0.2 命令行入口：与服务层共用同一实现，DSH Host 后续调用同一批函数。

用法示例：
  python -m workbench project.create --root <projects_root> --name demo
  python -m workbench dataset.register --project <dir> --csv data.csv --target y --role "g=group"
  python -m workbench split.freeze --project <dir> --strategy group --contract <id>
  python -m workbench contract.propose --project <dir> --dataset <id> --protocol <id> ...
  python -m workbench run.submit --project <dir> --contract <id> --protocol <id> --family ridge
"""
from __future__ import annotations

import argparse
import json
import sys

from . import core, deliverables, runner

# Windows GBK 控制台下打印中文 JSON 会乱码；统一把标准输出/错误切到 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _roles(items: list[str] | None) -> dict[str, str]:
    roles = {}
    for item in items or []:
        if "=" not in item:
            raise core.WorkbenchError(f"--role 需要 列=角色 形式：{item}", 2)
        column, role = item.split("=", 1)
        roles[column.strip()] = role.strip()
    return roles


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m workbench", description="ML Workbench v0.2 核心 CLI")
    sub = parser.add_subparsers(dest="command")

    create = sub.add_parser("project.create", help="创建项目目录与 project.json")
    create.add_argument("--root", required=True, help="项目集合根目录")
    create.add_argument("--name", required=True)

    open_cmd = sub.add_parser("project.open", help="读取项目摘要")
    open_cmd.add_argument("--project", required=True)

    register = sub.add_parser("dataset.register", help="检查并登记 CSV 数据集（原始文件只读复制）")
    register.add_argument("--project", required=True)
    register.add_argument("--csv", required=True)
    register.add_argument("--target", required=True)
    register.add_argument("--role", action="append", default=[], help="列=角色，可重复")
    register.add_argument("--task-type", choices=core.TASK_TYPES, default="regression")
    register.add_argument("--categorical", action="append", default=[], help="指定类别特征列，可重复")

    freeze = sub.add_parser("split.freeze", help="冻结 IID、分组或分类分组分层切分")
    freeze.add_argument("--project", required=True)
    freeze.add_argument("--dataset", required=True)
    freeze.add_argument("--contract", default="pending",
                        help="关联的合同 ID；合同通常在切分之后提出，可留默认值 pending")
    freeze.add_argument("--strategy", choices=["iid", "group", "stratified_group"], required=True)
    freeze.add_argument("--seed", type=int, default=42)
    freeze.add_argument("--folds", type=int, default=5)
    freeze.add_argument("--dev-ratio", type=float, default=0.2)
    freeze.add_argument("--test-ratio", type=float, default=0.2)

    propose = sub.add_parser("contract.propose", help="提出执行合同（内容寻址）")
    propose.add_argument("--project", required=True)
    propose.add_argument("--dataset", required=True)
    propose.add_argument("--protocol", required=True)
    propose.add_argument("--target", required=True)
    propose.add_argument("--primary-metric", default="rmse")
    propose.add_argument("--direction", choices=["minimize", "maximize"], default="minimize")
    propose.add_argument("--metric-version", type=int, default=1)
    propose.add_argument("--max-runs", type=int, default=12)
    propose.add_argument("--wall-clock-minutes", type=int, default=60)
    propose.add_argument("--max-parallel", type=int, default=1)
    propose.add_argument("--module-policy", default="generated_allowed_after_check")
    propose.add_argument("--target-value", type=float, default=None)

    approve = sub.add_parser("contract.approve", help="批准/驳回合同（关键节点人工确认）")
    approve.add_argument("--project", required=True)
    approve.add_argument("--contract", required=True)
    approve.add_argument("--approver", required=True)
    approve.add_argument("--reject", action="store_true")
    approve.add_argument("--note", default="")

    submit = sub.add_parser("run.submit", help="执行一次基线运行")
    submit.add_argument("--project", required=True)
    submit.add_argument("--contract", required=True)
    submit.add_argument("--protocol", required=True)
    submit.add_argument("--family", choices=[*runner.FAMILIES, "custom"])
    submit.add_argument("--algorithm", help="可信 Git 仓库中已提交的 .py 算法模块")
    submit.add_argument("--algorithm-bundle", help="复现包中的算法源码清单 JSON")
    submit.add_argument("--params", default="{}", help="JSON 参数")
    submit.add_argument("--seed", type=int, default=42)
    submit.add_argument("--round-id", help="本轮标识")
    submit.add_argument("--parent-round-id", help="父轮标识")
    submit.add_argument("--changes", help="本轮变化的 JSON 列表或对象")

    verify = sub.add_parser("run.verify", help="独立复算：加载已保存模型重新预测并比对指标")
    verify.add_argument("--project", required=True)
    verify.add_argument("--run", required=True)
    verify.add_argument("--algorithm", help="自定义类所在的可信源码仓库路径")
    verify.add_argument("--algorithm-bundle", help="复现包中的算法源码清单 JSON")

    show = sub.add_parser("leaderboard.show", help="查看榜单（默认只看有效候选）")
    show.add_argument("--project", required=True)
    show.add_argument("--protocol", required=True)
    show.add_argument("--all", action="store_true", help="包含失败与不可比记录")

    export = sub.add_parser("model.export", help="导出可加载的模型包")
    export.add_argument("--project", required=True)
    export.add_argument("--run", required=True)
    export.add_argument("--out")

    predict = sub.add_parser("model.predict", help="用模型包对新数据预测")
    predict.add_argument("--package", required=True)
    predict.add_argument("--csv", required=True)

    report = sub.add_parser("report.build", help="生成数字可追溯的 HTML 报告")
    report.add_argument("--project", required=True)
    report.add_argument("--protocol", required=True)
    report.add_argument("--out")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        if args.command == "project.create":
            project = core.create_project(args.root, args.name)
            _print({"project_root": str(project.root), **project.manifest})
        elif args.command == "project.open":
            project = core.open_project(args.project)
            _print({"project_root": str(project.root), **project.manifest})
        elif args.command == "dataset.register":
            project = core.open_project(args.project)
            roles = _roles(args.role)
            roles[args.target] = core.ROLE_TARGET
            record = core.register_dataset(project, args.csv, roles, task_type=args.task_type,
                                           categorical=tuple(args.categorical))
            keys = ("dataset_id", "row_count", "target", "sha256", "roles", "task_type", "target_labels")
            _print({key: record[key] for key in keys if key in record})
            if record["quality"]:
                print("质量问题：", file=sys.stderr)
                for item in record["quality"]:
                    print(f"  [{item['severity']}] {item['detail']}", file=sys.stderr)
        elif args.command == "split.freeze":
            project = core.open_project(args.project)
            dataset = core.load_dataset(project, args.dataset)
            protocol = core.freeze_split(project, dataset, strategy=args.strategy, contract_id=args.contract,
                                         seed=args.seed, folds=args.folds, dev_ratio=args.dev_ratio,
                                         test_ratio=args.test_ratio)
            _print({"protocol_id": protocol["protocol_id"], "strategy": protocol["strategy"],
                    "roles": protocol["roles"], "content_sha256": protocol["content_sha256"]})
        elif args.command == "contract.propose":
            project = core.open_project(args.project)
            contract = core.propose_contract(project, {
                "dataset_id": args.dataset, "target": args.target, "protocol_id": args.protocol,
                "primary_metric": args.primary_metric, "direction": args.direction,
                "metric_version": args.metric_version,
                "budget": {"max_runs": args.max_runs, "wall_clock_minutes": args.wall_clock_minutes,
                           "max_parallel": args.max_parallel},
                "executor": {"kind": "local-cpu", "threads": 1},
                "module_policy": args.module_policy,
                "stop_criteria": {"target_value": args.target_value, "no_progress_rounds": 2},
            })
            _print({"contract_id": contract["contract_id"], "status": contract["status"],
                    "content_sha256": contract["content_sha256"]})
        elif args.command == "contract.approve":
            project = core.open_project(args.project)
            contract = core.approve_contract(project, args.contract, approver=args.approver,
                                             approve=not args.reject, note=args.note)
            _print({"contract_id": contract["contract_id"], "status": contract["status"],
                    "approved_by": contract["approved_by"]})
        elif args.command == "run.submit":
            project = core.open_project(args.project)
            family = args.family or ("custom" if args.algorithm or args.algorithm_bundle else None)
            if not family:
                raise core.WorkbenchError("请指定 --family、--algorithm 或 --algorithm-bundle", 2)
            try:
                params = json.loads(args.params)
                changes = json.loads(args.changes) if args.changes is not None else None
            except ValueError as exc:
                raise core.WorkbenchError("参数或轮次变化不是合法 JSON：" + str(exc), 2) from exc
            summary = runner.run_baseline(project, args.contract, args.protocol, family=family,
                                          params=params, seed=args.seed, algorithm_path=args.algorithm,
                                          algorithm_bundle=args.algorithm_bundle, round_id=args.round_id,
                                          parent_round_id=args.parent_round_id, changes=changes)
            _print({"run_id": summary["run_id"], "status": summary["status"],
                    "primary_value": summary["primary_value"], "dev_value": summary["dev_value"],
                    "artifacts": len(summary["artifacts"])})
        elif args.command == "run.verify":
            project = core.open_project(args.project)
            _print(runner.verify_run(project, args.run, algorithm_path=args.algorithm,
                                     algorithm_bundle=args.algorithm_bundle))
        elif args.command == "leaderboard.show":
            project = core.open_project(args.project)
            board = runner.load_leaderboard(project, args.protocol, valid_only=not args.all)
            _print({key: board[key] for key in ("protocol_id", "valid_count", "history_count", "note") if key in board}
                   | {"entries": board["entries"]})
        elif args.command == "model.export":
            project = core.open_project(args.project)
            _print(deliverables.export_model(project, args.run, out_dir=args.out))
        elif args.command == "model.predict":
            _print(deliverables.predict_with_package(args.package, args.csv))
        elif args.command == "report.build":
            project = core.open_project(args.project)
            _print(deliverables.build_report(project, args.protocol, out_path=args.out))
        return 0
    except core.WorkbenchError as exc:
        print("失败：" + str(exc), file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
