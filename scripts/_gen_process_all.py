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

DEC_COLOR = {
    "redirect": ("#fde9c8", "#c77c1f", "#8a5a12"),
    "stop": ("#d9ecd9", "#2e7d32", "#1e5f28"),
    "anomaly": ("#f8d7da", "#c0392b", "#7b241c"),
}
NAVY = "#1f3864"


def draw_process(title, rounds, out):
    # 计算高度
    rows = sum(1 + len(r["entries"]) for r in rounds)
    H = 1.9 + len(rounds) * 1.15 + rows * 0.46
    fig, ax = plt.subplots(figsize=(12, H), dpi=140)
    ax.set_xlim(0, 12)
    ax.set_ylim(0, H)
    ax.axis("off")
    ax.set_title(title, fontsize=15, weight="bold", color=NAVY, pad=14)

    y = H - 0.85
    n = len(rounds)
    for i, r in enumerate(rounds):
        entries = r["entries"]
        n_entries = len(entries)
        card_h = 0.72 + n_entries * 0.46
        top = y
        bot = y - card_h
        ax.add_patch(FancyBboxPatch((0.8, bot), 10.4, card_h,
                                    boxstyle="round,pad=0.03,rounding_size=0.10",
                                    lw=1.3, ec=NAVY, fc="#eef4fb", zorder=2))
        # 轮次标签
        ax.text(1.05, top - 0.30, r["label"], fontsize=11, color=NAVY, weight="bold",
                ha="left", va="center", zorder=3)
        # 条目
        ey = top - 0.66
        for name, val in entries:
            ax.text(1.25, ey, f"· {name}", fontsize=9.5, color="#222", ha="left", va="center", zorder=3)
            ax.text(8.6, ey, val, fontsize=9.5, color="#111", ha="left", va="center", zorder=3)
            ey -= 0.46
        # 决策芯片
        dec_text, dec_kind = r["decision"]
        bg, ec, tc = DEC_COLOR[dec_kind]
        ax.add_patch(FancyBboxPatch((8.5, bot + 0.08), 2.5, 0.34,
                                    boxstyle="round,pad=0.02,rounding_size=0.08",
                                    lw=0.9, ec=ec, fc=bg, zorder=3))
        ax.text(9.75, bot + 0.25, dec_text, fontsize=8.5, color=tc, weight="bold",
                ha="center", va="center", zorder=4)
        # 轮次间箭头
        if i < n - 1:
            ax.annotate("", xy=(6.0, bot - 0.62), xytext=(6.0, bot - 0.28),
                        arrowprops=dict(arrowstyle="-|>", color=NAVY, lw=1.6))
        y = bot - 0.80

    fig.savefig(out, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("saved", out)


CASES = [
    ("案例 1 · 乳腺癌诊断（超参搜索，真实数据）", [
        {"label": "第 1 轮 · 基线 C=0.001", "entries": [("LogisticRegression", "val_auc 0.9826")],
         "decision": ("redirect · 未达 0.99", "redirect")},
        {"label": "第 2 轮 · 调大 C=0.1", "entries": [("LogisticRegression", "val_auc 0.9915")],
         "decision": ("stop · 达标", "stop")},
    ]),
    ("案例 2 · 特征构建 + 特征选择（合成交互基准）", [
        {"label": "第 1 轮 · 基线：原始 52 特征 + 线性", "entries": [("线性模型", "AUC 0.6057 · 52 维")],
         "decision": ("redirect", "redirect")},
        {"label": "第 2 轮 · 多项式(度2) + 全量特征", "entries": [("线性模型", "AUC 0.7441 · 1430 维")],
         "decision": ("redirect", "redirect")},
        {"label": "第 3 轮 · 多项式(度2) + 互信息 k=50", "entries": [("线性模型", "AUC 0.8854 · 50 维")],
         "decision": ("stop · 达标", "stop")},
    ]),
    ("案例 3 · 信贷违约（不平衡+缺失+高基数+泄漏）", [
        {"label": "第 1 轮 · OneHot + 逻辑回归", "entries": [("PR-AUC 0.1735 · ROC 0.7142", "21 维")],
         "decision": ("redirect", "redirect")},
        {"label": "第 2 轮 · 类别平衡 + 特征构建", "entries": [("PR-AUC 0.1765 · ROC 0.7137", "25 维")],
         "decision": ("redirect", "redirect")},
        {"label": "第 3 轮 · 目标编码（全量标签，泄漏）", "entries": [("PR-AUC 0.5302 · ROC 0.9316", "14 维")],
         "decision": ("anomaly · 疑似泄漏", "anomaly")},
        {"label": "第 4 轮 · OOF 目标编码 + 互信息选择", "entries": [("PR-AUC 0.1667 · ROC 0.7171", "10 维")],
         "decision": ("stop · 达最大轮次", "stop")},
    ]),
    ("案例 4 · 方案推荐 + 多方案试错（非线性分类）", [
        {"label": "第 1 轮 · 批量探索 5 方案", "entries": [
            ("线性", "0.656"), ("线性+L2", "0.656"), ("随机森林", "0.764"),
            ("梯度提升", "0.769"), ("线性+多项式2", "0.784 ★")],
         "decision": ("redirect · 精修", "redirect")},
        {"label": "第 2 轮 · 裁剪 linear，精修 feateng/boost", "entries": [
            ("poly2·选30", "0.780"), ("poly2·选120", "0.785 ★"), ("GBM·浅", "0.743"),
            ("GBM·深", "0.769"), ("GBM·低学习率", "0.747")],
         "decision": ("stop · 收敛", "stop")},
    ]),
    ("案例 5 · 交叉验证 + 集成融合（非线性分类）", [
        {"label": "第 1 轮 · 批量探索 5 方案（3 折 CV）", "entries": [
            ("线性", "0.640±0.009"), ("线性+多项式2", "0.778±0.005"), ("随机森林", "0.751±0.007"),
            ("梯度提升", "0.755±0.016"), ("梯度提升+多项式2", "0.801±0.011 ★")],
         "decision": ("redirect · 精修", "redirect")},
        {"label": "第 2 轮 · 裁剪 linear/tree，精修 boostfe/feateng", "entries": [
            ("GBM+poly2·选30", "0.801±0.010 ★"), ("线性+poly2·选120", "0.782±0.009"),
            ("线性+poly2·选30", "0.782±0.006")],
         "decision": ("redirect · 集成", "redirect")},
        {"label": "第 3 轮 · 集成融合（前三家族 OOF 平均）", "entries": [("集成模型", "AUC 0.7979")],
         "decision": ("stop · 结束", "stop")},
    ]),
]

for i, (title, rounds) in enumerate(CASES, 1):
    # 文件名不含空格，便于在 README / HTML 中直接作为图片路径引用。
    name = title.split('·')[1].split('（')[0].strip().replace(" ", "")
    out = ASSETS / f"案例{i}过程-{name}.png"
    draw_process(title, rounds, out)
