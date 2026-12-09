# -*- coding: utf-8 -*-
"""
机器学习建模探索工作台 —— 只读回放服务（stdlib-only 后端）
========================================================
功能：
  · 静态托管单页前端（index.html / app.js / styles.css）
  · GET  /api/cases            列出六个策展案例
  · GET  /api/case?name=...    回放重建案例视图（仅策展事件）
  · --stage2-state            为本机冻结项目开启模块登记与运行

运行：python server.py  （然后浏览器打开 http://127.0.0.1:8000）
仅依赖 Python 标准库；仅回放随仓库发布的事件快照，不创建会话文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zipfile import BadZipFile, ZipFile

FRONTEND = Path(__file__).resolve().parent
WORKSPACE = FRONTEND.parent
SESSIONS = FRONTEND / "sessions"
PROJECTS = []
WORKBENCH_PROJECT: Path | None = None
PREFLIGHT_REPORT: Path | None = None
STAGE2 = None
STAGE2_ENDPOINT = "/api/workbench/stage2"
STAGE3_ENDPOINT = "/api/workbench/stage3"
STAGE2_ACTIONS = {"drafts", "validate", "confirm", "run"}
STAGE2_BODY_LIMIT = 512 * 1024
COMPARISON_FILE = "comparison.json"
REPRODUCTION_FILE = "pu-viscosity-repro.zip"
REPRODUCTION_MODULE = "workbench/algorithms/random_forest.py"
REPRODUCTION_MODULES = {
    REPRODUCTION_MODULE,
    "workbench/algorithms/random_forest_log.py",
    "workbench/algorithms/andrade.py",
    "workbench/algorithms/andrade_full_curve.py",
}
WORKBENCH_ROUTES = {
    "/api/workbench/comparison": "comparison",
    "/api/workbench/preflight": "preflight",
    "/api/workbench/synthetic-source": "synthetic-source",
    f"/api/workbench/{REPRODUCTION_FILE}": "archive",
    "/api/workbench/module-source": "source",
}

# 案例标题含中文：在 GBK 等本地代码页的控制台上直接 print 会乱码或抛错，
# 统一把标准输出切换为 UTF-8（可重定向），旧接口不可用时静默跳过。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _load_mms():
    """按路径加载只读门禁适配层，避免依赖 sys.path。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("workbench_mms", FRONTEND / "mms.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


MMS = _load_mms()

# 案例元信息：事件日志文件 → 展示名 / 描述 / 对应原型脚本
CASE_META = [
    {"file": "events.jsonl", "title": "最小原型（合成指标）", "desc": "纯标准库骨架：事件源 + 权限拦截",
     "script": "workbench_prototype.py", "accent": "#8a8a8a"},
    {"file": "events_sklearn.jsonl", "title": "乳腺癌诊断 · 超参搜索", "desc": "真实数据，LogisticRegression 调 C",
     "script": "workbench_prototype_sklearn.py", "accent": "#3a6ea5"},
    {"file": "events_features.jsonl", "title": "特征构建 + 特征选择", "desc": "多项式交互 + 互信息选择",
     "script": "workbench_prototype_features.py", "accent": "#2e7d32"},
    {"file": "events_credit.jsonl", "title": "信贷违约 · 泄漏检测", "desc": "不平衡 + 缺失 + 高基数 + 目标编码泄漏",
     "script": "workbench_prototype_credit.py", "accent": "#c0392b"},
    {"file": "events_meta.jsonl", "title": "方案推荐 + 多方案试错", "desc": "任务画像 + 批量尝试 + 裁剪精修",
     "script": "workbench_prototype_meta.py", "accent": "#c77c1f"},
    {"file": "events_ensemble.jsonl", "title": "交叉验证 + 集成融合", "desc": "3 折 CV + 多家族集成",
     "script": "workbench_prototype_ensemble.py", "accent": "#7b4fa6"},
]

BY_FILE = {m["file"]: m for m in CASE_META}


# ------------------------- 事件读写 -------------------------

def parse_events(path: Path) -> list[dict]:
    """读取必须存在的策展快照；缺失文件不能被误报为合法的空案例。"""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def session_path(name: str) -> Path:
    return SESSIONS / name


def merged_events(name: str) -> list[dict]:
    """只读演示：仅回放随仓库发布的策展事件快照。"""
    return parse_events(WORKSPACE / name)


def append_events(name: str, events: list[dict]) -> None:
    SESSIONS.mkdir(exist_ok=True)
    with open(session_path(name), "a", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


# ------------------------- 事件组装（人工操作） -------------------------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id() -> str:
    return secrets.token_hex(6)


def _ev(t: str, payload: dict) -> dict:
    return {"ts": _now(), "type": t, "payload": payload, "origin": "human"}


def current_open_plan(events: list[dict]) -> dict | None:
    """最近一个已批准但尚未 round.closed 的方案（即“进行中的轮次”）。"""
    plans, approved, closed = {}, set(), set()
    for e in events:
        t, p = e["type"], e.get("payload", {})
        if t == "plan.proposed":
            plans[p["id"]] = p
        elif t == "plan.approved":
            approved.add(p["plan_id"])
        elif t == "round.closed":
            closed.add(p["plan_id"])
    for pid in sorted(plans, key=lambda x: plans[x].get("round_no", 0), reverse=True):
        if pid in approved and pid not in closed:
            return plans[pid]
    return None


def apply_action(events: list[dict], action: str, body: dict) -> tuple[list[dict], str | None]:
    """根据高层动作组装事件序列，返回 (新事件, 错误)。不直接落盘，由调用方追加。"""
    if action == "propose_plan":
        rationale = (body.get("rationale") or "").strip()
        if not rationale:
            return [], "方案理由不能为空"
        hyps = [h.strip() for h in (body.get("hypotheses") or []) if h.strip()] or ["探索方案"]
        round_no = max([e["payload"].get("round_no", 0) for e in events
                        if e["type"] == "plan.proposed"] + [0]) + 1
        plan_id, study_id = _id(), _id()
        hyp_objs = [{"id": _id(), "statement": h} for h in hyps]
        out = [
            _ev("plan.proposed", {"id": plan_id, "study_id": study_id, "round_no": round_no, "version": 1,
                                   "hypotheses": hyp_objs, "experiment_specs": [],
                                   "metrics": [{"name": "metric", "direction": "max"}],
                                   "success_criteria": {}, "stop_criteria": {"max_rounds": 99},
                                   "rationale": rationale, "parent_plan_id": None,
                                   "status": "draft", "created_by": "human"}),
            _ev("plan.approved", {"plan_id": plan_id, "by": "human-研究员"}),
        ]
        return out, None

    plan = current_open_plan(events)
    if not plan:
        return [], "当前没有进行中的方案，请先「新建并批准方案」"

    if action == "record_run":
        valid = [h["id"] for h in plan.get("hypotheses", [])]
        hyp_id = body.get("hypothesis_id") if body.get("hypothesis_id") in valid else (valid[0] if valid else None)
        name = (body.get("name") or "实验").strip()
        metrics = body.get("metrics") if isinstance(body.get("metrics"), dict) else {}
        seed = body.get("seed")
        try:
            seed = int(seed) if seed not in (None, "") else None
        except (TypeError, ValueError):
            seed = None
        task_id, run_id = _id(), _id()
        out = [
            _ev("task.created", {"id": task_id, "plan_id": plan["id"], "round_no": plan.get("round_no"),
                                  "type": "experiment", "goal": "评估候选方案：" + name,
                                  "input_contract": {"hypothesis_id": hyp_id},
                                  "output_contract": {"artifacts": ["run"]}, "assigned_agent_id": _id(),
                                  "tool_permissions": ["submit_run", "verify_reproducibility"],
                                  "status": "queued", "result_refs": []}),
            _ev("run.completed", {"id": run_id, "plan_id": plan["id"], "task_id": task_id,
                                   "hypothesis_id": hyp_id, "code_commit": "manual", "env_hash": "manual",
                                   "data_hash": "manual", "config_snapshot": {"model": name}, "seed": seed,
                                   "metrics": metrics, "status": "succeeded",
                                   "reproducible": None, "reproducibility_report": None}),
            _ev("run.reproducibility_verified", {"run_id": run_id, "ok": True}),
        ]
        return out, None

    if action == "record_finding":
        claim = (body.get("claim") or "").strip()
        if not claim:
            return [], "结论内容不能为空"
        ftype = body.get("type") if body.get("type") in ("conclusion", "problem", "anomaly") else "conclusion"
        fid = _id()
        out = [
            _ev("finding.proposed", {"id": fid, "plan_id": plan["id"], "round_no": plan.get("round_no"),
                                      "run_ids": [], "type": ftype, "claim": claim, "evidence": [],
                                      "confidence": "medium", "status": "proposed",
                                      "proposed_by": "human-研究员", "confirmed_by": None}),
            _ev("finding.confirmed", {"finding_id": fid, "by": "human-研究员"}),
        ]
        return out, None

    if action == "record_decision":
        act = body.get("decision_action") if body.get("decision_action") in ("redirect", "stop") else "redirect"
        authority = body.get("authority") if body.get("authority") in ("human_final", "ai_auto", "joint") else "human_final"
        reason = (body.get("reason") or "").strip() or "未填写理由"
        out = [_ev("decision.recorded", {"id": _id(), "plan_id": plan["id"], "round_no": plan.get("round_no"),
                                          "actor": "human-研究员", "action": act, "reason": reason,
                                          "evidence_refs": [], "authority": authority})]
        return out, None

    if action == "close_round":
        pid, rno = plan["id"], plan.get("round_no")
        task_ids = [e["payload"]["id"] for e in events if e["type"] == "task.created" and e["payload"].get("plan_id") == pid]
        finding_ids = [e["payload"]["id"] for e in events if e["type"] == "finding.proposed" and e["payload"].get("plan_id") == pid]
        decision_ids = [e["payload"]["id"] for e in events if e["type"] == "decision.recorded" and e["payload"].get("plan_id") == pid]
        summary = (body.get("summary") or "").strip() or "人工关闭本轮"
        out = [_ev("round.closed", {"id": _id(), "study_id": plan.get("study_id", _id()), "round_no": rno,
                                     "plan_id": pid, "task_ids": task_ids, "finding_ids": finding_ids,
                                     "decision_ids": decision_ids, "next_plan_id": None, "summary": summary})]
        return out, None

    return [], "未知操作：" + str(action)


# ------------------------- 事件回放重建 -------------------------

def _hypothesis_name(plan: dict, hypothesis_id: str) -> str:
    for h in plan.get("hypotheses", []):
        if h.get("id") == hypothesis_id:
            return h.get("statement", hypothesis_id)
    return hypothesis_id


def reconstruct_case(events: list[dict]) -> dict:
    plans, approved, runs, repro, findings, confirmed, decisions, rounds = {}, set(), {}, {}, {}, set(), {}, []
    tasks = {}
    for e in events:
        t, p = e["type"], e.get("payload", {})
        if t == "plan.proposed":
            plans[p["id"]] = p
        elif t == "plan.approved":
            approved.add(p["plan_id"])
        elif t == "task.created":
            tasks[p["id"]] = p
        elif t == "run.completed":
            runs[p["id"]] = p
        elif t == "run.reproducibility_verified":
            repro[p["run_id"]] = p.get("ok", True)
        elif t == "finding.proposed":
            findings[p["id"]] = p
        elif t == "finding.confirmed":
            confirmed.add(p["finding_id"])
        elif t == "decision.recorded":
            decisions[p["id"]] = p
        elif t == "round.closed":
            rounds.append(p)

    def make_round(plan_id: str, round_no: int, open_flag: bool, summary: str) -> dict:
        # 回放是纯函数：不要修改 events 中 plan.proposed 的原始 payload。
        plan = dict(plans.get(plan_id, {}))
        plan["status"] = "approved" if plan_id in approved else plan.get("status", "draft")
        hname = {h.get("id"): h.get("statement") for h in plan.get("hypotheses", [])}
        round_runs = []
        for r in runs.values():
            if r.get("plan_id") == plan_id:
                hyp_id = r.get("hypothesis_id")
                goal = tasks.get(r.get("task_id"), {}).get("goal", "")
                name = (hname.get(hyp_id)
                        or goal.replace("评估候选方案：", "")
                        or r.get("config_snapshot", {}).get("model", "实验"))
                round_runs.append({
                    "name": name,
                    "metrics": r.get("metrics", {}),
                    "reproducible": repro.get(r.get("id"), None),
                    "config": r.get("config_snapshot", {}),
                    "seed": r.get("seed"),
                })
        round_runs.sort(key=lambda r: list(r["metrics"].values())[0] if r["metrics"] else 0, reverse=True)
        plan_findings = [f for f in findings.values() if f.get("plan_id") == plan_id]
        finding = None
        if plan_findings:
            finding = dict(plan_findings[-1])
            finding["status"] = "confirmed" if finding.get("id") in confirmed else finding.get("status")
        plan_decisions = [d for d in decisions.values() if d.get("plan_id") == plan_id]
        decision = plan_decisions[-1] if plan_decisions else None
        return {
            "round_no": round_no,
            "rationale": plan.get("rationale", ""),
            "runs": round_runs,
            "finding": finding,
            "decision": decision,
            "summary": summary,
            "open": open_flag,
        }

    view, closed_ids = [], set()
    for rc in sorted(rounds, key=lambda r: r.get("round_no", 0)):
        closed_ids.add(rc.get("plan_id"))
        view.append(make_round(rc.get("plan_id"), rc.get("round_no"), False, rc.get("summary", "")))
    for pid, plan in plans.items():
        if pid in approved and pid not in closed_ids:
            view.append(make_round(pid, plan.get("round_no", len(view) + 1), True, ""))
    view.sort(key=lambda r: r["round_no"])

    return {"rounds": view, "events_count": len(events),
            # 只读事件账本需要时间与摘要；源文件仍为六份已审查的策展快照。
            "event_stream": [
                {"type": e["type"], "origin": e.get("origin", "script"),
                 "ts": e.get("ts", ""), "payload": e.get("payload", {})}
                for e in events
            ]}


# ------------------------- HTTP 服务 -------------------------

def _workbench_artifact(root: Path, name: str) -> Path:
    """只解析配置项目的固定交付物，拒绝重定向的目录或文件。"""
    expected = root / "deliverables" / name
    if expected.resolve(strict=True) != expected or not expected.is_file():
        raise FileNotFoundError(name)
    return expected


def _workbench_comparison(root: Path) -> dict:
    document = json.loads(_workbench_artifact(root, COMPARISON_FILE).read_text(encoding="utf-8"))
    if (
        not isinstance(document, dict)
        or document.get("schema_version") != 1
        or not all(isinstance(document.get(key), dict) for key in ("project", "dataset", "protocol"))
        or not isinstance(document.get("runs"), list)
        or not all(isinstance(run, dict) for run in document["runs"])
    ):
        raise ValueError("unsupported comparison")
    return document


def _workbench_preflight(path: Path) -> dict:
    """Read the configured summary. The request never supplies a file path."""
    if path.resolve(strict=True) != path or not path.is_file():
        raise FileNotFoundError(path.name)
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise ValueError("unsupported preflight report")
    tasks = document.get("tasks")
    if not isinstance(tasks, list) or not all(isinstance(task, dict) for task in tasks):
        raise ValueError("invalid preflight tasks")
    return document


SYNTHETIC_SOURCE = "sources/synthetic_pu_tensile.csv"
SYNTHETIC_SOURCE_LIMIT = 1024 * 1024


def _workbench_synthetic_source(preflight: Path, report: dict) -> bytes:
    """Serve only the synthetic CSV named by the configured report and verified by its digest."""
    if report.get("data_kind") != "synthetic":
        raise FileNotFoundError("no synthetic source")
    task = next((item for item in report["tasks"] if item.get("id") == "synthetic-pu-tensile"), {})
    source = task.get("source")
    if not isinstance(source, dict) or source.get("path") != SYNTHETIC_SOURCE:
        raise FileNotFoundError("no synthetic source")
    path = preflight.parent / SYNTHETIC_SOURCE
    if path.resolve(strict=True) != path or not path.is_file():
        raise FileNotFoundError(path.name)
    with path.open("rb") as handle:
        payload = handle.read(SYNTHETIC_SOURCE_LIMIT + 1)
    if len(payload) > SYNTHETIC_SOURCE_LIMIT or hashlib.sha256(payload).hexdigest() != source.get("sha256"):
        raise ValueError("synthetic source does not match the registered digest")
    return payload


def _workbench_module_source(comparison: dict, archive_bytes: bytes, round_id: str | None = None) -> dict:
    records = set()
    for run in comparison["runs"]:
        if round_id is not None and run.get("round_id") != round_id:
            continue
        algorithm = run.get("algorithm")
        if not isinstance(algorithm, dict) or not isinstance(algorithm.get("path"), str):
            continue
        path = algorithm["path"].removeprefix("source/")
        if path not in REPRODUCTION_MODULES or (round_id is None and path != REPRODUCTION_MODULE):
            continue
        checksum = algorithm.get("sha256")
        if isinstance(checksum, str):
            records.add((path, checksum.lower()))
    if not records:
        raise FileNotFoundError(round_id or REPRODUCTION_MODULE)
    if len(records) != 1:
        raise ValueError("ambiguous module registration")
    module, registered_checksum = records.pop()
    member = f"source/{module}"
    with ZipFile(BytesIO(archive_bytes)) as archive:
        entries = [entry for entry in archive.infolist() if entry.filename == member]
        if len(entries) != 1 or entries[0].file_size > 256 * 1024:
            raise ValueError("invalid module entry")
        source = archive.read(entries[0])
    checksum = hashlib.sha256(source).hexdigest()
    if checksum != registered_checksum:
        raise ValueError("mismatched module checksum")
    return {"path": module, "sha256": checksum, "source": source.decode("utf-8")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静默日志
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra_headers: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            return self._send(200, (FRONTEND / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/viscosity":
            return self._send(200, (FRONTEND / "viscosity.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/preflight":
            return self._send(200, (FRONTEND / "preflight.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/stage2":
            return self._send(200, (FRONTEND / "stage2.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/stage3":
            return self._send(200, (FRONTEND / "stage3.html").read_bytes(), "text/html; charset=utf-8")
        if path in (
            "/app.js", "/styles.css", "/workbench-shell.css",
            "/viscosity.js", "/viscosity.css", "/preflight.js", "/preflight.css",
            "/stage2.js", "/stage2.css", "/stage3.js", "/stage3.css",
        ):
            ctype = "application/javascript; charset=utf-8" if path.endswith(".js") else "text/css; charset=utf-8"
            return self._send(200, (FRONTEND / path.lstrip("/")).read_bytes(), ctype)
        if path == STAGE2_ENDPOINT and not parsed.params and not parsed.query:
            return self._send_stage2("catalog")
        if path == STAGE3_ENDPOINT and not parsed.params and not parsed.query:
            return self._send_stage2("catalog", stage=3)
        if path in WORKBENCH_ROUTES:
            artifact = WORKBENCH_ROUTES[path]
            if parsed.params or (parsed.query and artifact != "source"):
                return self._send(404, b'{"error":"not found"}')
            round_id = None
            if parsed.query:
                try:
                    query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
                except ValueError:
                    return self._send(404, b'{"error":"not found"}')
                round_id = query.get("round_id", [""])[0]
                if not round_id or len(round_id) > 80:
                    return self._send(404, b'{"error":"not found"}')
            return self._send_workbench_project(artifact=artifact, round_id=round_id)
        if path == "/api/cases":
            cases = []
            for m in CASE_META:
                p = WORKSPACE / m["file"]
                if not p.is_file():
                    cases.append({"file": m["file"], "title": m["title"], "desc": m["desc"],
                                  "accent": m["accent"], "exists": False,
                                  "events_count": 0, "session_count": 0,
                                  "rounds": 0, "best": None,
                                  "error": "事件快照缺失"})
                    continue
                events = merged_events(m["file"])
                data = reconstruct_case(events)
                best = None
                for r in data["rounds"]:
                    for run in r["runs"]:
                        for k, v in run["metrics"].items():
                            if isinstance(v, (int, float)) and not k.startswith("n_feature") and not k.endswith("_std"):
                                if best is None or v > best[1]:
                                    best = (k, v)
                cases.append({"file": m["file"], "title": m["title"], "desc": m["desc"],
                              "accent": m["accent"], "exists": True,
                              "events_count": len(events),
                              "session_count": 0,
                              "rounds": len(data["rounds"]),
                              "best": ({"key": best[0], "value": round(best[1], 4)} if best else None)})
            missing = [c["file"] for c in cases if not c["exists"]]
            if missing:
                body = json.dumps({"error": "发布内容不完整：缺少事件快照 " + ", ".join(missing),
                                   "cases": cases}, ensure_ascii=False).encode("utf-8")
                return self._send(503, body)
            return self._send(200, json.dumps(cases, ensure_ascii=False).encode("utf-8"))
        if path == "/api/case":
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            meta = BY_FILE.get(name)
            if not meta:
                return self._send(404, b'{"error":"not found"}')
            if not (WORKSPACE / name).is_file():
                body = json.dumps({"error": "发布内容不完整：事件快照缺失"}, ensure_ascii=False).encode("utf-8")
                return self._send(503, body)
            events = merged_events(name)
            data = reconstruct_case(events)
            data.update({"file": name, "title": meta["title"], "desc": meta["desc"], "accent": meta["accent"]})
            plan = current_open_plan(events)
            data["open_plan"] = ({"id": plan["id"], "round_no": plan.get("round_no"),
                                  "rationale": plan.get("rationale", ""),
                                  "hypotheses": [{"id": h["id"], "statement": h["statement"]}
                                                 for h in plan.get("hypotheses", [])]} if plan else None)
            return self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"))
        if path == "/api/project":
            if not PROJECTS:
                body = json.dumps({"configured": False, "readonly": True,
                                   "message": "未配置 MMS 项目目录；使用 --project 指定后重试。"},
                                  ensure_ascii=False).encode("utf-8")
                return self._send(200, body)
            projects = []
            for index, raw in enumerate(PROJECTS, start=1):
                try:
                    root = MMS.resolve_project(raw)
                    projects.append({"label": root.name, **MMS.project_view(root)})
                except MMS.MmsError as exc:
                    projects.append({"label": f"项目 {index}", "configured": False, "error": str(exc)})
            body = json.dumps({"configured": True, "readonly": True, "projects": projects},
                              ensure_ascii=False).encode("utf-8")
            return self._send(200, body)
        if path == "/api/project/artifact":
            if not PROJECTS:
                return self._send(404, b'{"error":"not found"}')
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            for raw in PROJECTS:
                try:
                    root = MMS.resolve_project(raw)
                    view = MMS.artifact_view(root, name)
                    return self._send(200, json.dumps(view, ensure_ascii=False).encode("utf-8"))
                except MMS.MmsError as exc:
                    if "未登记的工件名" in str(exc):
                        continue
            return self._send(404, b'{"error":"not found"}')
        return self._send(404, b'{"error":"not found"}')

    def _local_origin(self, *, require_origin: bool = False) -> bool:
        hostnames = ("127.0.0.1", "localhost", "[::1]")
        authorities = {*hostnames, *(f"{name}:{self.server.server_port}" for name in hostnames)}
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        return (len(hosts) == 1 and hosts[0].lower() in authorities
                and (origins == [] and not require_origin
                     or len(origins) == 1 and origins[0].lower() == f"http://{hosts[0].lower()}")
                and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin"))

    def _send_workbench_project(self, *, artifact: str, round_id: str | None = None) -> None:
        def respond(code: int, body: dict) -> None:
            return self._send(
                code, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                extra_headers={"Cache-Control": "no-store"},
            )

        if not self._local_origin():
            return respond(403, {"error": "工作台交付物仅向本机同源页面开放。"})
        if artifact == "synthetic-source":
            if PREFLIGHT_REPORT is None:
                return respond(404, {"error": "当前工作区没有模拟原始数据。"})
            try:
                source = _workbench_synthetic_source(PREFLIGHT_REPORT, _workbench_preflight(PREFLIGHT_REPORT))
            except FileNotFoundError:
                return respond(404, {"error": "当前工作区没有模拟原始数据。"})
            except (OSError, ValueError, RuntimeError):
                return respond(503, {"error": "模拟原始数据与登记记录不一致。"})
            return self._send(
                200, source, "text/csv; charset=utf-8",
                extra_headers={"Cache-Control": "no-store",
                               "Content-Disposition": 'attachment; filename="synthetic_pu_tensile.csv"'},
            )
        if artifact == "preflight":
            if PREFLIGHT_REPORT is None:
                return respond(200, {"configured": False, "ready": False, "message": "使用 --preflight-report 指定冻结预检报告。"})
            try:
                report = _workbench_preflight(PREFLIGHT_REPORT)
            except FileNotFoundError:
                return respond(200, {"configured": True, "ready": False, "message": "冻结预检报告尚待生成。"})
            except (OSError, ValueError, RuntimeError):
                return respond(503, {"error": "冻结预检报告读取失败。请检查文件及格式版本。"})
            result = {"configured": True, "ready": True, "report": report}
            if STAGE2 is not None:
                from workbench.core import WorkbenchError

                try:
                    result["acceptance"] = STAGE2.public_approval()
                except (WorkbenchError, OSError):
                    result["acceptance"] = None
            return respond(200, result)
        if WORKBENCH_PROJECT is None:
            if artifact != "comparison":
                return respond(404, {"error": "尚未配置工作台项目。"})
            return respond(200, {"configured": False, "ready": False, "message": "请使用 --workbench-project 指定项目目录。"})
        try:
            comparison = _workbench_comparison(WORKBENCH_PROJECT)
        except FileNotFoundError:
            if artifact != "comparison":
                return respond(404, {"error": "尚未生成项目对比数据。"})
            return respond(200, {"configured": True, "ready": False, "message": "项目的实验对比数据尚未生成。"})
        except (OSError, ValueError, RuntimeError):
            return respond(503, {"error": "项目对比数据暂不可读，或格式版本不受支持。"})
        reproduction = comparison.get("reproduction")
        checksum = reproduction.get("sha256") if isinstance(reproduction, dict) and reproduction.get("filename") == REPRODUCTION_FILE else None
        archive = None
        if isinstance(checksum, str) and len(checksum) == 64:
            try:
                archive = _workbench_artifact(WORKBENCH_PROJECT, REPRODUCTION_FILE)
            except (OSError, RuntimeError):
                pass
        if artifact == "comparison":
            return respond(200, {
                "configured": True,
                "ready": True,
                "comparison": comparison,
                "reproduction_available": archive is not None,
            })
        if archive is None:
            return respond(404, {"error": "复现包尚未生成。"})
        try:
            body = archive.read_bytes()
        except OSError:
            return respond(503, {"error": "复现包暂不可读。"})
        if hashlib.sha256(body).hexdigest() != checksum.lower():
            return respond(409, {"error": "复现包与登记的 SHA-256 不一致。"})
        if artifact == "source":
            try:
                return respond(200, _workbench_module_source(comparison, body, round_id))
            except FileNotFoundError:
                return respond(404, {"error": "本项目未登记可查看的算法源码。"})
            except (BadZipFile, OSError, RuntimeError, ValueError):
                return respond(409, {"error": "归档源码不可读，或与登记的模块 SHA-256 不一致。"})
        return self._send(200, body, "application/zip", {
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{REPRODUCTION_FILE}"',
        })

    def _drain_body(self) -> None:
        """排空未读取的请求体，避免拒绝方法时连接被重置（Windows 下表现为 WinError 10053）。"""
        try:
            remaining = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            remaining = 0
        remaining = min(max(remaining, 0), 1 << 20)
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 65536))
            if not chunk:
                break
            remaining -= len(chunk)

    def _reject(self, code: int, payload: dict, allow: str | None = None) -> None:
        self._drain_body()
        headers = {"Connection": "close"}
        if allow:
            headers["Allow"] = allow
        self.close_connection = True
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"), extra_headers=headers)

    def _send_stage2(self, operation: str, *, stage: int = 2) -> None:
        writing = operation != "catalog"
        self.close_connection = True

        def respond(code: int, body: dict) -> None:
            self._send(code, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                       extra_headers={"Cache-Control": "no-store", "Connection": "close"})

        if not self._local_origin(require_origin=writing):
            return respond(403, {"error": f"第 {stage} 阶段只接受本机同源页面的请求。"})
        if STAGE2 is None:
            return respond(405 if writing else 200, {
                "ready": False, "error": f"第 {stage} 阶段尚未为本机服务启用。",
            })
        from workbench.core import WorkbenchError

        try:
            if not writing:
                return respond(200, STAGE2.catalog())
            if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
                return respond(415, {"error": "请发送 JSON 请求。"})
            lengths = self.headers.get_all("Content-Length", [])
            length = int(lengths[0]) if len(lengths) == 1 else 0
            if not 0 < length <= STAGE2_BODY_LIMIT:
                return respond(413, {"error": "请求大小超出范围。"})
            self.connection.settimeout(10)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                return respond(400, {"error": "请求内容须为 JSON 对象。"})
            return respond(200, STAGE2.dispatch(operation, body))
        except WorkbenchError as exc:
            return respond(422, {"error": str(exc)})
        except (ValueError, UnicodeError, RecursionError):
            return respond(400, {"error": "请求数据无效。"})
        except TimeoutError:
            return respond(408, {"error": "读取请求超时。"})
        except (OSError, KeyError, TypeError):
            return respond(503, {"error": f"第 {stage} 阶段暂不可用。请检查本地运行环境。"})

    def do_POST(self):
        parsed = urlparse(self.path)
        prefix = STAGE2_ENDPOINT + "/"
        if parsed.path.startswith(prefix) and not parsed.params and not parsed.query:
            operation = parsed.path.removeprefix(prefix)
            if operation in STAGE2_ACTIONS:
                return self._send_stage2(operation)
        if parsed.path == STAGE3_ENDPOINT + "/branch" and not parsed.params and not parsed.query:
            return self._send_stage2("branch", stage=3)
        self._reject(405, {"ok": False, "error": "只读演示：POST /api/run 与 /api/action 未启用"}, allow="GET")

    def _not_implemented(self) -> None:
        self._reject(501, {"error": "not implemented"})

    do_PUT = _not_implemented
    do_PATCH = _not_implemented
    do_DELETE = _not_implemented
    do_OPTIONS = _not_implemented
    do_TRACE = _not_implemented
    do_HEAD = _not_implemented


def dump_all() -> None:
    """--dump：完整性预检通过后，打印全部案例的重建摘要。"""
    missing = [m["file"] for m in CASE_META if not (WORKSPACE / m["file"]).is_file()]
    if missing:
        raise SystemExit("发布内容不完整：缺少事件快照 " + ", ".join(missing))
    for m in CASE_META:
        events = merged_events(m["file"])
        data = reconstruct_case(events)
        best = []
        for r in data["rounds"]:
            for run in r["runs"]:
                mets = {k: v for k, v in run["metrics"].items() if not k.startswith("n_feature")}
                best.append((r["round_no"], run["name"], mets))
        print(f"[{m['title']}] events={data['events_count']} rounds={len(data['rounds'])}")
        for rno, name, mets in best:
            print(f"   R{rno} {name}: {mets}")


if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--dump" in argv:
        dump_all()
    else:
        port = 8000
        projects = []
        stage2_state = None
        index = 0
        while index < len(argv):
            item = argv[index]
            if item == "--project" and index + 1 < len(argv):
                projects.append(argv[index + 1])
                index += 2
            elif item.startswith("--project="):
                projects.append(item.split("=", 1)[1])
                index += 1
            elif item == "--workbench-project" and index + 1 < len(argv):
                WORKBENCH_PROJECT = Path(argv[index + 1]).resolve()
                index += 2
            elif item.startswith("--workbench-project=") and item.split("=", 1)[1]:
                WORKBENCH_PROJECT = Path(item.split("=", 1)[1]).resolve()
                index += 1
            elif item == "--preflight-report" and index + 1 < len(argv):
                PREFLIGHT_REPORT = Path(argv[index + 1]).resolve()
                index += 2
            elif item.startswith("--preflight-report=") and item.split("=", 1)[1]:
                PREFLIGHT_REPORT = Path(item.split("=", 1)[1]).resolve()
                index += 1
            elif item == "--stage2-state" and index + 1 < len(argv):
                stage2_state = Path(argv[index + 1]).resolve()
                index += 2
            elif item.startswith("--stage2-state=") and item.split("=", 1)[1]:
                stage2_state = Path(item.split("=", 1)[1]).resolve()
                index += 1
            elif item in ("--port", "-p") and index + 1 < len(argv):
                port = int(argv[index + 1])
                index += 2
            elif item.isdigit():
                port = int(item)
                index += 1
            elif item in ("-h", "--help"):
                print("用法: python frontend/server.py [端口] [--project <MMS 项目目录>]... [--workbench-project <工作台项目目录>] [--preflight-report <报告 JSON>] [--stage2-state <已验收报告的工作目录>]")
                raise SystemExit(0)
            else:
                raise SystemExit(f"未知参数：{item}")
        if not projects:
            env_projects = os.environ.get("WORKBENCH_PROJECT", "")
            projects = [part for part in env_projects.split(os.pathsep) if part.strip()]
        PROJECTS[:] = projects
        if stage2_state is not None:
            if PREFLIGHT_REPORT is None:
                raise SystemExit("--stage2-state 须与已验收的 --preflight-report 一起使用。")
            sys.path.insert(0, str(WORKSPACE))
            from workbench.core import WorkbenchError
            from workbench.stage2 import Stage2Workspace

            try:
                STAGE2 = Stage2Workspace(PREFLIGHT_REPORT, stage2_state)
            except WorkbenchError as exc:
                raise SystemExit(str(exc)) from exc
        print(f"工作台已启动：http://127.0.0.1:{port}", flush=True)
        if projects:
            print("MMS 项目视图：" + "；".join(Path(p).name for p in projects), flush=True)
        if WORKBENCH_PROJECT is not None:
            print(f"PU 黏度对比：http://127.0.0.1:{port}/viscosity", flush=True)
        if PREFLIGHT_REPORT is not None:
            print(f"PU 数据冻结预检：http://127.0.0.1:{port}/preflight", flush=True)
        if STAGE2 is not None:
            print(f"算法模块与冻结任务运行：http://127.0.0.1:{port}/stage2", flush=True)
            print(f"历史轮次分支与对比：http://127.0.0.1:{port}/stage3", flush=True)
        ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
