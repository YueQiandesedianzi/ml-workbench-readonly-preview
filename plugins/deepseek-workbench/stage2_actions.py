"""Call the existing frozen workspace from the authenticated local DSH API."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--preflight", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--operation", required=True, choices=("catalog", "drafts", "validate", "confirm", "run"))
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve()))
    from workbench.core import WorkbenchError
    from workbench.stage2 import Stage2Workspace

    try:
        workspace = Stage2Workspace(args.preflight, args.state, initialize=False)
        if args.operation == "catalog":
            result = workspace.catalog()
        else:
            body = json.load(sys.stdin)
            if not isinstance(body, dict):
                raise WorkbenchError("请求必须为 JSON 对象。")
            result = workspace.dispatch(args.operation, body)
        response = {"status": 200, "body": result}
    except (WorkbenchError, ValueError) as error:
        response = {"status": 400, "body": {"error": str(error)}}
    except OSError:
        response = {"status": 503, "body": {"error": "本地模块工作区无法读取或写入。"}}
    print(json.dumps({"ok": True, **response}, ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
