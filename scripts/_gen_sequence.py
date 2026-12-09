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

fig, ax = plt.subplots(figsize=(18, 13), dpi=150)
ax.set_xlim(0, 18)
ax.set_ylim(0, 13.6)
ax.axis("off")
ax.set_title("机器学习建模探索工作台 · 真实数据版运行过程（乳腺癌诊断，2 轮闭环）",
             fontsize=16, weight="bold", color="#1f3864", pad=18)

X = {"human": 3.0, "orch": 8.0, "harness": 13.2}
NAME = {"human": "人类研究员", "orch": "编排器 Orchestrator", "harness": "Harness 执行底座"}
COLOR_NAVY = "#1f3864"
COLOR_ARROW = "#3a6ea5"
COLOR_EVENT = "#8a8a8a"

# 参与者盒子
for k, x in X.items():
    ax.add_patch(FancyBboxPatch((x - 1.35, 11.9), 2.7, 0.72,
                                boxstyle="round,pad=0.02,rounding_size=0.08",
                                lw=1.2, ec=COLOR_NAVY, fc=COLOR_NAVY, zorder=4))
    ax.text(x, 12.26, NAME[k], ha="center", va="center", fontsize=10.5,
            color="white", weight="bold", zorder=5)
    ax.plot([x, x], [11.9, 0.6], color="#c3cbd8", lw=1.0, ls="--", zorder=1)

# 流程条目：(kind, ...)
# kind: msg(源, 目标, 标签, 事件) / self(所在线, 标签, 事件) / decision(文本, 类型)
flow = [
    ("msg",  "orch", "human",   "起草方案 C=0.001，请求审批", "plan.proposed"),
    ("msg",  "human", "orch",   "审批通过", "plan.approved"),
    ("msg",  "orch", "harness", "委派任务：训练并评估", "task.created"),
    ("self", "harness", "训练 LogisticRegression → val_auc=0.9826", "run.completed"),
    ("self", "harness", "可复现校验 → 重建一致", "run.reproducibility_verified"),
    ("msg",  "orch", "human",   "结论草案：val_auc=0.9826（< 0.99）", "finding.proposed"),
    ("msg",  "human", "orch",   "确认结论", "finding.confirmed"),
    ("decision", "决策：redirect —— 未达 0.99，下一轮调大 C", "redirect"),
    ("msg",  "orch", "human",   "起草方案 C=0.1，请求审批", "plan.proposed"),
    ("msg",  "human", "orch",   "审批通过", "plan.approved"),
    ("msg",  "orch", "harness", "委派任务：训练并评估", "task.created"),
    ("self", "harness", "训练 LogisticRegression → val_auc=0.9915", "run.completed"),
    ("self", "harness", "可复现校验 → 重建一致", "run.reproducibility_verified"),
    ("msg",  "orch", "human",   "结论草案：val_auc=0.9915（≥ 0.99）", "finding.proposed"),
    ("msg",  "human", "orch",   "确认结论", "finding.confirmed"),
    ("decision", "决策：stop —— 达到目标 0.99，探索结束", "stop"),
]

y_top, y_bottom = 10.8, 0.8
step = (y_top - y_bottom) / (len(flow) - 1)

# 两轮背景带
band1_top, band1_bot = 11.15, 5.8
band2_top, band2_bot = 5.55, 0.55
for (bt, bb, label, fc) in [
    (band1_top, band1_bot, "第 1 轮 · C=0.001", "#f2f7fd"),
    (band2_top, band2_bot, "第 2 轮 · C=0.1", "#f6fbf4"),
]:
    ax.add_patch(FancyBboxPatch((0.6, bb), 17.0, bt - bb,
                                boxstyle="round,pad=0.02,rounding_size=0.1",
                                lw=0, fc=fc, zorder=0))
    ax.text(0.85, bt - 0.35, label, fontsize=10.5, color=COLOR_NAVY, weight="bold",
            ha="left", va="center", zorder=6)

for i, item in enumerate(flow):
    y = y_top - i * step
    if item[0] == "msg":
        _, frm, to, label, event = item
        x1, x2 = X[frm], X[to]
        ax.annotate("", xy=(x2, y), xytext=(x1, y),
                    arrowprops=dict(arrowstyle="-|>", color=COLOR_ARROW, lw=1.3))
        ax.text((x1 + x2) / 2, y + 0.13, label, ha="center", va="bottom",
                fontsize=9, color="#1a1a1a", zorder=5)
        ax.text((x1 + x2) / 2, y - 0.13, event, ha="center", va="top",
                fontsize=7.5, color=COLOR_EVENT, zorder=5)
    elif item[0] == "self":
        _, lifeline, label, event = item
        x = X[lifeline]
        # 自循环小箭头
        ax.annotate("", xy=(x, y), xytext=(x + 0.9, y),
                    arrowprops=dict(arrowstyle="->", connectionstyle="arc3,rad=-0.4",
                                    color=COLOR_ARROW, lw=1.2))
        ax.text(x + 1.0, y + 0.10, label, ha="left", va="bottom",
                fontsize=9, color="#1a1a1a", zorder=5)
        ax.text(x + 1.0, y - 0.10, event, ha="left", va="top",
                fontsize=7.5, color=COLOR_EVENT, zorder=5)
    elif item[0] == "decision":
        _, text, kind = item
        fc = "#fde9c8" if kind == "redirect" else "#d9ecd9"
        ec = "#c77c1f" if kind == "redirect" else "#2e7d32"
        tc = "#8a5a12" if kind == "redirect" else "#1e5f28"
        ax.add_patch(FancyBboxPatch((3.4, y - 0.22), 9.4, 0.44,
                                    boxstyle="round,pad=0.02,rounding_size=0.1",
                                    lw=1.1, ec=ec, fc=fc, zorder=3))
        ax.text(8.1, y, text, ha="center", va="center", fontsize=9.5,
                color=tc, weight="bold", zorder=6)

ax.text(9, 0.28, "每一步向 events_sklearn.jsonl 追加一条不可变事件（共 18 条）；val_auc 为真实 ROC-AUC，seed=42",
        ha="center", va="center", fontsize=9.5, color="#666666")

out = ASSETS / "机器学习建模探索工作台-运行过程.png"
fig.savefig(out, bbox_inches="tight", facecolor="white")
print("saved")
