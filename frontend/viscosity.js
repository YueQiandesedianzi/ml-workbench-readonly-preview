"use strict";

const byId = (id) => document.getElementById(id);
const colors = ["#246450", "#965f38", "#3b6182"];
const symbols = ["●", "◆", "■"];
const numberFormat = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 5 });
const roles = { train: "训练", train_oof: "训练组折外（OOF）", dev: "开发", test: "封存测试", holdout: "留出" };
const families = { ridge: "Ridge", random_forest: "随机森林", gradient_boosting: "梯度提升", dummy_mean: "均值基线" };
const phases = [
  ["plan", "方案"], ["dataset", "数据与切分"], ["preprocessing", "实验 · 预处理"],
  ["algorithm", "实验 · 算法"], ["validation", "验证与结论"], ["decision", "决策"],
];

let comparison;
let runs = [];
const active = new Set();

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function formatNumber(value) {
  return Number.isFinite(value) ? numberFormat.format(value) : "—";
}

function formatValue(value) {
  if (Number.isFinite(value)) return formatNumber(value);
  if (typeof value === "string") return value;
  if (value === undefined || value === null) return "—";
  return JSON.stringify(value);
}

function metricValue(run, name) {
  return typeof run.metrics?.[name] === "number" ? run.metrics[name] : run.metrics?.[name]?.value;
}

function roleLabel(role) {
  return roles[role] || role || "未登记";
}

function textEntry(name, value, monospace = false) {
  const row = element("div");
  row.append(element("dt", name), element("dd"));
  if (monospace) row.lastElementChild.append(element("code", value));
  else row.lastElementChild.textContent = value;
  return row;
}

function prettyRound(run) {
  return `第 ${run.index + 1} 轮`;
}

function runLabel(run) {
  if (typeof run.label !== "string") return "";
  return run.label.replace(/^第\s*\d+\s*轮\s*[·：:–-]?\s*/, "");
}

function runMarker(run) {
  const marker = element("span", symbols[run.index % symbols.length]);
  marker.className = "series";
  marker.style.setProperty("--series-color", colors[run.index % colors.length]);
  marker.setAttribute("aria-hidden", "true");
  return marker;
}

function parentOf(run) {
  return runs.find((record) => record.round_id === run.parent_round_id);
}

function modelName(run) {
  return families[run.family] || runLabel(run) || run.family || "见运行记录";
}

function parameterText(params) {
  return Object.entries(params || {}).map(([key, value]) => `${key}=${formatValue(value)}`).join(" · ");
}

function algorithmChange(run) {
  const parent = parentOf(run);
  if (!parent) return "";
  if (parent.family !== run.family || parent.algorithm?.sha256 !== run.algorithm?.sha256) return "算法替换";
  if (parameterText(parent.params) !== parameterText(run.params)) return "参数调整";
  return "";
}

function phaseValues(run, phase) {
  const { dataset, protocol, comparison_role: scope } = comparison;
  switch (phase) {
    case "plan":
      return [formatValue(run.plan || run.hypothesis || run.changes?.["算法"] || modelName(run)), run.parent_round_id ? "沿用父轮验证协议" : "基线"];
    case "dataset":
      return [`${formatValue(dataset.rows)} 行 · ${formatValue(dataset.groups)} 组`, describeProtocol(protocol)];
    case "preprocessing":
      return [formatValue(run.preprocessing || comparison.preprocessing || "见复现配置")];
    case "algorithm":
      return [modelName(run), parameterText(run.params), algorithmChange(run)];
    case "validation":
      return [
        `RMSE ${formatNumber(metricValue(run, "rmse"))} · MAE ${formatNumber(metricValue(run, "mae"))}`,
        formatValue(run.conclusion || roleLabel(scope)),
      ];
    case "decision":
      return [formatValue(run.decision || "待记录")];
  }
}

function describeProtocol(protocol) {
  const strategy = ({ group: "分组", iid: "IID", temporal: "时间顺序" })[protocol.strategy] || formatValue(protocol.strategy);
  return Number.isFinite(protocol.folds) ? `${strategy} · ${protocol.folds} 折冻结` : strategy;
}

