# -*- coding: utf-8 -*-
"""渲染期重叠审计：把各制图脚本跑一遍，检查文本之间、文本与画布边界是否冲突。

为什么需要它：`_gen_architecture.py` 自带坐标级布局校验，但 ER、时序、案例过程与契约
对照图是直接用 matplotlib 画的，没有等价的检查；PNG 又无法靠肉眼回归。

做法：劫持 `Figure.savefig`（只捕获、不落盘），把每个脚本生成的图收集起来，
在 Agg 渲染器上取所有文本的窗口包围盒，按面积重合度判定碰撞，并检查是否越出画布。

用法：
  python scripts/_check_overlap.py            # 审计全部 matplotlib 图
  python scripts/_check_overlap.py --json     # 以 JSON 输出，便于比对

退出码：0 = 无重叠；1 = 发现疑似重叠或越界。
"""
from __future__ import annotations

import argparse
import json
import runpy
import sys
from pathlib import Path

import matplotlib
from matplotlib.backends.backend_agg import FigureCanvasAgg

matplotlib.use("Agg", force=True)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

# 每个脚本产出若干张图；_gen_architecture.py 有自己的布局校验，不在此重复。
TARGETS = ("_gen_er.py", "_gen_sequence.py", "_gen_process_all.py", "_gen_contract_chart.py")

# 判定阈值：重合面积绝对值与相对较小文本块的比例，二者同时满足才算碰撞。
MIN_AREA_PX2 = 18.0
MIN_RATIO = 0.08


