# -*- coding: utf-8 -*-
"""v0.2 交付物：可加载的模型包、独立预测入口与数字可追溯的 HTML 报告。"""
from __future__ import annotations

import csv
import html
import json
from pathlib import Path

from . import core

PREDICT_SCRIPT = '''# -*- coding: utf-8 -*-
"""独立预测入口：只依赖 joblib 与标准库。

用法：python predict.py --input <csv> [--output predictions.csv]
输出：stdout 打印 JSON 摘要；可选写出逐行预测 CSV。
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def load_features(csv_path, columns, numeric_columns):
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in columns if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit("输入缺少列：" + ", ".join(missing))
        rows = list(reader)
    import pandas as pd
    frame = pd.DataFrame(index=range(len(rows)))
    for column in columns:
        values = [row.get(column) for row in rows]
        frame[column] = pd.to_numeric(pd.Series(values, dtype="object"), errors="coerce") \
            if column in numeric_columns else pd.Series(values, dtype="object")
    return frame


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()
    import joblib

    package = Path(__file__).resolve().parent
    manifest = json.loads((package / "model_manifest.json").read_text(encoding="utf-8"))
    model = joblib.load(package / "model.joblib")
    frame = load_features(args.input, manifest["feature_columns"], manifest["numeric_columns"])
    predictions = [float(v) for v in model.predict(frame)]
    if args.output:
        with Path(args.output).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["row_index", "prediction"])
            for index, value in enumerate(predictions):
                writer.writerow([index, value])
    print(json.dumps({"rows": len(predictions), "model_sha256": manifest["model_sha256"],
                      "family": manifest["family"], "target": manifest["target"],
                      "predictions": predictions[:5]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
'''

PACKAGE_README = """# 模型包

由 ML Workbench v0.2 导出，可直接加载预测。

- `model.joblib`：完整 sklearn Pipeline（含折内拟合的预处理）
- `model_manifest.json`：特征列顺序、目标、家族、参数、模型哈希
- `feature_schema.json`：每列的角色与类型，供上游对齐
- `predict.py`：独立预测入口（`python predict.py --input new.csv [--output out.csv]`）
- `example_input.csv`：与训练同 schema 的示例输入

注意：预测输入必须包含 manifest 中列出的全部特征列；缺失列会直接报错，不会静默填补。
"""


def export_model(project: core.Project, run_id: str, *, out_dir: str | Path | None = None) -> dict:
    """导出模型包；包内每个文件都记入 package_manifest.json。"""
    run_dir = project.path("runs", run_id)
    summary = core.read_json(run_dir / "run_summary.json")
    manifest = core.read_json(run_dir / "model_manifest.json")
    dataset = core.load_dataset(project, summary["dataset_id"])
    target_dir = Path(out_dir).expanduser().resolve() if out_dir else project.path("deliverables", f"{run_id}-model")
    if target_dir.exists() and any(target_dir.iterdir()):
        raise core.WorkbenchError(f"导出目录非空：{target_dir}", 2)
    target_dir.mkdir(parents=True, exist_ok=True)

    import shutil
    shutil.copy2(run_dir / "model.joblib", target_dir / "model.joblib")
    shutil.copy2(run_dir / "model_manifest.json", target_dir / "model_manifest.json")
    schema = {"schema_version": core.SCHEMA_VERSION, "dataset_id": dataset["dataset_id"],
              "target": dataset["target"], "roles": dataset["roles"], "columns": dataset["columns"],
              "feature_columns": manifest["feature_columns"]}
    core.write_json(target_dir / "feature_schema.json", schema)
    (target_dir / "predict.py").write_text(PREDICT_SCRIPT, encoding="utf-8")
    (target_dir / "README.md").write_text(PACKAGE_README, encoding="utf-8")

    assignments = core.load_assignments(project, summary["protocol_id"])
    rows = core.dataset_rows(project, dataset)
    example = []
    for index, row in enumerate(rows):
        if assignments.get(f"row-{index:05d}") == "dev":
            example.append({column: row.get(column) for column in manifest["feature_columns"]})
        if len(example) >= 3:
            break
    with (target_dir / "example_input.csv").open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.DictWriter(handle, fieldnames=manifest["feature_columns"])
        writer.writeheader()
        writer.writerows(example)

    files = []
    for path in sorted(target_dir.iterdir()):
        if path.is_file() and path.name != "package_manifest.json":
            payload = path.read_bytes()
            files.append({"name": path.name, "sha256": core.sha256_bytes(payload), "bytes": len(payload)})
    package_manifest = {"schema_version": core.SCHEMA_VERSION, "run_id": run_id, "target": dataset["target"],
                        "family": manifest["family"], "files": files,
                        "package_sha256": core.sha256_bytes(json.dumps(files, sort_keys=True).encode("utf-8")),
                        "exported_at": core.utc_now()}
    core.write_json(target_dir / "package_manifest.json", package_manifest)
    core.append_event(project.root, "model.exported", {"run_id": run_id, "package": str(target_dir.name),
                                                       "package_sha256": package_manifest["package_sha256"]})
    return {"package_dir": str(target_dir), **package_manifest}