function drawWorkflow(selected) {
  const header = element("tr");
  const initial = element("th", "流程主干");
  initial.className = "stage";
  initial.scope = "col";
  header.append(initial);
  for (const run of selected) {
    const column = element("th");
    column.className = "round";
    column.scope = "col";
    const parent = parentOf(run);
    column.append(runMarker(run), element("strong", prettyRound(run)));
    column.append(element("small", runLabel(run) || modelName(run)));
    column.append(element("small", parent ? `来自${prettyRound(parent)}` : run.parent_round_id || "基线"));
    header.append(column);
  }
  if (!selected.length) header.append(element("th", "勾选轮次以横向对照"));
  byId("workflow-head").replaceChildren(header);
  const rows = phases.map(([id, label]) => {
    const row = element("tr");
    const stage = element("th");
    const stageName = element("span", label);
    stageName.className = "stage-name";
    stage.className = "stage trunk";
    stage.scope = "row";
    stage.append(stageName);
    row.append(stage);
    for (const run of selected) {
      const [main, secondary, change] = phaseValues(run, id);
      const cell = element("td");
      cell.className = change ? "slot changed" : "slot";
      const card = element("div");
      if (change) {
        const marker = element("small", change);
        marker.className = "change";
        card.append(marker);
      }
      card.append(main);
      if (secondary) card.append(element("small", secondary));
      cell.append(card);
      row.append(cell);
    }
    if (!selected.length) row.append(element("td"));
    return row;
  });
  byId("workflow-body").classList.toggle("has-rounds", selected.length > 0);
  byId("workflow-body").replaceChildren(...rows);
}

function drawMetrics(selected) {
  const rows = selected.map((run) => {
    const row = element("tr");
    const label = element("th");
    label.scope = "row";
    label.append(runMarker(run), prettyRound(run));
    row.append(label, element("td", formatNumber(metricValue(run, "rmse"))), element("td", formatNumber(metricValue(run, "mae"))));
    return row;
  });
  byId("metric-rows").replaceChildren(...rows);
  byId("metric-empty").hidden = selected.length > 0;
}

function axisRange(values) {
  let lo = values[0];
  let hi = values[0];
  for (const value of values) {
    lo = Math.min(lo, value);
    hi = Math.max(hi, value);
  }
  if (lo === hi) {
    const pad = Math.abs(lo) * 0.05 || 1;
    lo -= pad;
    hi += pad;
  }
  const estimate = (hi - lo) / 4;
  const order = 10 ** Math.floor(Math.log10(estimate));
  const step = [1, 2, 5, 10].map((value) => value * order).find((value) => value >= estimate);
  const start = Math.floor(lo / step) * step;
  const end = Math.ceil(hi / step) * step;
  const ticks = Array.from(
    { length: Math.round((end - start) / step) + 1 },
    (_, index) => Number((start + index * step).toPrecision(12)),
  );
  return { start, end, ticks };
}

function pointsOf(run) {
  if (!Array.isArray(run.predictions)) return [];
  return run.predictions.filter((point) => Number.isFinite(point?.y_true) && Number.isFinite(point?.y_pred));
}

