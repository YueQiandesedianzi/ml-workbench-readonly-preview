# -*- coding: utf-8 -*-
"""核实 DSH 宿主侧只读插件：插件是否加载、路由是否可用、访问控制是否生效。

前置：
    python -m pip install -e <无关>        # 不需要
    plugin_manager install_bundle <仓库>/plugins/deepseek-workbench   # 通过宿主插件管理安装

用法：
    python scripts/_check_dsh_host.py            # 未安装时跳过（退出码 0）
    python scripts/_check_dsh_host.py --require  # 未安装时视为失败（退出码 1）

只读取数据，不写任何文件；不启动服务，不修改 profile。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

ROUTE = "/_dsh/ml-workbench/cases"
ROUTE_PROJECTS = "/_dsh/ml-workbench/projects"
EXPECTED = {
    "events.jsonl": (3, 27),
    "events_sklearn.jsonl": (2, 18),
    "events_features.jsonl": (3, 27),
    "events_credit.jsonl": (4, 36),
    "events_meta.jsonl": (2, 42),
    "events_ensemble.jsonl": (3, 42),
}


def request(base: str, path: str, host: str | None = None, require: bool = False) -> tuple[int, object]:
    req = urllib.request.Request(base + path)
    if host:
        req.add_header("Host", host)
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            raw = response.read().decode("utf-8")
            try:
                return response.status, json.loads(raw)
            except ValueError:
                return response.status, raw[:200]
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw[:200]
    except urllib.error.URLError as exc:
        if require:
            raise SystemExit(f"无法连接宿主 Web 服务：{exc}") from exc
        print(f"跳过：宿主 Web 服务不可达（{exc}）")
        raise SystemExit(0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--require", action="store_true", help="插件未加载时以非零码退出")
    parser.add_argument("--url", default=os.environ.get("DSH_WEB_URL", ""), help="默认取 DSH_WEB_URL")
    args = parser.parse_args()
    if not args.url:
        raise SystemExit("缺少宿主地址：请设置 DSH_WEB_URL 或用 --url 指定")

    failures: list[str] = []

    def check(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    status, payload = request(args.url, ROUTE, require=args.require)
    if status == 404:
        note = "插件未加载（路由 404）：请先用插件管理安装 plugins/deepseek-workbench"
        if args.require:
            print("失败：" + note)
            return 1
        print("跳过：" + note)
        return 0

    check(status == 200, f"GET {ROUTE} 期望 200，实际 {status}")
    if not isinstance(payload, dict):
        print("失败：响应不是 JSON 对象：" + str(payload)[:200])
        return 1
    check(payload.get("ok") is True, "响应缺少 ok=true")
    cases = payload.get("cases") or []
    check(len(cases) == 6, f"期望 6 个案例，实际 {len(cases)}")
    by_file = {item.get("file"): item for item in cases if isinstance(item, dict)}
    for name, (rounds, events) in EXPECTED.items():
        item = by_file.get(name)
        check(item is not None, f"缺少案例 {name}")
        if item:
            check(item.get("rounds") == rounds, f"{name} 轮次期望 {rounds}，实际 {item.get('rounds')}")
            check(item.get("events_count") == events, f"{name} 事件数期望 {events}，实际 {item.get('events_count')}")
            check(item.get("exists") is True, f"{name} 标记为不存在")
    totals = sum(item.get("events_count", 0) for item in cases if isinstance(item, dict))
    check(totals == 192, f"事件总数期望 192，实际 {totals}")

    status_case, payload_case = request(args.url, ROUTE + "?case=events_credit.jsonl")
    check(status_case == 200, f"单品案例期望 200，实际 {status_case}")
    if isinstance(payload_case, dict):
        case = payload_case.get("case") or {}
        check(bool(case), "单品案例响应为空")
        check(len(case.get("rounds") or []) == 4, "信贷案例轮次期望 4")
        check(case.get("events_count") == 36, f"信贷案例事件数期望 36，实际 {case.get('events_count')}")
        check(len(case.get("event_stream") or []) == 36, "信贷案例事件流长度期望 36")
        check(case.get("file") == "events_credit.jsonl", "单品案例返回了错误的案例文件")

    status_unknown, _ = request(args.url, ROUTE + "?case=not-a-case.jsonl")
    check(status_unknown == 503, f"未知案例期望 503，实际 {status_unknown}")
    status_param, _ = request(args.url, ROUTE + "?other=1")
    check(status_param == 400, f"非法参数期望 400，实际 {status_param}")
    status_host, _ = request(args.url, ROUTE, host="evil.example.com")
    check(status_host == 403, f"非本地 Host 期望 403，实际 {status_host}")

    # 第二条只读资源：v0.2（M1）项目/运行汇总
    status_projects, payload_projects = request(args.url, ROUTE_PROJECTS)
    check(status_projects == 200, f"GET {ROUTE_PROJECTS} 期望 200，实际 {status_projects}")
    if isinstance(payload_projects, dict):
        check(payload_projects.get("ok") is True, "项目汇总缺少 ok=true")
        check(payload_projects.get("readOnly") is True, "项目汇总必须声明 readOnly=true")
        check(isinstance(payload_projects.get("projects"), list), "项目汇总缺少 projects 列表")
        check(payload_projects.get("projectCount") == len(payload_projects.get("projects") or []),
              "projectCount 与列表长度不一致")
        for project in payload_projects.get("projects") or []:
            check(isinstance(project.get("project_id"), str), "项目缺少 project_id")
            for run in project.get("runs") or []:
                check("verified" in run and "fold_mean" in run, f"{run.get('run_id')} 缺少复算或指标字段")
            for protocol in project.get("protocols") or []:
                check(protocol.get("protocol_id") is not None, "协议条目缺少 protocol_id（榜单文件可能被误当成协议）")
    status_query, _ = request(args.url, ROUTE_PROJECTS + "?x=1")
    check(status_query == 400, f"项目汇总非法参数期望 400，实际 {status_query}")
    status_projects_host, _ = request(args.url, ROUTE_PROJECTS, host="evil.example.com")
    check(status_projects_host == 403, f"项目汇总非本地 Host 期望 403，实际 {status_projects_host}")

    print(f"宿主 {args.url}{ROUTE}")
    for item in cases:
        if isinstance(item, dict):
            best = item.get("best") or {}
            print(f"  {item['file']:<24} rounds={item['rounds']:<3} events={item['events_count']:<4} "
                  f"best={best.get('key')}={best.get('value')}")
    print(f"  单品案例={status_case} 未知案例={status_unknown} 非法参数={status_param} 非法 Host={status_host}")
    if isinstance(payload_projects, dict):
        print(f"  {ROUTE_PROJECTS}: 项目 {payload_projects.get('projectCount')} 个，"
              f"根目录 {payload_projects.get('projectsRoot')}（存在={payload_projects.get('exists')}）；"
              f"查询参数={status_query} 非法 Host={status_projects_host}")
    if failures:
        print("宿主核实未通过：")
        for item in failures:
            print("  · " + item)
        return 1
    print("宿主核实通过：插件已加载，六案例与访问控制均符合契约。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
