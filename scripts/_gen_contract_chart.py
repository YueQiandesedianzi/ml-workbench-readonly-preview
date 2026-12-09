# -*- coding: utf-8 -*-
"""生成契约模式对照图：同一信贷案例在「默认随机分层」与「冻结合同分组留出」下的指标轨迹。

数据来源：
  · 默认口径：直接读取 events_credit.jsonl 的 run.completed 事件（权威留档）；
  · 合同口径：2026-11-13 契约模式实测值，记录在 docs/测试报告.md 第 9 节。

用法：python scripts/_gen_contract_chart.py
输出：docs/assets/机器学习建模探索工作台-契约模式对照图.png（覆盖同名文件）
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
OUTPUT = ASSETS / "机器学习建模探索工作台-契约模式对照图.png"

# 契约模式（--contract）四轮 PR-AUC：2026-11-13 实测，见测试报告第 9 节。
CONTRACT_SERIES = (0.2025, 0.2143, 0.5279, 0.2003)
ROUND_LABELS = ("R1 基线", "R2 类别平衡", "R3 全量目标编码", "R4 折内目标编码")

CJK_FONTS = ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei")
WHITE = "#ffffff"
INK = "#193130"
INK_2 = "#334b49"
MUTED = "#6a7d79"
LINE = "#dfe8e5"
BRAND = "#177a73"
BASELINE = "#3a6ea5"
DANGER = "#b5524d"


def default_series() -> list[float]:
    """从留档事件中读出默认口径的四轮 PR-AUC。"""
    path = ROOT / "events_credit.jsonl"
    values = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("type") == "run.completed":
            values.append(float(event["payload"]["metrics"]["pr_auc"]))
    if len(values) != len(ROUND_LABELS):
        raise SystemExit(f"events_credit.jsonl 的 run.completed 数量为 {len(values)}，与绘图预期不符。")
    return values


def main() -> None:
    default = default_series()
    try:
        import matplotlib
        matplotlib.use("Agg", force=True)
        from matplotlib import font_manager
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise SystemExit("生成图片需要 dev 依赖：python -m pip install -r requirements-dev.txt") from exc

    windows_root = os.environ.get("WINDIR")
    if windows_root:
        for filename in ("msyh.ttc", "simhei.ttf"):
            font_path = Path(windows_root, "Fonts", filename)
            if font_path.is_file():
                font_manager.fontManager.addfont(font_path)
    selected = None
    for family in CJK_FONTS:
        try:
            found = font_manager.findfont(font_manager.FontProperties(family=family), fallback_to_default=False)
        except ValueError:
            continue
        if Path(found).is_file():
            selected = family
            break
    if selected is None:
        raise SystemExit("未找到中文字体，拒绝生成可能缺字的 PNG。")

    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = [selected, *[n for n in CJK_FONTS if n != selected], "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    dpi = 160
    width, height = 1800, 900
    fig = plt.figure(figsize=(width / dpi, height / dpi), dpi=dpi, facecolor=WHITE)
    ax = fig.add_axes([0.075, 0.19, 0.88, 0.66])
    ax.set_facecolor(WHITE)

    positions = range(len(ROUND_LABELS))
    bar_width = 0.34
    left = [p - bar_width / 2 - 0.015 for p in positions]
    right = [p + bar_width / 2 + 0.015 for p in positions]

    ax.bar(left, default, width=bar_width, color=BASELINE, alpha=0.85,
           label="默认口径：随机分层划分（留档快照）", zorder=3)
    bars = ax.bar(right, CONTRACT_SERIES, width=bar_width, color=BRAND,
                  label="冻结合同：按 segment_id 分组留出", zorder=3)
    bars[2].set_color(DANGER)

    for x, value in zip(left, default):
        ax.text(x, value + 0.012, f"{value:.4f}", ha="center", va="bottom", fontsize=11, color=BASELINE)
    for index, (x, value) in enumerate(zip(right, CONTRACT_SERIES)):
        color = DANGER if index == 2 else BRAND
        ax.text(x, value + 0.012, f"{value:.4f}", ha="center", va="bottom", fontsize=11,
                color=color, fontweight="bold")

    # 只留一个短标记指向泄漏轮次，长解释移到图外脚注，避免压住数值标签与图例。
    ax.text(right[2], CONTRACT_SERIES[2] + 0.075, "泄漏候选", ha="center", va="bottom",
            fontsize=10.5, color=DANGER, fontweight="bold")
    ax.annotate("", xy=(right[2], CONTRACT_SERIES[2] + 0.014),
                xytext=(right[2], CONTRACT_SERIES[2] + 0.066),
                arrowprops=dict(arrowstyle="->", color=DANGER, lw=1.5))

    ax.set_xticks(list(positions))
    ax.set_xticklabels(ROUND_LABELS, fontsize=12, color=INK_2)
    ax.set_ylabel("PR-AUC", fontsize=12, color=INK_2)
    ax.set_ylim(0, 0.70)
    ax.set_title("信贷案例：同一切分任务下两种口径的 PR-AUC 轨迹", fontsize=14.5,
                 color=INK, weight="bold", pad=16)
    ax.tick_params(axis="y", colors=MUTED, labelsize=10)
    ax.grid(axis="y", color=LINE, linewidth=0.9, zorder=0)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(LINE)
    ax.legend(loc="upper left", frameon=False, fontsize=11.5, labelcolor=INK_2)

    fig.text(0.075, 0.105,
             "R3 两种口径都异常升高：全量目标编码把评估集标签编进特征；"
             "契约模式下分组键跨 outer_role 时，原型直接拒绝运行。",
             fontsize=11, color=INK_2)
    fig.text(0.075, 0.068,
             "数据：events_credit.jsonl（默认口径）与 docs/测试报告.md 第 9 节契约模式实测值；"
             "合成数据，不含真实客户信息。",
             fontsize=10.5, color=MUTED)
    fig.text(0.075, 0.038, "由 scripts/_gen_contract_chart.py 生成，可重复；数字以实测为准，不手工调整。",
             fontsize=10, color=MUTED)

    ASSETS.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT, dpi=dpi, facecolor=WHITE)
    plt.close(fig)
    print(f"已生成 {OUTPUT.relative_to(ROOT)}（字体 {selected}，{width}×{height}）")


if __name__ == "__main__":
    main()