function drawParity(selected) {
  const canvas = byId("parity-plot");
  const { width, height } = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const dpi = Math.min(window.devicePixelRatio || 1, 3);
  canvas.width = Math.round(width * dpi);
  canvas.height = Math.round(height * dpi);
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(dpi, dpi);
  const series = selected.map((run) => ({ run, points: pointsOf(run) })).filter((group) => group.points.length);
  if (!series.length) {
    byId("parity-caption").textContent = selected.length ? "所选轮次尚未生成逐样本预测。" : "勾选轮次以显示预测点。";
    ctx.fillStyle = "#4f6359";
    ctx.textAlign = "center";
    ctx.font = "14px system-ui, sans-serif";
    ctx.fillText(byId("parity-caption").textContent, width / 2, height / 2);
    return;
  }
  // Keep a common axis domain when a series is toggled.
  const values = runs.flatMap((run) => pointsOf(run).flatMap((point) => [point.y_true, point.y_pred]));
  const { start, end, ticks } = axisRange(values);
  const size = Math.min(width - 79, height - 58);
  const left = 58 + (width - 79 - size) / 2;
  const top = 14;
  const bottom = top + size;
  const right = left + size;
  const x = (value) => left + (value - start) * size / (end - start);
  const y = (value) => bottom - (value - start) * size / (end - start);
  function line(x1, y1, x2, y2, color, dash = []) {
    ctx.strokeStyle = color;
    ctx.setLineDash(dash);
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
    ctx.setLineDash([]);
  }
  ctx.font = "12px system-ui, sans-serif";
  ctx.textBaseline = "middle";
  ctx.fillStyle = "#324b40";
  for (const tick of ticks) {
    line(left, y(tick), right, y(tick), "#e3ece6");
    ctx.textAlign = "right";
    ctx.fillText(formatNumber(tick), left - 7, y(tick));
    ctx.textAlign = "center";
    ctx.fillText(formatNumber(tick), x(tick), bottom + 15);
  }
  line(left, bottom, right, bottom, "#324b40");
  line(left, top, left, bottom, "#324b40");
  line(left, bottom, right, top, "#6d8076", [5, 4]);
  const unit = comparison.dataset.unit ? `（${comparison.dataset.unit}）` : "";
  ctx.fillText("实测黏度" + unit, (left + right) / 2, bottom + 34);
  ctx.save();
  ctx.translate(left - 46, (top + bottom) / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.fillText("预测黏度" + unit, 0, 0);
  ctx.restore();
  for (const { run, points } of series) {
    const marker = run.index % symbols.length;
    ctx.strokeStyle = colors[run.index % colors.length];
    ctx.lineWidth = 1.35;
    for (const point of points) {
      const px = x(point.y_true);
      const py = y(point.y_pred);
      ctx.beginPath();
      if (marker === 0) ctx.arc(px, py, 3.5, 0, 2 * Math.PI);
      if (marker === 1) {
        ctx.moveTo(px, py - 4);
        ctx.lineTo(px + 4, py);
        ctx.lineTo(px, py + 4);
        ctx.lineTo(px - 4, py);
        ctx.closePath();
      }
      if (marker === 2) ctx.rect(px - 3, py - 3, 6, 6);
      ctx.stroke();
    }
  }
  const counts = series.map(({ run, points }) => `${prettyRound(run)} ${formatNumber(points.length)} 点`).join("，");
  byId("parity-caption").textContent = `${counts}。虚线为预测值等于实测值。`;
}

function renderSelected() {
  const selected = runs.filter((run) => active.has(run.index));
  drawWorkflow(selected);
  drawMetrics(selected);
  drawParity(selected);
}

function moduleDisclosure(algorithm) {
  const details = element("details");
  details.className = "module-source";
  const message = element("p");
  message.className = "muted";
  message.setAttribute("role", "status");
  const source = element("pre");
  source.tabIndex = 0;
  source.hidden = true;
  const code = element("code");
  source.append(code);
  details.append(element("summary", "查看归档源码"), message, source);
  let pending = false;
  details.addEventListener("toggle", async () => {
    if (!details.open || !source.hidden || pending) return;
    pending = true;
    message.textContent = "正在校验并读取归档源码…";
    try {
      const response = await fetch("/api/workbench/module-source", { cache: "no-store" });
      const payload = await response.json();
      if (!response.ok) {
        message.textContent = payload.error || "归档源码暂不可读。";
        return;
      }
      if (payload.sha256 !== String(algorithm.sha256).toLowerCase() || typeof payload.source !== "string") {
        message.textContent = "归档源码与此轮登记的模块记录不一致。";
        return;
      }
      code.textContent = payload.source;
      message.textContent = payload.path + " · 已核对 SHA-256";
      source.hidden = false;
    } catch {
      message.textContent = "未能读取归档源码。";
    } finally {
      pending = false;
    }
  });
  return details;
}

function renderEvidence() {
  const { dataset, protocol, paper, project, reproduction } = comparison;
  const scope = Object.entries(protocol.roles || {}).map(([key, value]) => `${roleLabel(key)} ${formatValue(value)}`).join(" · ");
  byId("project-record").replaceChildren(
    textEntry("项目 ID", formatValue(project.id), true),
    textEntry("目标列", formatValue(dataset.target), true),
    textEntry("数据 SHA-256", formatValue(dataset.sha256), true),
    textEntry("冻结协议 ID", formatValue(protocol.id), true),
    textEntry("切分策略", describeProtocol(protocol)),
    textEntry("分组列", formatValue(dataset.group_column), true),
    textEntry("切分种子", formatValue(protocol.seed)),
    textEntry("角色样本数", scope || "—"),
    textEntry("对比样本范围", roleLabel(comparison.comparison_role)),
  );
  const runRecords = runs.map((run) => {
    const section = element("details");
    const summary = element("summary", `${prettyRound(run)} · ${runLabel(run) || modelName(run)}`);
    const entries = element("dl");
    entries.className = "records";
    entries.append(
      textEntry("运行 ID", formatValue(run.id), true),
      textEntry("模型族", formatValue(run.family), true),
      textEntry("Git 提交", formatValue(run.git_commit), true),
      textEntry("执行参数", parameterText(run.params) || "—", true),
    );
    if (run.algorithm) entries.append(
      textEntry("算法模块", formatValue(run.algorithm.path), true),
      textEntry("模块 SHA-256", formatValue(run.algorithm.sha256), true),
    );
    if (run.dev_metrics) {
      const dev = { metrics: run.dev_metrics };
      entries.append(textEntry("开发留出误差", `RMSE ${formatNumber(metricValue(dev, "rmse"))} · MAE ${formatNumber(metricValue(dev, "mae"))}`));
    }
    section.append(summary, entries);
    if (run.algorithm) {
      section.open = true;
      section.append(moduleDisclosure(run.algorithm));
    }
    return section;
  });
  byId("run-records").replaceChildren(...runRecords);
  if (paper?.title || paper?.doi) {
    const node = byId("project-provenance");
    node.append("数据来源 · ");
    const linkText = paper.title || paper.doi;
    let url;
    try {
      url = new URL(paper.url || `https://doi.org/${paper.doi}`);
    } catch {
      url = null;
    }
    if (url?.protocol === "https:") {
      const link = element("a", linkText);
      link.href = url.href;
      node.append(link);
    } else {
      node.append(linkText);
    }
  }
  if (reproduction?.sha256) {
    byId("package-record").replaceChildren(
      textEntry("文件", formatValue(reproduction.filename), true),
      textEntry("SHA-256", reproduction.sha256, true),
    );
  }
}

function renderProject(payload) {
  comparison = payload.comparison;
  runs = comparison.runs.map((run, index) => ({ ...run, index }));
  byId("project-title").textContent = comparison.project.name || "PU 黏度实验对比";
  const { dataset, protocol } = comparison;
  byId("dataset-summary").replaceChildren(
    textEntry("样本数", formatValue(dataset.rows)),
    textEntry("分组数", formatValue(dataset.groups)),
    textEntry("预测目标", dataset.unit ? `黏度（${dataset.unit}）` : "黏度"),
    textEntry("冻结验证", describeProtocol(protocol)),
  );
  byId("round-choices").append(...runs.map((run) => {
    const label = element("label");
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.checked = true;
    active.add(run.index);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) active.add(run.index);
      else active.delete(run.index);
      renderSelected();
    });
    label.append(checkbox, runMarker(run), prettyRound(run));
    return label;
  }));
  byId("evaluation-scope").textContent = `对比范围：${roleLabel(comparison.comparison_role)}`;
  byId("metric-unit").textContent = dataset.unit ? `单位 ${dataset.unit}，数值越低误差越小。` : "数值越低误差越小。";
  byId("package-link").hidden = !payload.reproduction_available;
  byId("package-status").textContent = payload.reproduction_available ? "可从页首下载。提供本项目的已登记复现材料。" : "复现包尚未就绪。";
  renderEvidence();
  byId("load-state").hidden = true;
  byId("project-content").hidden = false;
  renderSelected();
}

async function loadProject() {
  byId("reload").hidden = true;
  byId("load-message").textContent = "正在读取已生成的项目交付物…";
  try {
    const response = await fetch("/api/workbench/comparison", { cache: "no-store" });
    const payload = await response.json();
    if (!response.ok || !payload.ready) {
      byId("load-message").textContent = payload.message || payload.error || "项目交付物暂不可读。";
      byId("reload").hidden = false;
      return;
    }
    renderProject(payload);
  } catch {
    byId("load-message").textContent = "未能读取项目交付物，请确认本机工作台服务已启动。";
    byId("reload").hidden = false;
  }
}

byId("reload").addEventListener("click", loadProject);
window.addEventListener("resize", () => {
  if (comparison && !byId("project-content").hidden) drawParity(runs.filter((run) => active.has(run.index)));
});
loadProject();
