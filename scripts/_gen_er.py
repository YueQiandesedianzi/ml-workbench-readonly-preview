# -*- coding: utf-8 -*-
import os
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "docs" / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyBboxPatch

windows_root = os.environ.get("WINDIR")
yahei_font = Path(windows_root, "Fonts", "msyh.ttc") if windows_root else None
if yahei_font and yahei_font.is_file():
    font_manager.fontManager.addfont(yahei_font)
    plt.rcParams["font.family"] = "Microsoft YaHei"
else:
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

fig, ax = plt.subplots(figsize=(18, 11), dpi=150)
ax.set_xlim(0, 18)
ax.set_ylim(0, 11)
ax.axis("off")
ax.set_title("机器学习建模探索工作台 · 对象关系图（ER）",
             fontsize=17, weight="bold", color="#1f3864", pad=20)

W, H = 4.3, 2.15
entities = [
    ("Study",    "研究课题 Study",       ["id", "goal 研究目标", "constraints 约束", "success_criteria"], 9.0, 9.8),
    ("Plan",     "研究方案 Plan",        ["id · round_no · version", "hypotheses[]", "experiment_specs[]", "status"], 4.0, 7.1),
    ("Round",    "轮次 Round",           ["id · study_id", "round_no · plan_id", "next_plan_id", "summary"], 14.6, 7.1),
    ("Task",     "任务 Task",            ["id · plan_id", "type", "assigned_agent_id", "status"], 2.6, 4.7),
    ("Agent",    "智能体 Agent",         ["id · type", "tool_permissions[]", "task_queue[]", "status"], 2.6, 2.3),
    ("Run",      "实验 Run",             ["id · plan_id · task_id", "code_commit · env_hash", "data_hash · seed", "metrics · status"], 10.8, 4.7),
    ("Finding",  "分析结果 Finding",     ["id · plan_id", "type · claim", "run_ids[] 证据", "confidence · status"], 6.2, 2.3),
    ("Decision", "决策 Decision",        ["id · plan_id", "actor · action", "reason", "authority"], 12.4, 2.3),
]
pos = {e[0]: (e[3], e[4]) for e in entities}

for key, title, fields, cx, cy in entities:
    x, y = cx - W/2, cy - H/2
    ax.add_patch(FancyBboxPatch((x, y), W, H,
                                boxstyle="round,pad=0.03,rounding_size=0.12",
                                lw=1.5, ec="#1f3864", fc="#eef4fb", zorder=3))
    ax.text(cx, y + H - 0.34, title, ha="center", va="center",
            fontsize=11.5, color="#1f3864", weight="bold", zorder=4)
    ax.plot([x + 0.15, x + W - 0.15], [y + H - 0.66, y + H - 0.66],
            color="#b9c8de", lw=1.0, zorder=4)
    ty = y + H - 0.84
    for f in fields:
        ax.text(x + 0.18, ty, f, ha="left", va="center",
                fontsize=9.5, color="#222222", zorder=4)
        ty -= 0.35

# (from, to, 关系名, from基数, to基数, 虚线)
edges = [
    ("Study", "Plan",     "包含", "1", "N", False),
    ("Study", "Round",    "包含", "1", "N", False),
    ("Round", "Plan",     "对应", "1", "1", True),
    ("Plan",  "Task",     "分解", "1", "N", False),
    ("Task",  "Agent",    "指派", "N", "1", False),
    ("Plan",  "Run",      "发起", "1", "N", False),
    ("Task",  "Run",      "产出", "1", "N", False),
    ("Run",   "Finding",  "证据", "N", "M", False),
    ("Finding", "Decision", "证据", "N", "M", False),
]

def boundary_frac(a, b):
    axc, ayc = pos[a]
    bxc, byc = pos[b]
    dx, dy = bxc - axc, byc - ayc
    tx = (W/2) / abs(dx) if dx else 1e9
    ty = (H/2) / abs(dy) if dy else 1e9
    return min(tx, ty)

for a, b, label, cf, ct, dashed in edges:
    axc, ayc = pos[a]
    bxc, byc = pos[b]
    dx, dy = bxc - axc, byc - ayc
    t = boundary_frac(a, b)
    sx, sy = axc + t*dx, ayc + t*dy
    ex, ey = bxc - t*dx, byc - t*dy
    ls = "--" if dashed else "-"
    ax.plot([sx, ex], [sy, ey], color="#3a6ea5", lw=1.4, ls=ls, zorder=1)

    # 基数标签只占自由线段靠端点的四分之一，关系名移到连线的垂线方向，
    # 避免短连线（如 Plan→Task、Task→Agent）上三个标签互相压字。
    free = max(0.0, 0.5 - t)
    step = 0.25 * free
    length = max(1e-6, (dx ** 2 + dy ** 2) ** 0.5)
    px, py = -dy / length, dx / length
    side = 0.30 if label in {"包含", "分解", "发起"} else -0.30
    ax.text(axc + (t + step)*dx, ayc + (t + step)*dy, cf,
            fontsize=10, color="#1f3864", weight="bold",
            ha="center", va="center", zorder=5,
            bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.92))
    ax.text(bxc - (t + step)*dx, byc - (t + step)*dy, ct,
            fontsize=10, color="#1f3864", weight="bold",
            ha="center", va="center", zorder=5,
            bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.92))
    ax.text(axc + 0.5*dx + side*px, ayc + 0.5*dy + side*py, label,
            fontsize=9.5, color="#555555",
            ha="center", va="center", zorder=5,
            bbox=dict(boxstyle="round,pad=0.22", fc="#ffffff", ec="#c9d7ea", lw=0.8))

ax.text(9, 0.38, "实线：归属 / 引用关系　　虚线：轮次对应　　连线两端标注基数（1 / N / M）",
        ha="center", va="center", fontsize=10.5, color="#555555")
ax.text(9, 0.02, "轮次 Round 通过 round_no 汇总本轮的 Task / Finding / Decision（图中省略以保持清晰）",
        ha="center", va="center", fontsize=9, color="#8a8a8a")

out = ASSETS / "机器学习建模探索工作台-对象关系图.png"
fig.savefig(out, bbox_inches="tight", facecolor="white")
print("saved")