def _frame(rows: list[dict], numeric: list[str], categorical: list[str]):
    import pandas as pd
    frame = pd.DataFrame(index=range(len(rows)))
    for column in numeric:
        frame[column] = pd.to_numeric(pd.Series([row.get(column) for row in rows], dtype="object"), errors="coerce")
    for column in categorical:
        frame[column] = pd.Series([row.get(column) for row in rows], dtype="object")
    return frame


def predict_with_package(package_dir: str | Path, csv_path: str | Path) -> dict:
    """在当前进程按模型包预测（CLI 的新进程调用即是独立预测验证）。"""
    package = Path(package_dir).expanduser().resolve()
    manifest = core.read_json(package / "model_manifest.json")
    try:
        import joblib
    except ImportError as exc:
        raise core.WorkbenchError("预测需要 joblib（随 scikit-learn 安装）", 4) from exc
    model = joblib.load(package / "model.joblib")
    with Path(csv_path).expanduser().open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [column for column in manifest["feature_columns"] if column not in (reader.fieldnames or [])]
        if missing:
            raise core.WorkbenchError("预测输入缺少列：" + ", ".join(missing), 2)
        rows = list(reader)
    features = [{column: (row.get(column) or None) for column in manifest["feature_columns"]} for row in rows]
    frame = _frame(features, manifest["numeric_columns"], manifest["categorical_columns"])
    values = [float(value) for value in model.predict(frame)]
    return {"package": str(package), "rows": len(values), "target": manifest["target"],
            "model_sha256": manifest["model_sha256"], "predictions": values}


def _resolve_contract(project: core.Project, protocol: dict) -> dict:
    """协议在合同之前冻结，因此协议里的 contract_id 可能是占位值；按运行记录回退解析。"""
    candidate = protocol.get("contract_id")
    if candidate and candidate != "pending" and project.path("contracts", f"{candidate}.json").is_file():
        return core.read_json(project.path("contracts", f"{candidate}.json"))
    for run_dir in sorted(project.path("runs").glob("run-*"), reverse=True):
        summary_path = run_dir / "run_summary.json"
        if not summary_path.is_file():
            continue
        summary = core.read_json(summary_path)
        if summary.get("protocol_id") == protocol["protocol_id"]:
            contract_path = project.path("contracts", f"{summary['contract_id']}.json")
            if contract_path.is_file():
                return core.read_json(contract_path)
    raise core.WorkbenchError("找不到与该协议关联的合同：请先提出并批准合同，或显式给出 contract_id", 4)


def build_report(project: core.Project, protocol_id: str, *, out_path: str | Path | None = None) -> dict:
    """生成单文件 HTML 报告：每个数字都带 run_id 与产物出处，末尾附证据索引。"""
    protocol = core.load_protocol(project, protocol_id)
    dataset = core.load_dataset(project, protocol["dataset_id"])
    contract = _resolve_contract(project, protocol)
    board = core.read_json(project.path("protocols", f"{protocol_id}.leaderboard.json")) \
        if project.path("protocols", f"{protocol_id}.leaderboard.json").is_file() else {"entries": []}
    valid = [row for row in board.get("entries", []) if row.get("valid_candidate")]
    others = [row for row in board.get("entries", []) if not row.get("valid_candidate")]

    evidence = []

    def number(value, run_id, artifact, label):
        evidence.append({"label": label, "run_id": run_id, "artifact": artifact})
        text = "—" if value is None else (f"{value:.6g}" if isinstance(value, (int, float)) else str(value))
        return (f'<span class="num" data-run="{html.escape(run_id or "")}" '
                f'data-artifact="{html.escape(artifact)}">{html.escape(text)}</span>')

    rows_html = []
    for row in valid:
        run_dir = project.path("runs", row["run_id"])
        verification = core.read_json(run_dir / "verification.json") if (run_dir / "verification.json").is_file() else {}
        verified = "已独立复算" if verification.get("ok") else "未复算"
        rows_html.append(
            "<tr>"
            f"<td>{html.escape(row['run_id'])}</td><td>{html.escape(row['family'])}</td>"
            f"<td>{number(row['fold_mean'], row['run_id'], 'metrics.json', 'primary.fold_mean')}</td>"
            f"<td>{number(row['dev'], row['run_id'], 'metrics.json', 'primary.dev')}</td>"
            f"<td>{html.escape(row['direction'])}</td><td>{html.escape(verified)}</td>"
            "</tr>")
    history_html = "".join(
        f"<tr><td>{html.escape(row['run_id'])}</td><td>{html.escape(row['family'])}</td>"
        f"<td>{html.escape(str(row.get('fold_mean')))}</td><td>{html.escape(str(row.get('status')))}</td>"
        f"<td>未通过验证或协议不可比</td></tr>" for row in others)

    quality = "".join(
        f"<li>[{html.escape(item['severity'])}] {html.escape(item['detail'])}</li>" for item in dataset.get("quality", []))

    packages = sorted(project.path("deliverables").glob("*-model"))
    package_html = "".join(
        f"<li>{html.escape(path.name)}（package_manifest.json 记录 {len(core.read_json(path / 'package_manifest.json')['files'])} 个文件）</li>"
        for path in packages if (path / "package_manifest.json").is_file())

    evidence_html = "".join(
        f"<tr><td>{html.escape(item['label'])}</td><td>{html.escape(item['run_id'])}</td>"
        f"<td><code>runs/{html.escape(item['run_id'])}/{html.escape(item['artifact'])}</code></td></tr>"
        for item in evidence)

    document = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(project.manifest['name'])} · 实验报告</title>
