# -*- coding: utf-8 -*-
"""生成当前交付与 SuperAgent 目标架构图。

仅重新生成 SVG 时使用标准库：
    python scripts/_gen_architecture.py --svg-only

同时生成 PNG 需要 requirements-dev.txt 中已有的 Matplotlib：
    python scripts/_gen_architecture.py

只校验已有交付文件（不会重写）：
    python scripts/_gen_architecture.py --check

SVG/PNG 共用同一套图元与坐标。PNG 渲染使用 Agg，并优先选择已安装的
中文字体；找不到中文字体时会明确失败，避免静默输出方框字。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import struct
import unicodedata
import warnings
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
SNAPSHOT = "v0.1.0-readonly-preview"
CURRENT_STEM = "机器学习建模探索工作台-当前交付架构图"
TARGET_STEM = "机器学习建模探索工作台-SuperAgent架构图"

FONT_STACK = (
    "Microsoft YaHei, PingFang SC, Noto Sans CJK SC, Source Han Sans SC, "
    "WenQuanYi Micro Hei, SimHei, Arial Unicode MS, DejaVu Sans, sans-serif"
)
CJK_FONTS = (
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "WenQuanYi Micro Hei",
    "SimHei",
    "Microsoft JhengHei",
    "Hiragino Sans GB",
    "Noto Sans CJK JP",
    "Arial Unicode MS",
)

# 与 frontend/server.py CASE_META、tests/test_release.py CASES 保持一致。
CASE_SPECS = (
    ("最小原型 · 合成指标", "workbench_prototype.py", "events.jsonl", 27, 3),
    ("乳腺癌诊断 · 调参", "workbench_prototype_sklearn.py", "events_sklearn.jsonl", 18, 2),
    ("特征构建 + 特征选择", "workbench_prototype_features.py", "events_features.jsonl", 27, 3),
    ("信贷违约 · 泄漏检测", "workbench_prototype_credit.py", "events_credit.jsonl", 36, 4),
    ("方案推荐 · 多方案试错", "workbench_prototype_meta.py", "events_meta.jsonl", 42, 2),
    ("交叉验证 · 集成融合", "workbench_prototype_ensemble.py", "events_ensemble.jsonl", 42, 3),
)

INK = "#172B4D"
MUTED = "#53657D"
BLUE = "#2563EB"
BLUE_DARK = "#1746A2"
BLUE_PALE = "#EFF6FF"
TEAL = "#0F766E"
TEAL_PALE = "#ECFDF5"
AMBER = "#B45309"
AMBER_PALE = "#FFF7E8"
VIOLET = "#7C3AED"
VIOLET_PALE = "#F5F3FF"
RED = "#B42318"
RED_PALE = "#FFF1F0"
BORDER = "#B9C8DB"
LIGHT = "#F7F9FC"
WHITE = "#FFFFFF"


def event_counts() -> list[int]:
    """读取实际快照，防止图中数量与发布数据漂移。"""
    counts: list[int] = []
    for _title, _script, filename, expected, _rounds in CASE_SPECS:
        path = ROOT / filename
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(rows) != expected:
            raise ValueError(f"{filename} 实际为 {len(rows)} 条，预期 {expected} 条")
        for event in rows:
            if not {"ts", "type", "payload"} <= set(event):
                raise ValueError(f"{filename} 含缺少 ts/type/payload 的事件")
        counts.append(len(rows))
    if sum(counts) != 192:
        raise ValueError(f"六份快照总计 {sum(counts)} 条，预期 192 条")
    return counts


def text_width(value: str, size: float, weight: int | str = 400) -> float:
    """保守估算文本宽度，用于布局自检，不依赖 GUI 或第三方库。"""
    units = 0.0
    for char in value:
        if char == "\t":
            units += 2.4
        elif char.isspace():
            units += 0.34
        elif unicodedata.east_asian_width(char) in {"W", "F"}:
            units += 1.0
        elif char in "iljI.,:;|'`!":
            units += 0.32
        elif char in "mwMW@#%&":
            units += 0.82
        else:
            units += 0.64
    if str(weight) in {"600", "700", "bold"}:
        units *= 1.035
    # 额外 5% 覆盖箭头、比例字体和不同 SVG 查看器的实际字宽差异。
    return units * size * 1.05


def boxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return min(ax + aw, bx + bw) - max(ax, bx) > 0.5 and min(ay + ah, by + bh) - max(ay, by) > 0.5


class Diagram:
    """记录有限的矢量图元，再分别输出 SVG 和 Matplotlib PNG。"""

    def __init__(self, width: int, height: int, title: str, description: str):
        self.width = width
        self.height = height
        self.title = title
        self.description = description
        self.items: list[dict] = []
        self.text_boxes: list[tuple[str, tuple[float, float, float, float]]] = []
        self.node_boxes: list[tuple[str, tuple[float, float, float, float]]] = []
        self.rect(0, 0, width, height, fill=WHITE, stroke="none", radius=0)

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        fill: str = WHITE,
        stroke: str = BORDER,
        line_width: float = 1.4,
        radius: float = 12,
        dashed: bool = False,
        node_id: str | None = None,
    ) -> None:
        if w < 0 or h < 0:
            raise ValueError("矩形尺寸不能为负")
        item = dict(kind="rect", x=x, y=y, w=w, h=h, fill=fill, stroke=stroke,
                    line_width=line_width, radius=radius, dashed=dashed)
        self.items.append(item)
        if node_id:
            self.node_boxes.append((node_id, (x, y, w, h)))

    def line(
        self,
        points: list[tuple[float, float]],
        *,
        color: str = BLUE,
        line_width: float = 1.8,
        dashed: bool = False,
        arrow: bool = False,
        arrow_size: float = 9,
    ) -> None:
        if len(points) < 2:
            raise ValueError("连线至少需要两个点")
        self.items.append(dict(kind="line", points=points, color=color, line_width=line_width,
                               dashed=dashed, arrow=False, arrow_size=arrow_size))
        if arrow:
            (x0, y0), (x1, y1) = points[-2], points[-1]
            length = math.hypot(x1 - x0, y1 - y0)
            if length == 0:
                raise ValueError("箭头末段长度不能为零")
            ux, uy = (x1 - x0) / length, (y1 - y0) / length
            bx, by = x1 - ux * arrow_size, y1 - uy * arrow_size
            px, py = -uy * arrow_size * 0.43, ux * arrow_size * 0.43
            polygon = [(x1, y1), (bx + px, by + py), (bx - px, by - py)]
            self.items.append(dict(kind="polygon", points=polygon, fill=color, stroke="none", line_width=0))

    def dot(self, x: float, y: float, *, radius: float = 3.5, fill: str = BLUE) -> None:
        self.items.append(dict(kind="dot", x=x, y=y, radius=radius, fill=fill))

    def text(
        self,
        x: float,
        y: float,
        value: str | list[str] | tuple[str, ...],
        *,
        size: float = 16,
        color: str = INK,
        anchor: str = "start",
        weight: int | str = 400,
        max_width: float | None = None,
        line_height: float = 1.30,
        check_overlap: bool = True,
    ) -> None:
        lines = [value] if isinstance(value, str) else list(value)
        if not lines or any(not isinstance(line, str) for line in lines):
            raise ValueError("文本不能为空")
        if anchor not in {"start", "middle", "end"}:
            raise ValueError(f"未知文本锚点：{anchor}")
        widths = [text_width(line, size, weight) for line in lines]
        if max_width is not None and max(widths) > max_width:
            raise ValueError(f"文本估算超宽：{value!r}，{max(widths):.1f}>{max_width:.1f}px")
        self.items.append(dict(kind="text", x=x, y=y, lines=lines, size=size, color=color,
                               anchor=anchor, weight=weight, line_height=line_height))
        if check_overlap:
            widest = max(widths)
            left = x if anchor == "start" else x - widest if anchor == "end" else x - widest / 2
            block_height = size * 1.06 + (len(lines) - 1) * size * line_height
            self.text_boxes.append((str(value), (left, y - block_height / 2, widest, block_height)))

    def label(
        self,
        x: float,
        y: float,
        value: str,
        *,
        size: float = 12.5,
        color: str = MUTED,
        fill: str = WHITE,
        stroke: str = "none",
        pad_x: float = 8,
    ) -> None:
        width = text_width(value, size) + 2 * pad_x
        height = size + 10
        self.rect(x - width / 2, y - height / 2, width, height, fill=fill, stroke=stroke,
                  line_width=0.8, radius=5)
        self.text(x, y, value, size=size, color=color, anchor="middle")

    def group(self, x: float, y: float, w: float, h: float, title: str, subtitle: str,
              *, accent: str = BLUE, fill: str = LIGHT, dashed: bool = False) -> None:
        self.rect(x, y, w, h, fill=fill, stroke=accent, line_width=1.5, radius=16, dashed=dashed)
        self.rect(x, y, 7, h, fill=accent, stroke="none", radius=3)
        self.text(x + 16, y + 27, title, size=18, color=accent, weight=700, max_width=w - 32)
        self.text(x + 16, y + 51, subtitle, size=12.5, color=MUTED, max_width=w - 32)

    def validate_layout(self) -> None:
        """检查坐标、保守文本边界、文本互叠及叶子节点互叠。"""
        for item in self.items:
            kind = item["kind"]
            if kind == "rect":
                points = [(item["x"], item["y"]), (item["x"] + item["w"], item["y"] + item["h"])]
            elif kind in {"line", "polygon"}:
                points = item["points"]
            elif kind == "dot":
                points = [(item["x"] - item["radius"], item["y"] - item["radius"]),
                          (item["x"] + item["radius"], item["y"] + item["radius"])]
            else:
                widths = [text_width(line, item["size"], item["weight"]) for line in item["lines"]]
                widest = max(widths)
                x, y, anchor = item["x"], item["y"], item["anchor"]
                left = x if anchor == "start" else x - widest if anchor == "end" else x - widest / 2
                block_height = item["size"] * 1.06 + (len(item["lines"]) - 1) * item["size"] * item["line_height"]
                points = [(left, y - block_height / 2), (left + widest, y + block_height / 2)]
            for x, y in points:
                if not (math.isfinite(x) and math.isfinite(y)):
                    raise ValueError(f"非有限坐标：{item}")
                if x < -0.01 or y < -0.01 or x > self.width + 0.01 or y > self.height + 0.01:
                    raise ValueError(f"图元越界：{kind}，点 {(x, y)}，画布 {(self.width, self.height)}")
        for i, (a_name, a_box) in enumerate(self.node_boxes):
            for b_name, b_box in self.node_boxes[i + 1:]:
                if boxes_overlap(a_box, b_box):
                    raise ValueError(f"节点重叠：{a_name} / {b_name}：{a_box} / {b_box}")
        # 标签背景矩形不是文本，不参与这里；所有文本块之间保留至少 1px 间隙。
        text_violations = []
        for i, (a_name, a_box) in enumerate(self.text_boxes):
            for b_name, b_box in self.text_boxes[i + 1:]:
                if boxes_overlap(a_box, b_box):
                    text_violations.append(f"{a_name} / {b_name}")
        if text_violations:
            raise ValueError("文本块可能重叠：" + "；".join(text_violations[:10]))

    def to_svg(self) -> str:
        self.validate_layout()
        out = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" '
            f'viewBox="0 0 {self.width} {self.height}" role="img" aria-labelledby="svg-title svg-desc">',
            f'<title id="svg-title">{escape(self.title)}</title>',
            f'<desc id="svg-desc">{escape(self.description)}</desc>',
            f'<g font-family="{escape(FONT_STACK, {chr(34): "&quot;"})}">',
        ]
        for item in self.items:
            kind = item["kind"]
            if kind == "rect":
                dash = ' stroke-dasharray="8 6"' if item["dashed"] else ""
                out.append(
                    f'<rect x="{item["x"]:g}" y="{item["y"]:g}" width="{item["w"]:g}" height="{item["h"]:g}" '
                    f'rx="{item["radius"]:g}" fill="{item["fill"]}" stroke="{item["stroke"]}" '
                    f'stroke-width="{item["line_width"]:g}"{dash}/>'
                )
            elif kind == "line":
                points = " ".join(f"{x:g},{y:g}" for x, y in item["points"])
                dash = ' stroke-dasharray="8 6"' if item["dashed"] else ""
                out.append(
                    f'<polyline points="{points}" fill="none" stroke="{item["color"]}" '
                    f'stroke-width="{item["line_width"]:g}" stroke-linecap="round" stroke-linejoin="round"{dash}/>'
                )
            elif kind == "polygon":
                points = " ".join(f"{x:g},{y:g}" for x, y in item["points"])
                out.append(f'<polygon points="{points}" fill="{item["fill"]}"/>')
            elif kind == "dot":
                out.append(f'<circle cx="{item["x"]:g}" cy="{item["y"]:g}" r="{item["radius"]:g}" fill="{item["fill"]}"/>')
            elif kind == "text":
                line_height = item["size"] * item["line_height"]
                first_y = item["y"] - (len(item["lines"]) - 1) * line_height / 2
                weight = "700" if str(item["weight"]) in {"700", "bold"} else str(item["weight"])
                out.append(
                    f'<text x="{item["x"]:g}" y="{first_y:g}" font-size="{item["size"]:g}" '
                    f'fill="{item["color"]}" text-anchor="{item["anchor"]}" font-weight="{weight}" '
                    'dominant-baseline="central">'
                )
                for index, line in enumerate(item["lines"]):
                    y = first_y + index * line_height
                    out.append(f'<tspan x="{item["x"]:g}" y="{y:g}">{escape(line)}</tspan>')
                out.append("</text>")
        out.extend(["</g>", "</svg>", ""])
        return "\n".join(out)

    def save_svg(self, path: Path) -> None:
        path.write_text(self.to_svg(), encoding="utf-8", newline="\n")

    def render_png(self, path: Path, *, dpi: int = 160) -> str:
        """使用同一坐标系渲染 PNG，并返回实际选定的中文字体。"""
        self.validate_layout()
        try:
            import matplotlib
            matplotlib.use("Agg", force=True)
            from matplotlib import font_manager
            import matplotlib.pyplot as plt
            from matplotlib.patches import Circle, FancyBboxPatch, Polygon
        except ImportError as exc:
            raise RuntimeError("生成 PNG 需要现有开发依赖：python -m pip install -r requirements-dev.txt") from exc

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
            raise RuntimeError(
                "未找到中文字体，拒绝生成可能缺字的 PNG。请安装微软雅黑、黑体、Noto Sans CJK SC "
                "或文泉驿字体后重试；也可仅运行 --svg-only，由 SVG 字体栈在查看端回退。"
            )

        plt.rcParams["font.family"] = "sans-serif"
        plt.rcParams["font.sans-serif"] = [selected, *[name for name in CJK_FONTS if name != selected], "DejaVu Sans"]
        plt.rcParams["axes.unicode_minus"] = False
        fig = plt.figure(figsize=(self.width / dpi, self.height / dpi), dpi=dpi, facecolor=WHITE)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, self.width)
        ax.set_ylim(self.height, 0)
        ax.set_aspect("equal", adjustable="box")
        ax.axis("off")
        for item in self.items:
            kind = item["kind"]
            if kind == "rect":
                patch = FancyBboxPatch(
                    (item["x"], item["y"]), item["w"], item["h"],
                    boxstyle=f"round,pad=0,rounding_size={item['radius']}",
                    linewidth=item["line_width"], edgecolor=item["stroke"], facecolor=item["fill"],
                    linestyle=(0, (5, 4)) if item["dashed"] else "solid", antialiased=True,
                )
                ax.add_patch(patch)
            elif kind == "line":
                xs, ys = zip(*item["points"])
                ax.plot(xs, ys, color=item["color"], linewidth=item["line_width"] * 72 / dpi,
                        linestyle=(0, (5, 4)) if item["dashed"] else "solid",
                        solid_capstyle="round", solid_joinstyle="round", dash_capstyle="round", dash_joinstyle="round")
            elif kind == "polygon":
                ax.add_patch(Polygon(item["points"], closed=True, facecolor=item["fill"], edgecolor="none"))
            elif kind == "dot":
                ax.add_patch(Circle((item["x"], item["y"]), item["radius"], facecolor=item["fill"], edgecolor="none"))
            elif kind == "text":
                line_height = item["size"] * item["line_height"]
                for index, line in enumerate(item["lines"]):
                    y = item["y"] - (len(item["lines"]) - 1) * line_height / 2 + index * line_height
                    ax.text(
                        item["x"], y, line, fontsize=item["size"] * 72 / dpi,
                        color=item["color"], ha={"start": "left", "middle": "center", "end": "right"}[item["anchor"]],
                        va="center", fontfamily="sans-serif", fontweight=item["weight"],
                    )
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            fig.savefig(path, dpi=dpi, facecolor=WHITE, edgecolor="none",
                        metadata={"Software": "scripts/_gen_architecture.py"})
        glyph_warnings = [str(w.message) for w in caught if "Glyph" in str(w.message) and "missing" in str(w.message)]
        plt.close(fig)
        if glyph_warnings:
            path.unlink(missing_ok=True)
            raise RuntimeError("中文字体缺字：" + "；".join(glyph_warnings[:5]))
        return selected


def add_header(d: Diagram, title: str, subtitle: str, pill: str, *, target: bool = False) -> None:
    accent = AMBER if target else TEAL
    pale = AMBER_PALE if target else TEAL_PALE
    d.rect(0, 0, d.width, 8, fill=accent, stroke="none", radius=0)
    d.text(55, 53, title, size=32, color=INK, weight=700, max_width=1320)
    d.text(56, 98, subtitle, size=15.5, color=MUTED, max_width=1370)
    d.rect(1460, 29, 290, 48, fill=pale, stroke=accent, radius=12, line_width=1.3)
    d.text(1605, 53, pill, size=16, color=accent, anchor="middle", weight=700, max_width=266)


def build_current(counts: list[int]) -> Diagram:
    d = Diagram(
        1800,
        1260,
        "机器学习建模探索工作台 · 当前交付架构图",
        "六个可选离线原型生成六份策展 JSONL；只读服务解析并重建事件，经本机 GET API 和静态资源供原生 Web UI 使用。DeepSeek Harness 插件仅为可选只读适配。",
    )
    add_header(
        d,
        "机器学习建模探索工作台 · 当前交付架构图",
        f"基线：{SNAPSHOT} 当前快照｜六案例 192 条事件｜公开预览从 JSONL 回放，不执行在线训练",
        "当前已实现 · 非产品终态",
    )
    d.rect(45, 125, 1710, 58, fill=TEAL_PALE, stroke="#99D7C8", radius=12)
    d.text(65, 154,
           "浏览主链路：六份已审查事件快照 → 标准库回放 → 本机 HTTP → 原生 Web UI；Web 请求不会执行原型。",
           size=16, color=TEAL, weight=600, max_width=1670)

    # ① 六个离线原型：保留完整文件名，避免把示例执行能力误画为 Web 在线训练。
    d.group(45, 215, 290, 530, "① 六个原型脚本", "已实现 · 仅在手工运行 / 隔离测试时执行", accent=AMBER, fill=AMBER_PALE)
    d.group(370, 215, 290, 530, "② 六份 events*.jsonl", "随仓库提交的策展快照 · 浏览时只读", accent=BLUE, fill=BLUE_PALE)
    card_start, card_step, card_h = 292, 74, 62
    for index, ((title, script, filename, _expected, rounds), count) in enumerate(zip(CASE_SPECS, counts)):
        y = card_start + index * card_step
        d.rect(59, y, 262, card_h, fill=WHITE, stroke="#D9B67E", radius=9, node_id=f"prototype-{index}")
        d.text(70, y + 18, title, size=14, color=INK, weight=600, max_width=240)
        d.text(70, y + 43, script, size=11.2, color=MUTED, max_width=240)
        d.rect(384, y, 262, card_h, fill=WHITE, stroke="#9EBCE8", radius=9, node_id=f"events-{index}")
        d.text(396, y + 18, filename, size=13, color=BLUE_DARK, weight=600, max_width=238)
        d.text(396, y + 43, f"{count} 条事件 · {rounds} 个已关闭轮次", size=12.5, color=MUTED, max_width=238)
        center_y = y + card_h / 2
        d.line([(321, center_y), (384, center_y)], color=AMBER, line_width=1.5, arrow=True, arrow_size=7)

    # 六份日志先汇入只读选择路径；短横线与总线避免六条长斜线穿越整个画面。
    bus_x = 680
    for index in range(6):
        cy = card_start + index * card_step + card_h / 2
        d.line([(646, cy), (bus_x, cy)], color=BLUE, line_width=1.5)
        d.dot(bus_x, cy, fill=BLUE)
    d.line([(bus_x, card_start + card_h / 2), (bus_x, card_start + 5 * card_step + card_h / 2)], color=BLUE, line_width=1.8)

    d.group(700, 315, 270, 376, "③ 事件解析与重建", "frontend/server.py · 进程内函数", accent=BLUE, fill=BLUE_PALE)
    d.line([(bus_x, 503), (700, 503)], color=BLUE, line_width=2, arrow=True, arrow_size=8)
    d.text(720, 403, "merged_events(name)", size=14.5, color=BLUE_DARK, weight=600, max_width=230)
    d.text(720, 428, "按 CASE_META 白名单读取根目录", size=12.2, color=MUTED, max_width=230)
    d.rect(720, 455, 230, 62, fill=WHITE, stroke="#9EBCE8", radius=8, node_id="parse-events")
    d.text(835, 476, "parse_events(path)", size=15, color=BLUE_DARK, anchor="middle", weight=600, max_width=212)
    d.text(835, 500, "逐行 JSON → 内存事件列表", size=12, color=MUTED, anchor="middle", max_width=212)
    d.line([(835, 517), (835, 542)], color=BLUE, arrow=True, arrow_size=7)
    d.rect(720, 542, 230, 89, fill=WHITE, stroke="#9EBCE8", radius=8, node_id="reconstruct-case")
    d.text(835, 562, "reconstruct_case(events)", size=12.8, color=BLUE_DARK, anchor="middle", weight=600, max_width=214)
    d.text(835, 595, ["聚合 Plan / Task / Run / Finding", "Decision / Round → 轮次 + 事件流"], size=11.3,
           color=MUTED, anchor="middle", max_width=214)
    d.text(835, 660, "每次 GET 在内存重建 · 无数据库", size=12.2, color=TEAL, anchor="middle", weight=600, max_width=232)

    d.group(1010, 278, 350, 420, "④ 本机只读 HTTP 服务", "仅绑定回环地址 · 默认端口 8000", accent=TEAL, fill=TEAL_PALE)
    d.text(1185, 367, "ThreadingHTTPServer", size=21, color=TEAL, anchor="middle", weight=700, max_width=318)
    d.text(1185, 393, "127.0.0.1 · BaseHTTPRequestHandler", size=12.2, color=MUTED, anchor="middle", max_width=318)
    d.rect(1028, 420, 314, 69, fill=WHITE, stroke="#8BCDBD", radius=9, node_id="static-routes")
    d.text(1040, 440, "GET 静态资源", size=14.5, color=TEAL, weight=700, max_width=290)
    d.text(1040, 468, ["/ · /index.html", "/app.js · /styles.css"], size=12.3, color=MUTED, max_width=290)
    d.rect(1028, 504, 314, 102, fill=WHITE, stroke="#8BCDBD", radius=9, node_id="api-routes")
    d.text(1040, 525, "GET JSON API", size=14.5, color=TEAL, weight=700, max_width=290)
    d.text(1040, 555, ["/api/cases → 六案例摘要", "/api/case?name=... → 单案例回放"], size=12.3,
           color=MUTED, max_width=290)
    d.rect(1028, 621, 314, 56, fill=RED_PALE, stroke="#F0AAA4", radius=9, node_id="http-guardrails")
    d.text(1185, 640, "其他 GET 404 · 任意 POST 405", size=13.2, color=RED, anchor="middle", weight=700, max_width=292)
    d.text(1185, 662, "Allow: GET · 无通配 CORS", size=11.7, color=MUTED, anchor="middle", max_width=292)
    d.line([(970, 503), (1010, 503)], color=BLUE, line_width=2, arrow=True, arrow_size=8)
    d.label(990, 481, "dict", size=11.5, pad_x=4)

    d.group(1400, 238, 355, 460, "⑤ 原生 Web UI（浏览器）", "零构建 · 无 npm / CDN / 前端框架", accent=TEAL, fill=TEAL_PALE)
    d.text(1577, 327, "index.html + styles.css + app.js", size=13.2, color=TEAL, anchor="middle", weight=600, max_width=323)
    d.rect(1418, 354, 319, 86, fill=WHITE, stroke="#8BCDBD", radius=9, node_id="ui-case-list")
    d.text(1430, 375, "案例列表 + 五个统计卡", size=14.5, color=INK, weight=700, max_width=295)
    d.text(1430, 406, ["init() → fetch(/api/cases)", "显示轮次、实验数与最佳指标"], size=12, color=MUTED, max_width=295)
    d.rect(1418, 455, 319, 104, fill=WHITE, stroke="#8BCDBD", radius=9, node_id="ui-rounds")
    d.text(1430, 476, "迭代轨迹 + 指标趋势", size=14.5, color=INK, weight=700, max_width=295)
    d.text(1430, 510, ["loadCase() → fetch(/api/case)", "展开配置、指标、结论、决策", "显示复现校验状态"], size=11.8, color=MUTED, max_width=295)
    d.rect(1418, 574, 319, 89, fill=WHITE, stroke="#8BCDBD", radius=9, node_id="ui-events")
    d.text(1430, 595, "事件流筛选 + 帮助弹窗", size=14.2, color=INK, weight=700, max_width=295)
    d.text(1430, 628, ["按类型过滤 · HTML 转义", "无重跑按钮 · 无人工写入控件"], size=12, color=MUTED, max_width=295)
    d.line([(1360, 503), (1400, 503)], color=TEAL, line_width=2, arrow=True, arrow_size=8)
    d.label(1380, 481, "GET", size=11.5, pad_x=4)
    d.text(1577, 681, "fetch() 仅发起同源 GET", size=12.2, color=TEAL, anchor="middle", weight=600, max_width=323)

    # 可选插件是并列展示入口，不能反向连到原型或写成模型/训练能力。
    d.group(680, 790, 1075, 192, "可选 DeepSeek Harness 只读插件适配", "非原生 Web UI 的必需依赖 · 不扩大公开服务权限", accent=VIOLET, fill=VIOLET_PALE, dashed=True)
    d.rect(704, 865, 280, 88, fill=WHITE, stroke=VIOLET, dashed=True, radius=9, node_id="plugin-adapter")
    d.text(844, 888, "plugins/deepseek-workbench", size=13.2, color=VIOLET, anchor="middle", weight=700, max_width=258)
    d.text(844, 925, ["可选宿主适配层", "复用同一套只读案例视图"], size=12.1, color=MUTED, anchor="middle", max_width=258)
    d.rect(1008, 849, 350, 104, fill=WHITE, stroke=VIOLET, dashed=True, radius=9, node_id="plugin-readonly")
    d.text(1183, 872, "允许的只读接入边界", size=14.5, color=VIOLET, anchor="middle", weight=700, max_width=326)
    d.text(1183, 907, ["GET /api/cases · GET /api/case", "静态页面 （如插件采用嵌入方式）"], size=12.2, color=MUTED, anchor="middle", max_width=326)
    d.rect(1382, 849, 349, 104, fill=RED_PALE, stroke="#D8A3C7", dashed=True, radius=9, node_id="plugin-limits")
    d.text(1556, 872, "插件也不代表新增平台能力", size=14.2, color=RED, anchor="middle", weight=700, max_width=325)
    d.text(1556, 907, ["无大模型调用 · 不触发原型执行", "无事件写入 · 无在线训练 · 无多用户"], size=12.2, color=MUTED, anchor="middle", max_width=325)
    d.line([(1260, 698), (1260, 742), (1183, 742), (1183, 790)], color=VIOLET, dashed=True, arrow=True)
    d.label(1224, 742, "插件安装时 · 同源只读复用", size=11.5, color=VIOLET, pad_x=6)

    d.rect(45, 1015, 1710, 158, fill=LIGHT, stroke=BORDER, radius=14)
    d.text(65, 1043, "当前交付边界（不是未来承诺）", size=17, color=INK, weight=700, max_width=500)
    boundary_columns = (
        (65, "公开预览不执行训练", ["离线训练只存在于手工原型 / 隔离测试", "页面只读取仓库内六份 JSONL"]),
        (490, "没有 Agent / 模型运行时", ["无大模型调用、远端 Agent、知识检索", "原型 Orchestrator 是 Python 流程骨架"]),
        (925, "没有公开写入路径", ["无人工追加、数据库或会话合并", "不会创建 frontend/sessions/"]),
        (1360, "不是多用户服务", ["仅监听 127.0.0.1", "不提供鉴权、共享协作或公网部署"]),
    )
    for x, heading, lines in boundary_columns:
        d.text(x, 1083, heading, size=14.2, color=RED, weight=700, max_width=370)
        d.text(x, 1126, lines, size=12.1, color=MUTED, max_width=370)

    # 图例置于最底部，三种线型不依靠颜色单独表达语义。
    d.line([(80, 1213), (140, 1213)], color=BLUE, line_width=2, arrow=True)
    d.text(153, 1213, "已实现的只读数据流", size=12.2, color=MUTED)
    d.line([(410, 1213), (470, 1213)], color=AMBER, line_width=2, arrow=True)
    d.text(483, 1213, "可选离线执行时生成 / 重建日志", size=12.2, color=MUTED)
    d.line([(830, 1213), (890, 1213)], color=VIOLET, line_width=2, dashed=True, arrow=True)
    d.text(903, 1213, "可选插件适配", size=12.2, color=MUTED)
    d.text(1745, 1213, "主链路与插件均不含大模型调用", size=12.2, color=RED, anchor="end", weight=600, max_width=600)
    return d


def build_target() -> Diagram:
    d = Diagram(
        1800,
        1540,
        "机器学习建模探索工作台 · SuperAgent 目标架构图（非当前实现）",
        "产品规划中的 SuperAgent 编排、自主研究 Harness、状态与知识层及人类监督。除底部当前基线对照外，本图不是当前交付能力清单。",
    )
    add_header(
        d,
        "SuperAgent 目标架构 · 产品规划",
        "来源：产品设计文档第 8、12、14 节｜用于说明演进方向，不是 v0.1.0-readonly-preview 的运行拓扑",
        "目标规划 · 非当前实现",
        target=True,
    )
    d.rect(45, 125, 1710, 66, fill=AMBER_PALE, stroke=AMBER, radius=12, line_width=1.8, dashed=True)
    d.text(900, 147, "注意：本图三层模块均为目标设计，不能据此推断当前已接入大模型、沙箱、队列或知识库。",
           size=16, color=AMBER, anchor="middle", weight=700, max_width=1670)
    d.text(900, 174, "当前仅凭离线原型、JSONL 和只读 Web 回放交付；已实现范围见当前交付架构图与底部对照。",
           size=13.2, color=MUTED, anchor="middle", max_width=1670)

    d.rect(545, 216, 710, 104, fill=WHITE, stroke=AMBER, radius=14, line_width=1.8, dashed=True, node_id="target-human")
    d.text(900, 242, "人类研究员 · 共同设计与审批（目标）", size=20, color=AMBER, anchor="middle", weight=700, max_width=670)
    d.text(900, 280, ["设定目标 / 约束 · 审批 Plan · 确认 Finding", "方向级转向、资源与高风险决策由人终审"], size=13.3,
           color=MUTED, anchor="middle", max_width=670)

    d.group(55, 380, 1515, 290, "Super-Agent 编排层（目标规划）", "Orchestrator 维护轮次状态与任务队列；专职子智能体为目标角色", accent=AMBER, fill=AMBER_PALE, dashed=True)
    d.rect(510, 438, 570, 78, fill=WHITE, stroke=AMBER, radius=11, dashed=True, node_id="target-orchestrator")
    d.text(795, 460, "Orchestrator · 规划 → 委派 → 整合 → 反思", size=17.3, color=AMBER, anchor="middle", weight=700, max_width=546)
    d.text(795, 491, "Plan → Task · 汇总 Run → Finding / Decision 提案", size=12.7, color=MUTED, anchor="middle", max_width=546)
    agents = (
        ("方案规划 Agent", "生成假设 / 草拟 Plan"),
        ("文献检索 Agent", "检索外部资料并留引用"),
        ("代码实现 Agent", "实现实验与分析代码"),
        ("实验执行 Agent", "在授权边界内执行任务"),
        ("结果分析 Agent", "消融 / 误差 / 异常分析"),
        ("批判评审 Agent", "证据、引用与方案审查"),
    )
    for index, (title, body) in enumerate(agents):
        x = 80 + index * 245
        d.rect(x, 554, 225, 82, fill=WHITE, stroke="#D7A65D", radius=9, dashed=True, node_id=f"target-agent-{index}")
        d.text(x + 112.5, 577, title, size=14.2, color=AMBER, anchor="middle", weight=700, max_width=207)
        d.text(x + 112.5, 610, body, size=11.1, color=MUTED, anchor="middle", max_width=207)
    d.line([(795, 516), (795, 536), (192.5, 536), (192.5, 554)], color=AMBER, line_width=1.5, arrow=True, arrow_size=7)
    d.line([(192.5, 536), (1417.5, 536)], color=AMBER, line_width=1.5)
    for index in range(1, 6):
        x = 80 + index * 245 + 112.5
        d.line([(x, 536), (x, 554)], color=AMBER, line_width=1.5, arrow=True, arrow_size=7)
    d.line([(900, 320), (900, 438)], color=AMBER, line_width=2, arrow=True)
    d.line([(900, 438), (900, 320)], color=AMBER, line_width=2, arrow=True)
    d.label(900, 352, "方案 / 审批 / 终审（双向交互 · 目标）", size=12.2, color=AMBER, pad_x=8)

    d.group(55, 740, 1515, 280, "自主研究 Harness 执行层（目标规划）", "工具体系统一经护栏；有副作用动作进入账本 · 当前没有独立 Harness 运行时", accent=AMBER, fill="#FFFBF3", dashed=True)
    harness_modules = (
        ("Tool Registry + 护栏", ["submit_run · execute_code", "权限 / 安全 / 引用校验"]),
        ("代码执行沙箱", ["隔离执行用户与实验代码", "输入限制 · 资源限制"]),
        ("实验运行器", ["队列 / 调度 / 算力对接", "Run 状态与日志采集"]),
        ("可复现管理器", ["环境 / 数据 / 代码 / 种子", "重建运行并比对指标"]),
        ("数据、检索与产物", ["版本化数据与检索工具", "产物存储 / 不可变档案"]),
    )
    for index, (title, lines) in enumerate(harness_modules):
        x = 80 + index * 292
        w = 270
        d.rect(x, 818, w, 154, fill=WHITE, stroke="#D7A65D", radius=10, dashed=True, node_id=f"target-harness-{index}")
        d.text(x + w / 2, 849, title, size=15, color=AMBER, anchor="middle", weight=700, max_width=w - 24)
        d.text(x + w / 2, 904, lines, size=12, color=MUTED, anchor="middle", max_width=w - 24)
        d.text(x + w / 2, 950, "目标能力 · 未交付", size=11.5, color=RED, anchor="middle", weight=600, max_width=w - 24)
    d.line([(690, 670), (690, 740)], color=AMBER, line_width=2, arrow=True)
    d.label(625, 705, "Task / 工具调用", size=11.8, color=AMBER, pad_x=6)
    d.line([(1040, 740), (1040, 670)], color=AMBER, line_width=2, arrow=True)
    d.label(1110, 705, "Run / Finding 提案", size=11.8, color=AMBER, pad_x=6)

    d.group(55, 1090, 1515, 220, "状态与知识层（目标规划）", "从不可变事件构建可检索的证据与记忆 · 不等同于现有六份静态 JSONL", accent=AMBER, fill=AMBER_PALE, dashed=True)
    state_modules = (
        ("追加式事件源（目标）", ["Plan / Task / Agent 动作", "Run / Finding / Decision"]),
        ("结构化索引 + 向量检索", ["跨轮次 / 跨课题检索", "Finding 与 Decision 复用"]),
        ("情景记忆 + 语义记忆", ["历史探索脉络", "结论 / 问题 / 负结果知识"]),
        ("引用校验与证据追踪", ["引用解析到真实记录", "Run → Finding → Decision"]),
    )
    for index, (title, lines) in enumerate(state_modules):
        x = 80 + index * 367
        w = 342
        d.rect(x, 1161, w, 118, fill=WHITE, stroke="#D7A65D", radius=10, dashed=True, node_id=f"target-state-{index}")
        d.text(x + w / 2, 1190, title, size=14.6, color=AMBER, anchor="middle", weight=700, max_width=w - 24)
        d.text(x + w / 2, 1237, lines, size=12.1, color=MUTED, anchor="middle", max_width=w - 24)
    d.line([(795, 1020), (795, 1090)], color=AMBER, line_width=2, arrow=True)
    d.label(795, 1055, "追加事件 / 产物（目标）", size=11.8, color=AMBER, pad_x=6)
    # 从状态层外缘返回编排层的独立路径，避开 Harness 卡片正文。
    d.line([(55, 1230), (28, 1230), (28, 704), (235, 704), (235, 670)], color=AMBER,
           line_width=1.8, dashed=True, arrow=True)
    d.label(135, 704, "证据 / 知识回流", size=11.6, color=AMBER, pad_x=6)

    # 治理与度量横向约束三层；单独置于右侧，避免与执行模块混为一谈。
    d.group(1605, 380, 150, 930, "治理与度量", "目标 · 横向约束", accent=AMBER, fill="#FFF9EF", dashed=True)
    governance = ("预算账本", "终止准则", "安全与合规", "引用校验", "迭代效率", "知识复用率")
    for index, name in enumerate(governance):
        y = 474 + index * 111
        d.rect(1620, y, 120, 66, fill=WHITE, stroke="#D7A65D", radius=8, dashed=True, node_id=f"target-governance-{index}")
        d.text(1680, y + 33, name, size=13.3, color=AMBER, anchor="middle", weight=700, max_width=104)
    for y in (525, 880, 1200):
        d.line([(1605, y), (1570, y)], color=AMBER, line_width=1.6, dashed=True, arrow=True, arrow_size=7)

    # 唯一描述当前实现的区域使用蓝色，与琥珀色目标层明确区分。
    d.rect(55, 1342, 1700, 143, fill=BLUE_PALE, stroke=BLUE, radius=13, line_width=1.6)
    d.text(78, 1370, "当前基线对照（仅此区描述已实现代码）", size=17, color=BLUE_DARK, weight=700, max_width=900)
    d.text(78, 1410,
           ["已有：六个根目录离线原型中的数据类、EventStore、权限断言及单进程 Orchestrator / Harness 骨架；六份 JSONL；标准库重建与原生只读 UI。",
            "未交付：独立 Super-Agent 编排运行时、大模型子智能体、沙箱 / 队列 / 远端算力、向量知识库、完整复现控制台及多用户协作。"],
           size=12.5, color=MUTED, max_width=1650)
    d.text(900, 1516, "目标图只表达产品设计方向；任何规划模块都不构成当前功能声明。", size=12.3,
           color=RED, anchor="middle", weight=600, max_width=1600)
    return d


def validate_svg(path: Path, diagram: Diagram) -> None:
    """用标准库解析整个 XML，并核对画布、文本和文件大小。"""
    raw = path.read_bytes()
    if len(raw) < 10_000:
        raise ValueError(f"SVG 文件异常偏小：{path} ({len(raw)} bytes)")
    root = ET.fromstring(raw)
    if root.tag != "{http://www.w3.org/2000/svg}svg":
        raise ValueError(f"SVG 根元素错误：{path}")
    if root.attrib.get("viewBox") != f"0 0 {diagram.width} {diagram.height}":
        raise ValueError(f"SVG viewBox 不匹配：{path}")
    if (root.attrib.get("width"), root.attrib.get("height")) != (str(diagram.width), str(diagram.height)):
        raise ValueError(f"SVG 宽高不匹配：{path}")
    texts = root.findall(".//{http://www.w3.org/2000/svg}text")
    if len(texts) < 20:
        raise ValueError(f"SVG 文本节点过少：{path}")
    for element in root.iter():
        for attr in ("x", "y", "width", "height", "cx", "cy"):
            if attr in element.attrib and not math.isfinite(float(element.attrib[attr])):
                raise ValueError(f"SVG 含非有限 {attr}：{path}")
    all_text = "".join(root.itertext())
    if FONT_STACK.split(",")[0] not in all_text and "font-family" not in raw.decode("utf-8"):
        raise ValueError(f"SVG 缺少中文字体回退栈：{path}")


def validate_png(path: Path, diagram: Diagram) -> None:
    """完整遍历 PNG chunk 并验证 CRC；不依赖 Pillow 等额外包。"""
    raw = path.read_bytes()
    if not 20_000 <= len(raw) <= 10_000_000:
        raise ValueError(f"PNG 文件大小不合理：{path} ({len(raw)} bytes)")
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"PNG 签名错误：{path}")
    offset = 8
    seen_ihdr = False
    seen_idat = False
    seen_iend = False
    while offset < len(raw):
        if offset + 12 > len(raw):
            raise ValueError(f"PNG chunk 头截断：{path}")
        length = struct.unpack(">I", raw[offset:offset + 4])[0]
        kind = raw[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(raw):
            raise ValueError(f"PNG chunk 数据截断：{path} {kind!r}")
        data = raw[offset + 8:offset + 8 + length]
        expected_crc = struct.unpack(">I", raw[offset + 8 + length:end])[0]
        actual_crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise ValueError(f"PNG CRC 不匹配：{path} {kind!r}")
        if kind == b"IHDR":
            if seen_ihdr or length != 13 or offset != 8:
                raise ValueError(f"PNG IHDR 错误：{path}")
            width, height = struct.unpack(">II", data[:8])
            if (width, height) != (diagram.width, diagram.height):
                raise ValueError(f"PNG 尺寸 {(width, height)} != {(diagram.width, diagram.height)}：{path}")
            seen_ihdr = True
        elif kind == b"IDAT":
            if length == 0:
                raise ValueError(f"PNG IDAT 为空：{path}")
            seen_idat = True
        elif kind == b"IEND":
            if length != 0 or end != len(raw):
                raise ValueError(f"PNG IEND 或尾随数据错误：{path}")
            seen_iend = True
        offset = end
    if not (seen_ihdr and seen_idat and seen_iend):
        raise ValueError(f"PNG 缺少必要 chunk：{path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--svg-only", action="store_true", help="仅用标准库生成 / 校验 SVG，不处理 PNG")
    parser.add_argument("--check", action="store_true", help="只校验磁盘上已有文件，不重写")
    args = parser.parse_args(argv)

    counts = event_counts()
    diagrams = ((CURRENT_STEM, build_current(counts)), (TARGET_STEM, build_target()))
    for _stem, diagram in diagrams:
        diagram.validate_layout()
    ASSETS.mkdir(parents=True, exist_ok=True)
    selected_fonts: dict[str, str] = {}
    if not args.check:
        for stem, diagram in diagrams:
            svg_path = ASSETS / f"{stem}.svg"
            diagram.save_svg(svg_path)
            print(f"SVG  {svg_path.relative_to(ROOT)}  {diagram.width}x{diagram.height}")
            if not args.svg_only:
                png_path = ASSETS / f"{stem}.png"
                selected_fonts[stem] = diagram.render_png(png_path)
                print(f"PNG  {png_path.relative_to(ROOT)}  {diagram.width}x{diagram.height}  font={selected_fonts[stem]}")

    for stem, diagram in diagrams:
        svg_path = ASSETS / f"{stem}.svg"
        validate_svg(svg_path, diagram)
        message = f"OK SVG  {svg_path.name}  {svg_path.stat().st_size} bytes"
        if not args.svg_only:
            png_path = ASSETS / f"{stem}.png"
            validate_png(png_path, diagram)
            message += f" | OK PNG {png_path.stat().st_size} bytes"
        print(message)
    print(f"布局自检通过：{sum(len(diagram.items) for _stem, diagram in diagrams)} 个图元；六份日志共 {sum(counts)} 条事件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