def collect_figures():
    """运行目标脚本并收集被保存的 Figure 对象（不写文件）。"""
    import matplotlib
    matplotlib.use("Agg", force=True)
    from matplotlib.figure import Figure

    captured: list[tuple[str, object, dict]] = []
    active = {"script": ""}
    original = Figure.savefig

    def patched(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        # bbox_inches="tight" 会把画布扩展到内容包围盒，因此越界判定对它不适用。
        meta = {"tight": kwargs.get("bbox_inches") == "tight"}
        captured.append((active["script"], self, meta))
        return None

    Figure.savefig = patched
    try:
        for script in TARGETS:
            active["script"] = script
            runpy.run_path(str(SCRIPTS / script), run_name="__main__")
    finally:
        Figure.savefig = original
    return captured


def texts_of(figure) -> list[tuple[str, object]]:
    """收集图中所有可见、非空文本及其归属说明。"""
    items: list[tuple[str, object]] = []
    for index, text in enumerate(figure.texts):
        items.append((f"fig.text#{index}", text))
    for ax_index, ax in enumerate(figure.axes):
        for index, text in enumerate(ax.texts):
            items.append((f"ax{ax_index}.text#{index}", text))
        items.append((f"ax{ax_index}.title", ax.title))
        items.append((f"ax{ax_index}.xlabel", ax.xaxis.label))
        items.append((f"ax{ax_index}.ylabel", ax.yaxis.label))
        for axis_name, axis in (("x", ax.xaxis), ("y", ax.yaxis)):
            for index, label in enumerate(axis.get_ticklabels()):
                items.append((f"ax{ax_index}.{axis_name}tick#{index}", label))
        legend = ax.get_legend()
        if legend is not None:
            for index, text in enumerate(legend.get_texts()):
                items.append((f"ax{ax_index}.legend#{index}", text))
    return items


def audit_figure(figure, renderer, tight: bool = False) -> dict:
    """返回单张图的重叠与越界结果。

    `tight=True`（保存时使用 bbox_inches="tight"）时，画布会扩展到全部图元包围盒，
    因此不存在被裁切的图元，越界检查跳过，只报告文本碰撞。
    """
    width, height = figure.canvas.get_width_height()
    allowed = [-1.0, -1.0, float(width) + 1.0, float(height) + 1.0]
    if not tight:
        try:
            box = figure.get_tightbbox(renderer)
            # 版本间单位不同：数值远小于画布时按英寸换算。
            if box.x1 < width / 10.0:
                box = box.transformed(matplotlib.transforms.Affine2D().scale(figure.dpi))
            pad = 0.25 * figure.dpi
            allowed = [
                min(allowed[0], box.x0 - pad), min(allowed[1], box.y0 - pad),
                max(allowed[2], box.x1 + pad), max(allowed[3], box.y1 + pad),
            ]
        except Exception:
            pass
    boxes = []
    for name, text in texts_of(figure):
        try:
            if not text.get_visible():
                continue
            content = text.get_text()
            if not content or not content.strip():
                continue
            if text.get_alpha() == 0:
                continue
            bbox = text.get_window_extent(renderer=renderer)
        except Exception:  # 某些 artist 在未绘制时无法取包围盒
            continue
        if bbox.width <= 1 or bbox.height <= 1:
            continue
        boxes.append({
            "name": name,
            "text": content.strip().replace("\n", "⏎")[:42],
            "x0": bbox.x0, "y0": bbox.y0, "x1": bbox.x1, "y1": bbox.y1,
        })

    overlaps = []
    for i in range(len(boxes)):
        a = boxes[i]
        for j in range(i + 1, len(boxes)):
            b = boxes[j]
            dx = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
            dy = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
            if dx <= 0 or dy <= 0:
                continue
            area = dx * dy
            area_a = (a["x1"] - a["x0"]) * (a["y1"] - a["y0"])
            area_b = (b["x1"] - b["x0"]) * (b["y1"] - b["y0"])
            ratio = area / max(1.0, min(area_a, area_b))
            if area >= MIN_AREA_PX2 and ratio >= MIN_RATIO:
                overlaps.append({
                    "a": a["name"], "a_text": a["text"],
                    "b": b["name"], "b_text": b["text"],
                    "area_px2": round(area, 1), "ratio": round(ratio, 3),
                })

    outside = []
    if not tight:
        for box in boxes:
            if box["x0"] < allowed[0] or box["y0"] < allowed[1] or box["x1"] > allowed[2] or box["y1"] > allowed[3]:
                outside.append({"name": box["name"], "text": box["text"],
                                "bbox": [round(box["x0"], 1), round(box["y0"], 1), round(box["x1"], 1), round(box["y1"], 1)]})

    return {"size": [width, height], "allowed": [round(v, 1) for v in allowed], "tight": tight,
            "texts": len(boxes), "overlaps": overlaps, "outside": outside}


def main() -> None:
    parser = argparse.ArgumentParser(description="制图脚本的渲染期重叠审计")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    figures = collect_figures()
    if not figures:
        raise SystemExit("没有捕获到任何图：请确认脚本会调用 Figure.savefig。")

    results = {}
    total_overlaps = 0
    total_outside = 0
    for index, (script, figure, meta) in enumerate(figures, 1):
        # A closed figure can be detached from its pyplot canvas.
        canvas = FigureCanvasAgg(figure)
        canvas.draw()
        renderer = canvas.get_renderer()
        report = audit_figure(figure, renderer, meta.get("tight", False))
        key = f"{script}#{index}"
        results[key] = report
        total_overlaps += len(report["overlaps"])
        total_outside += len(report["outside"])

    if args.json:
        print(json.dumps({"figures": results, "overlaps": total_overlaps, "outside": total_outside},
                         ensure_ascii=False, indent=2))
    else:
        for key, report in results.items():
            flag = "OK " if not report["overlaps"] and not report["outside"] else "!! "
            mode = "tight" if report["tight"] else "画布"
            print(f"{flag}{key:<28} {report['size'][0]}×{report['size'][1]}  {mode}  文本 {report['texts']:>3}  "
                  f"重叠 {len(report['overlaps'])}  越界 {len(report['outside'])}")
            for item in report["overlaps"]:
                print(f"      · 重叠 {item['ratio']:.0%} ({item['area_px2']}px²)："
                      f"{item['a']} 「{item['a_text']}」 ⇄ {item['b']} 「{item['b_text']}」")
            for item in report["outside"]:
                print(f"      · 越界 {item['name']} 「{item['text']}」 bbox={item['bbox']}")
        print(f"\n合计：{len(results)} 张图，重叠 {total_overlaps} 处，越界 {total_outside} 处。")

    raise SystemExit(1 if (total_overlaps or total_outside) else 0)


if __name__ == "__main__":
    sys.exit(main())