<style>
body{{font-family:-apple-system,"Microsoft YaHei",sans-serif;margin:32px;color:#193130;background:#f7faf9}}
h1{{font-size:22px}} h2{{font-size:16px;margin-top:28px;border-left:4px solid #177a73;padding-left:8px}}
table{{border-collapse:collapse;width:100%;background:#fff}} th,td{{border:1px solid #dfe8e5;padding:6px 9px;font-size:13px;text-align:left}}
code{{font-family:Consolas,monospace;font-size:12px}} .num{{font-family:Consolas,monospace;font-weight:600;color:#105e59}}
.meta{{font-size:12px;color:#6a7d79}} ul{{font-size:13px}}
</style></head><body>
<h1>{html.escape(project.manifest['name'])} · 实验报告</h1>
<p class="meta">项目 {html.escape(project.project_id)} · 协议 {html.escape(protocol_id)} · 生成于 {html.escape(core.utc_now())}</p>

<h2>1. 任务与数据</h2>
<p>目标列 <code>{html.escape(dataset['target'])}</code>；样本 {dataset['row_count']} 行；
数据版本 <code>{html.escape(dataset['dataset_id'])}</code>；原始文件 sha256 <code>{html.escape(dataset['sha256'][:16])}…</code></p>
<ul>{quality or '<li>未发现质量问题</li>'}</ul>

<h2>2. 验证协议（冻结）</h2>
<p>策略 <code>{html.escape(protocol['strategy'])}</code>；折数 {protocol['folds']}；
角色划分 train/dev/test = {protocol['roles']['train']}/{protocol['roles']['dev']}/{protocol['roles']['test']}；
协议哈希 <code>{html.escape(protocol['content_sha256'][:16])}…</code>（封存集 <code>test</code> 不参与探索期评价）</p>

<h2>3. 合同与确认</h2>
<p>主指标 <code>{html.escape(contract['primary_metric'])}</code>（{html.escape(contract['direction'])}，metric_version {contract['metric_version']}）；
预算 max_runs={contract['budget']['max_runs']}；批准人 {html.escape(str(contract.get('approved_by')))}；
合同内容哈希 <code>{html.escape(contract['content_sha256'][:16])}…</code></p>

<h2>4. 有效候选（通过验证且协议可比）</h2>
<table><thead><tr><th>run_id</th><th>家族</th><th>折均值主指标</th><th>dev 主指标</th><th>方向</th><th>复算</th></tr></thead>
<tbody>{''.join(rows_html) or '<tr><td colspan="6">暂无有效候选</td></tr>'}</tbody></table>

<h2>5. 历史记录（失败 / 取消 / 未通过验证）</h2>
<table><thead><tr><th>run_id</th><th>家族</th><th>折均值</th><th>状态</th><th>未入选原因</th></tr></thead>
<tbody>{history_html or '<tr><td colspan="5">无</td></tr>'}</tbody></table>

<h2>6. 模型包</h2>
<ul>{package_html or '<li>尚未导出模型包</li>'}</ul>

<h2>7. 证据索引</h2>
<p class="meta">报告中每个指标数字都可在下表定位到具体运行与产物文件。</p>
<table><thead><tr><th>指标</th><th>run_id</th><th>产物路径</th></tr></thead><tbody>{evidence_html}</tbody></table>
</body></html>
"""
    target = Path(out_path).expanduser().resolve() if out_path else project.path("deliverables", f"report-{protocol_id}.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document, encoding="utf-8")
    core.append_event(project.root, "report.built", {"protocol_id": protocol_id, "path": str(target.name),
                                                     "numbers": len(evidence)})
    return {"report_path": str(target), "numbers": len(evidence), "valid_candidates": len(valid)}
