"use strict";

const byId = (id) => document.getElementById(id);
const numberFormat = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 7 });
const percentFormat = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 2 });
const palettes = {
  green: ["#246450", "#965f38", "#3b6182", "#824d72", "#78601b"],
  blue: ["#265b91", "#795083", "#ab541b", "#246451", "#9a3f51"],
  ink: ["#38443f", "#30578f", "#14868a", "#915232", "#80547f"],
};
const markers = ["circle", "square", "diamond", "triangle", "cross"];
const symbols = { circle: "●", square: "■", diamond: "◆", triangle: "▲", cross: "✚" };
const andradeModule = "workbench/algorithms/andrade.py";
const fullCurveModule = "workbench/algorithms/andrade_full_curve.py";
const developmentFocus = "C_MLQ_4";
const roles = { train: "训练", train_oof: "训练组折外（OOF）", dev: "开发留出", test: "封存测试" };
const phases = {
  plan: "方案",
  dataset: "数据与切分",
  preprocessing: "预处理",
  algorithm: "算法",
  evaluation: "评价与证据",
  decision: "结论与决策",
};
const plotTitles = {
  parity: "实测与预测",
  residual: "残差散点",
  "residual-distribution": "残差分布",
  temperature: "配方实测与预测曲线",
  "temperature-residual": "配方温度残差",
};
const active = new Set();
const tabs = [...document.querySelectorAll(".tabs [role=tab]")];
let comparison;
let runs = [];
let inspected;

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function formatNumber(value) {
  return Number.isFinite(value) ? numberFormat.format(value) : "—";
}

function formatMetric(value) {
  return Number.isFinite(value) ? value.toFixed(3) : "—";
}

function formatValue(value) {
  if (typeof value === "number") return formatNumber(value);
  if (Array.isArray(value)) return value.length ? value.join("、") : "—";
  return value === undefined || value === null || value === "" ? "—" : String(value);
}

function roleLabel(role) {
  return roles[role] || formatValue(role);
}

function roundName(run) {
  return `第 ${run.index + 1} 轮`;
}

function modelName(run) {
  return run.label?.replace(/^第\s*\d+\s*轮\s*[·：:–-]?\s*/, "") || run.family || "算法";
}

function parameterText(params = {}) {
  return Object.entries(params).map(([name, value]) => `${name}=${formatValue(value)}`).join(" · ") || "—";
}

function colorOf(run) {
  const colors = palettes[byId("chart-palette").value];
  return colors[run.index % colors.length];
}

function markerOf(run) {
  const marker = byId("chart-marker").value;
  return marker === "series" ? markers[run.index % markers.length] : marker;
}

function roundMarker(run) {
  const marker = element("span", symbols[markerOf(run)]);
  marker.className = "series";
  marker.dataset.run = run.index;
  marker.style.setProperty("--series-color", colorOf(run));
  marker.setAttribute("aria-hidden", "true");
  return marker;
}

function textEntry(name, value, monospace = false) {
  const row = element("div");
  const description = element("dd");
  description.append(monospace ? element("code", value) : document.createTextNode(value));
  row.append(element("dt", name), description);
  return row;
}

function fillSelect(select, items, selected) {
  select.replaceChildren(...items.map(([value, label]) => {
    const option = element("option", label);
    option.value = value;
    return option;
  }));
  if (items.some(([value]) => value === selected)) select.value = selected;
}

function describeProtocol(protocol) {
  const strategy = ({ group: "按配方分组", iid: "IID", temporal: "时间顺序" })[protocol.strategy] || formatValue(protocol.strategy);
  return `${strategy} · ${formatValue(protocol.folds)} 折冻结`;
}

function targetChange(run) {
  const changes = run.changes;
  if (!changes || Array.isArray(changes)) return null;
  return changes["目标变换"] || changes.target_transform || run.target_transform || null;
}

function isAndrade(run) {
  return usesFullCurves(run) || run.algorithm?.path?.replace(/^source\//, "") === andradeModule;
}

function usesFullCurves(run) {
  return run.algorithm?.path?.replace(/^source\//, "") === fullCurveModule;
}

function parentOf(run) {
  return runs.find((item) => item.round_id === run.parent_round_id);
}

function allSelected() {
  return runs.filter((run) => active.has(run.index));
}

function phaseValues(run, phase) {
  const parent = parentOf(run);
  const andrade = isAndrade(run);
  switch (phase) {
    case "plan":
      return [
        run.plan || `比较${modelName(run)}`,
        parent ? `从${roundName(parent)}分支` : "建立基线",
      ];
    case "dataset":
      return [`${comparison.dataset.rows} 个测点 · ${comparison.dataset.groups} 个配方`, describeProtocol(comparison.protocol)];
    case "preprocessing":
      if (usesFullCurves(run)) return ["完整原始曲线拟合 A 和 B", "仅读取当前训练折的配方", "曲线输入"];
      if (andrade) return ["五个登记点拟合 A 和 B", "仅使用当前训练折的配方", "曲线建模"];
      return [
        targetChange(run) ? "目标取自然对数" : "目标保留原量纲",
        targetChange(run) ? "预测后取指数还原 Pa·s" : "特征预处理在训练折拟合",
        targetChange(run) ? "目标变换" : "",
      ];
    case "algorithm":
      return [
        !andrade && targetChange(run) ? "随机森林" : modelName(run),
        usesFullCurves(run) ? "沿用父轮 GPR 和黏度重建设置" : parameterText(run.params),
        (andrade && !usesFullCurves(run)) || (parent && !targetChange(run) && run.family !== parent.family) ? "算法替换" : "",
      ];
    case "evaluation":
      return [
        `开发 RMSE ${formatMetric(run.dev_metrics?.rmse)}`,
        `折外 MAE ${formatMetric(run.metrics?.mae)}`,
      ];
    case "decision":
      return [run.decision || (andrade ? "比较低温预测误差" : targetChange(run) ? "对照目标变换的影响" : "保留为对照"),
        "沿用同一验证协议"];
    default:
      return ["—"];
  }
}

function inspectStep(run, phase) {
  const current = document.activeElement;
  const selectedCard = current?.closest(".workflow")?.contains(current);
  inspected = { run, phase };
  drawWorkflow(allSelected());
  renderInspector();
  if (selectedCard) {
    byId(`node-${run.index}-${phase}`)?.focus({ preventScroll: true });
  }
}

function drawWorkflow(selected) {
  const header = element("tr");
  const initial = element("th", "流程主干");
  initial.scope = "col";
  initial.className = "stage";
  header.append(initial);
  for (const run of selected) {
    const column = element("th");
    column.scope = "col";
    column.className = `round${inspected?.run === run ? " selected-round" : ""}`;
    const parent = parentOf(run);
    column.append(roundMarker(run), element("strong", roundName(run)), element("small", modelName(run)),
      element("small", parent ? `来自${roundName(parent)}` : "基线"));
    header.append(column);
  }
  byId("workflow-head").replaceChildren(header);

  const rows = Object.entries(phases).map(([phase, title]) => {
    const row = element("tr");
    const stage = element("th");
    stage.scope = "row";
    stage.className = "stage trunk";
    const stageName = element("span", title);
    stageName.className = "stage-name";
    stage.append(stageName);
    row.append(stage);
    for (const run of selected) {
      const [description, detail, change] = phaseValues(run, phase);
      const cell = element("td");
      cell.className = `slot${change ? " changed" : ""}`;
      const card = element("div");
      if (change) {
        const note = element("small", change);
        note.className = "change";
        card.append(note);
      }
      const button = element("button", description);
      button.type = "button";
      button.id = `node-${run.index}-${phase}`;
      button.className = "node-button";
      button.setAttribute("aria-controls", "inspect-fields");
      button.setAttribute("aria-pressed", String(inspected?.run === run && inspected.phase === phase));
      button.addEventListener("click", () => inspectStep(run, phase));
      card.append(button, element("small", detail));
      cell.append(card);
      row.append(cell);
    }
    return row;
  });
  byId("workflow-body").classList.toggle("has-rounds", selected.length > 0);
  byId("workflow-body").replaceChildren(...rows);
}

function renderInspector() {
  const { run, phase } = inspected || {};
  const fields = byId("inspect-fields");
  fields.replaceChildren();
  byId("inspect-title").textContent = phases[phase] || "建模步骤";
  byId("inspect-round").textContent = run ? roundName(run) : "";
  if (!run) {
    byId("inspect-description").textContent = "勾选轮次以查看积木设置。";
    return;
  }
  const [description] = phaseValues(run, phase);
  byId("inspect-description").textContent = description;
  const values = element("dl");
  values.className = "records";
  const { protocol, dataset } = comparison;
  switch (phase) {
    case "plan":
      values.append(textEntry("父轮", parentOf(run) ? roundName(parentOf(run)) : "基线"),
        textEntry("本轮变更", run.changes?.["曲线建模"] || targetChange(run) || run.changes?.["算法"] || modelName(run)));
      break;
    case "dataset":
      values.append(textEntry("分组列", formatValue(dataset.group_column), true),
        textEntry("冻结协议 ID", formatValue(protocol.id), true),
        textEntry("训练／开发／测试", `${protocol.roles?.train} / ${protocol.roles?.dev} / ${protocol.roles?.test}`));
      break;
    case "preprocessing":
      if (isAndrade(run)) {
        values.append(textEntry("训练范围", usesFullCurves(run) ? "只读取当前训练折配方的完整原始曲线" : "当前训练折配方的五个登记点"),
          textEntry("曲线建模", run.changes?.["曲线建模"] || "用配方和温度重建 Andrade 黏度曲线"),
          textEntry("输出", "预测黏度（Pa·s）"));
        break;
      }
      values.append(textEntry("数值特征", "中位数填补、标准化"), textEntry("类别特征", "众数填补、独热编码"),
        textEntry("训练范围", "在每个训练折内拟合"), textEntry("目标变换", targetChange(run) || "原始黏度"),
        textEntry("输出", "预测黏度（Pa·s）"));
      break;
    case "algorithm":
      values.append(textEntry("模型", modelName(run)), textEntry("参数", parameterText(run.params), true),
        textEntry("Git 提交", formatValue(run.git_commit), true));
      if (isAndrade(run) && run.changes?.["曲线建模"]) values.append(textEntry("黏度重建", run.changes["曲线建模"]));
      if (run.changes?.["理化描述符"]) values.append(textEntry("理化描述符", formatValue(run.changes["理化描述符"])));
      if (run.algorithm?.path) values.append(textEntry("算法模块", run.algorithm.path, true));
      break;
    case "evaluation":
      values.append(textEntry("折外 RMSE / MAE", `${formatMetric(run.metrics?.rmse)} / ${formatMetric(run.metrics?.mae)} Pa·s`),
        textEntry("开发 RMSE / MAE", `${formatMetric(run.dev_metrics?.rmse)} / ${formatMetric(run.dev_metrics?.mae)} Pa·s`));
      break;
    case "decision":
      values.append(textEntry("验证协议 ID", formatValue(protocol.id), true),
        textEntry("评分单位", formatValue(dataset.unit)));
      break;
  }
  fields.append(values);
  if (phase === "algorithm" && run.algorithm) fields.append(moduleDisclosure(run));
  if (phase === "evaluation" || phase === "decision") {
    const button = element("button", "查看配方结果");
    button.type = "button";
    button.className = "action";
    button.addEventListener("click", () => {
      byId("diagnosis-round").value = String(run.index);
      populateResultGroups(byId("result-group").value || undefined);
      activateTab("results", true);
    });
    fields.append(button);
  }
}

function roleData(role) {
  return comparison.diagnostics?.roles?.[role];
}

function resultRole() {
  return byId("result-role").value || comparison.comparison_role;
}

function runForResult(run, role = resultRole()) {
  return roleData(role)?.runs?.[run?.round_id];
}

function resultMetrics(run) {
  return runForResult(run)?.metrics || (resultRole() === "dev" ? run.dev_metrics : run.metrics) || {};
}

function diagnosisRun() {
  return runs[Number(byId("diagnosis-round").value)];
}

function observationsByRole(role) {
  return (roleData(role)?.observations || []).map((observation) => ({ ...observation, role }));
}

function pointsFor(run, group) {
  const role = resultRole();
  const recorded = runForResult(run, role);
  const observations = observationsByRole(role);
  if (!recorded && role === comparison.comparison_role && !group) return run.predictions || [];
  const byRow = new Map(observations.map((row) => [row.row_id, row]));
  return (recorded?.predictions || []).flatMap((point) => {
    const observation = byRow.get(point.row_id);
    if (!observation || (group && observation.group_id !== group)) return [];
    return [{ ...observation, ...point, residual: observation.y_true - point.y_pred }];
  });
}

function populateResultGroups(previous) {
  const observations = observationsByRole(resultRole());
  const ranked = runForResult(diagnosisRun() || runs[0])?.groups || [];
  const groups = ranked.length ? ranked.map(({ group_id }) => group_id)
    : [...new Set(observations.map(({ group_id }) => group_id))];
  const focus = resultRole() === "dev" && groups.includes(developmentFocus) ? developmentFocus : groups[0];
  fillSelect(byId("result-group"), [["", "全部配方"], ...groups.map((group) => [group, group])], previous ?? focus);
  byId("result-group").disabled = !groups.length;
}

function drawMetrics(selected) {
  const rows = selected.map((run) => {
    const row = element("tr");
    const label = element("th");
    label.scope = "row";
    label.append(roundMarker(run), roundName(run));
    const scores = resultMetrics(run);
    row.append(label, ...["rmse", "mae", "median_ae", "r2"].map((metric) => element("td", formatMetric(scores[metric]))));
    return row;
  });
  byId("metric-rows").replaceChildren(...rows);
  byId("metric-empty").hidden = rows.length > 0;

  const group = byId("result-group").value;
  const groups = runForResult(diagnosisRun() || runs[0])?.groups || [];
  const top = groups[0];
  const role = resultRole();
  const trainMax = roleData("train_oof")?.max_observed;
  const exceedsTrain = top && role === "dev" && top.max_observed > trainMax;
  byId("group-summary").textContent = top ?
    `${top.group_id} 贡献 ${percentFormat.format(top.sse_share)} 的平方误差，实测最高 ${formatNumber(top.max_observed)} Pa·s。`
      + (exceedsTrain ? `训练组实测上限为 ${formatNumber(trainMax)} Pa·s。` : "") :
    "当前范围没有逐配方误差记录。";
  const selectedGroup = groups.find((record) => record.group_id === group);
  const extreme = selectedGroup?.max_abs_error;
  const details = [];
  if (extreme) details.push(
    textEntry("误差最大的测点", `${formatNumber(extreme.temperature_c)} °C`),
    textEntry("该点实测 / 预测", `${formatNumber(extreme.y_true)} / ${formatNumber(extreme.y_pred)} Pa·s`),
    textEntry("仅其余配方的 RMSE", `${formatMetric(selectedGroup.rmse_without_group)} Pa·s`),
  );
  byId("group-record").replaceChildren(...details);
  byId("group-rows").replaceChildren(...groups.map((record) => {
    const row = element("tr");
    const label = element("th");
    label.scope = "row";
    const button = element("button", record.group_id);
    button.type = "button";
    button.className = "node-button";
    button.setAttribute("aria-pressed", String(record.group_id === group));
    button.addEventListener("click", () => {
      byId("result-group").value = record.group_id;
      const chartType = byId("result-choice");
      if (chartType.value !== "temperature-residual") chartType.value = "temperature";
      renderResults();
      [...byId("group-rows").querySelectorAll("button")].find((item) => item.textContent === record.group_id)?.focus();
    });
    label.append(button);
    const share = record.sse_share > 0 && record.sse_share < .00005 ? "<0.01%" : percentFormat.format(record.sse_share);
    row.append(label, element("td", formatMetric(record.rmse)), element("td", share));
    return row;
  }));
  const count = roleData(role)?.rows || observationsByRole(role).length;
  byId("evaluation-scope").textContent = [roleLabel(role), count ? `${count} 点` : "", group].filter(Boolean).join(" · ");
}

function axisRange(values) {
  const finite = values.filter(Number.isFinite);
  if (!finite.length) return { start: 0, end: 1, ticks: [0, .25, .5, .75, 1] };
  let start = Math.min(...finite);
  let end = Math.max(...finite);
  if (start === end) {
    const pad = Math.abs(start) * .05 || 1;
    start -= pad;
    end += pad;
  }
  const estimate = (end - start) / 4;
  const order = 10 ** Math.floor(Math.log10(estimate));
  const step = [1, 2, 5, 10].map((candidate) => candidate * order).find((value) => value >= estimate);
  start = Math.floor(start / step) * step;
  end = Math.ceil(end / step) * step;
  const ticks = Array.from({ length: Math.round((end - start) / step) + 1 }, (_, index) => start + index * step);
  return { start, end, ticks };
}

function line(ctx, x1, y1, x2, y2, color, dash = []) {
  ctx.beginPath();
  ctx.setLineDash(dash);
  ctx.strokeStyle = color;
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.stroke();
  ctx.setLineDash([]);
}

function mark(ctx, x, y, color, shape, size) {
  ctx.beginPath();
  if (shape === "square") {
    ctx.rect(x - size, y - size, size * 2, size * 2);
  } else if (shape === "diamond") {
    ctx.moveTo(x, y - size);
    ctx.lineTo(x + size, y);
    ctx.lineTo(x, y + size);
    ctx.lineTo(x - size, y);
    ctx.closePath();
  } else if (shape === "triangle") {
    ctx.moveTo(x, y - size);
    ctx.lineTo(x + size, y + size);
    ctx.lineTo(x - size, y + size);
    ctx.closePath();
  } else if (shape === "cross") {
    ctx.rect(x - size, y - size / 3, size * 2, size * 2 / 3);
    ctx.rect(x - size / 3, y - size, size * 2 / 3, size * 2);
  } else {
    ctx.arc(x, y, size, 0, Math.PI * 2);
  }
  ctx.fillStyle = color;
  ctx.fill();
}

function plotFrame(canvas, xAxis, yAxis, { xLabel = "", yLabel = "", xLabelOf = formatNumber,
  yLabelOf = formatNumber, wideLeft = false, equal = false, grid = true } = {}) {
  const { width, height } = canvas.getBoundingClientRect();
  if (width < 120 || height < 120) return null;
  const dpi = Math.min(window.devicePixelRatio || 1, 3);
  canvas.width = Math.round(width * dpi);
  canvas.height = Math.round(height * dpi);
  const ctx = canvas.getContext("2d");
  ctx.scale(dpi, dpi);
  const leftMargin = wideLeft ? 112 : 62;
  const size = Math.min(width - leftMargin - 18, height - 55);
  const left = equal ? leftMargin + (width - leftMargin - 18 - size) / 2 : leftMargin;
  const right = equal ? left + size : width - 18;
  const top = 13;
  const bottom = equal ? top + size : height - 42;
  const x = (value) => left + (value - xAxis.start) * (right - left) / (xAxis.end - xAxis.start);
  const y = (value) => bottom - (value - yAxis.start) * (bottom - top) / (yAxis.end - yAxis.start);
  const axisColor = "#61726a";
  const gridColor = "#e2e9e2";
  ctx.fillStyle = axisColor;
  ctx.font = "11px system-ui";
  ctx.textAlign = "center";
  for (const tick of xAxis.ticks) {
    if (grid) line(ctx, x(tick), top, x(tick), bottom, gridColor);
    ctx.fillText(xLabelOf(tick), x(tick), bottom + 15);
  }
  ctx.textAlign = "right";
  for (const tick of yAxis.ticks) {
    if (grid) line(ctx, left, y(tick), right, y(tick), gridColor);
    ctx.fillText(yLabelOf(tick), left - 6, y(tick) + 4);
  }
  line(ctx, left, top, left, bottom, axisColor);
  line(ctx, left, bottom, right, bottom, axisColor);
  ctx.textAlign = "center";
  if (xLabel) ctx.fillText(xLabel, (left + right) / 2, bottom + 34);
  if (yLabel) {
    ctx.save();
    ctx.translate(14, (top + bottom) / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.fillText(yLabel, 0, 0);
    ctx.restore();
  }
  return { ctx, x, y, left, right, top, bottom };
}

function blankPlot(canvas, text) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const dpi = Math.min(window.devicePixelRatio || 1, 3);
  canvas.width = width * dpi;
  canvas.height = height * dpi;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpi, dpi);
  ctx.font = "14px system-ui";
  ctx.fillStyle = "#52675c";
  ctx.textAlign = "center";
  ctx.fillText(text, width / 2, height / 2);
}

function chartStyle() {
  return {
    palette: byId("chart-palette").value,
    marker: byId("chart-marker").value,
    point_size: Number(byId("chart-point-size").value),
    x_label: byId("chart-x-label").value.trim(),
    y_label: byId("chart-y-label").value.trim(),
    grid: byId("chart-grid").checked,
    reference: byId("chart-reference").checked,
  };
}

function drawResultPlot(selected) {
  const group = byId("result-group").value;
  const mode = byId("result-choice").value;
  const canvas = byId("parity-plot");
  const caption = byId("parity-caption");
  const style = chartStyle();
  const temp = mode.startsWith("temperature");
  const residual = mode.endsWith("residual");
  const parity = mode === "parity";
  const measured = observationsByRole(resultRole()).filter((point) => !group || point.group_id === group);
  const series = selected.map((run) => ({ run, points: pointsFor(run, group) })).filter((item) => item.points.length);
  byId("results-title").textContent = plotTitles[mode];
  if (!series.length) {
    caption.textContent = "当前范围没有所选轮次的预测点。";
    blankPlot(canvas, caption.textContent);
    return;
  }
  const fullSeries = runs.flatMap((run) => pointsFor(run, group));
  if (mode === "residual-distribution") {
    drawResidualDistribution(canvas, caption, series, fullSeries, style);
    return;
  }
  const xValue = (point) => temp ? point.temperature_c : point.y_true;
  const yValue = (point) => residual ? point.y_true - point.y_pred : point.y_pred;
  const xValues = [...fullSeries.map(xValue), ...measured.map(xValue)];
  const yValues = [...fullSeries.map(yValue), ...(residual ? [0] : measured.map((point) => point.y_true))];
  const xAxis = axisRange(parity ? [...xValues, ...yValues] : xValues);
  const yAxis = parity ? xAxis : axisRange(yValues);
  const unit = comparison.dataset.unit || "Pa·s";
  const plot = plotFrame(canvas, xAxis, yAxis, {
    xLabel: style.x_label || (temp ? "实测温度（°C）" : `实测黏度（${unit}）`),
    yLabel: style.y_label || (residual ? `残差 = 实测 − 预测（${unit}）` : `${parity ? "预测" : ""}黏度（${unit}）`),
    equal: parity, grid: style.grid,
  });
  if (!plot) return;
  const { ctx, x, y, left, right, top, bottom } = plot;
  if (style.reference && residual) line(ctx, left, y(0), right, y(0), "#aa907a", [5, 4]);
  if (style.reference && parity) line(ctx, left, bottom, right, top, "#889e92", [5, 4]);
  function drawPoints(points, yOf, color, marker, size) {
    const ordered = points.filter((point) => Number.isFinite(xValue(point)) && Number.isFinite(yOf(point)))
      .sort((a, b) => xValue(a) - xValue(b));
    if (temp && group) {
      ordered.slice(1).forEach((point, index) => {
        const previous = ordered[index];
        line(ctx, x(xValue(previous)), y(yOf(previous)), x(xValue(point)), y(yOf(point)), color);
      });
    }
    for (const point of ordered) mark(ctx, x(xValue(point)), y(yOf(point)), color, marker, size);
  }
  if (temp && !residual) drawPoints(measured, (point) => point.y_true, "#26382e", "circle", 3);
  ctx.globalAlpha = .78;
  for (const { run, points } of series) drawPoints(points, yValue, colorOf(run), markerOf(run), style.point_size);
  ctx.globalAlpha = 1;
  const counts = series.map(({ run, points }) => `${roundName(run)} ${points.length} 点`).join("，");
  const notes = temp && !residual ? "深色圆点为实测值。" : residual ? "正值表示低估黏度。" : "虚线为预测值等于实测值。";
  caption.textContent = `${group ? `${group} · ` : ""}${counts}。${style.reference || !parity ? notes : ""}`;
}

function drawResidualDistribution(canvas, caption, series, fullSeries, style) {
  const errors = (points) => points.map((point) => point.y_true - point.y_pred).filter(Number.isFinite);
  const range = axisRange([0, ...errors(fullSeries)]);
  const bins = 12;
  const step = (range.end - range.start) / bins;
  function binCounts(points) {
    const counts = Array(bins).fill(0);
    for (const value of errors(points)) counts[Math.min(bins - 1, Math.max(0, Math.floor((value - range.start) / step)))] += 1;
    return counts;
  }
  const counts = series.map(({ run, points }) => ({ run, values: binCounts(points) }));
  const yAxis = axisRange([0, ...counts.flatMap(({ values }) => values)]);
  const plot = plotFrame(canvas, range, yAxis, {
    xLabel: style.x_label || "残差 = 实测 − 预测（Pa·s）",
    yLabel: style.y_label || "测点数",
    grid: style.grid,
  });
  if (!plot) return;
  const { ctx, x, y, top, bottom } = plot;
  if (style.reference) line(ctx, x(0), top, x(0), bottom, "#aa907a", [5, 4]);
  const width = (x(range.start + step) - x(range.start) - 2) / counts.length;
  counts.forEach(({ run, values }, seriesIndex) => {
    ctx.fillStyle = colorOf(run);
    values.forEach((count, index) => {
      if (!count) return;
      const barX = x(range.start + index * step) + seriesIndex * width;
      ctx.fillRect(barX, y(count), width, y(0) - y(count));
    });
  });
  caption.textContent = "所选轮次使用相同分箱。正残差表示低估黏度。";
}

function drawMeasurementDetails(selected) {
  const group = byId("result-group").value;
  const observations = observationsByRole(resultRole()).filter(({ group_id }) => group_id === group)
    .sort((a, b) => a.temperature_c - b.temperature_c);
  const disclosure = byId("measurement-details");
  disclosure.hidden = !group || !observations.length;
  const lowest = byId("lowest-temperature");
  lowest.hidden = disclosure.hidden || !selected.length;
  if (disclosure.hidden) return;
  const columns = selected.map((run) => new Map(pointsFor(run, group).map((point) => [point.row_id, point.y_pred])));
  const headers = ["实测温度（°C）", "实测（Pa·s）", ...selected.map((run) => `${roundName(run)}预测（Pa·s）`)];
  byId("measurement-head").replaceChildren(...headers.map((value) => {
    const header = element("th", value);
    header.scope = "col";
    return header;
  }));
  byId("measurement-rows").replaceChildren(...observations.map((row) => {
    const line = element("tr");
    const temperature = element("th", formatNumber(row.temperature_c));
    temperature.scope = "row";
    temperature.title = row.sample_id || row.row_id;
    line.append(temperature, element("td", formatNumber(row.y_true)),
      ...columns.map((values) => element("td", formatNumber(values.get(row.row_id)))));
    return line;
  }));
  if (lowest.hidden) return;
  byId("lowest-temperature-value").textContent = group;
  const fullIndex = selected.findIndex(usesFullCurves);
  const parentIndex = selected.findIndex((run) => run.round_id === selected[fullIndex]?.parent_round_id);
  byId("lowest-temperature-points").replaceChildren(...observations.slice(0, 2).map((observed) => {
    const table = element("table");
    table.className = "metrics group-metrics";
    const label = `${formatNumber(observed.temperature_c)} °C · 实测 ${formatNumber(observed.y_true)} Pa·s`;
    table.append(element("caption", label));
    const heading = element("tr");
    for (const text of ["轮次", "预测（Pa·s）", "绝对误差（Pa·s）"]) {
      const header = element("th", text);
      header.scope = "col";
      heading.append(header);
    }
    const head = element("thead");
    head.append(heading);
    table.append(head);
    const body = element("tbody");
    const predictions = columns.map((values) => values.get(observed.row_id));
    const errors = predictions.map((prediction) => Math.abs(prediction - observed.y_true));
    body.append(...selected.map((run, index) => {
      const row = element("tr");
      const name = element("th");
      name.scope = "row";
      name.append(roundMarker(run), roundName(run));
      row.append(name, element("td", formatNumber(predictions[index])), element("td", formatNumber(errors[index])));
      return row;
    }));
    table.append(body);
    const point = element("div");
    point.className = "metric-scroll low-temperature-point";
    point.append(table);
    const difference = errors[fullIndex] - errors[parentIndex];
    if (Number.isFinite(difference)) {
      const change = difference === 0 ? "持平" : `${difference < 0 ? "降低" : "增加"} ${formatNumber(Math.abs(difference))} Pa·s`;
      const summary = element("p", `${roundName(selected[fullIndex])}较${roundName(selected[parentIndex])}的绝对误差${change}。`);
      summary.className = "muted";
      point.append(summary);
    }
    return point;
  }));
}

function drawOverview(selected) {
  const canvas = byId("comparison-plot");
  const caption = byId("comparison-caption");
  if (!byId("comparison-overview").open) return;
  const results = selected.map((run) => ({ run, scores: resultMetrics(run) })).filter(({ scores }) => Number.isFinite(scores.rmse));
  if (!results.length) {
    caption.textContent = "当前范围没有所选轮次的可比较指标。";
    blankPlot(canvas, caption.textContent);
    return;
  }
  const styles = chartStyle();
  const xAxis = { start: -.5, end: results.length - .5, ticks: results.map((_, index) => index) };
  const allScores = runs.map(resultMetrics);
  const yAxis = axisRange([0, ...allScores.flatMap((score) => [score.rmse, score.mae])]);
  const plot = plotFrame(canvas, xAxis, yAxis, {
    xLabelOf: (index) => roundName(results[index].run), yLabel: "误差（Pa·s）", grid: styles.grid,
  });
  if (!plot) return;
  const { ctx, x, y, left, right } = plot;
  const width = Math.min(30, (right - left) / results.length / 4);
  results.forEach(({ run, scores }, index) => {
    const color = colorOf(run);
    ctx.fillStyle = color;
    ctx.fillRect(x(index) - width - 2, y(scores.rmse), width, y(0) - y(scores.rmse));
    if (Number.isFinite(scores.mae)) {
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.strokeRect(x(index) + 2, y(scores.mae), width, y(0) - y(scores.mae));
      ctx.lineWidth = 1;
    }
  });
  const pair = pairedResiduals();
  const shown = new Set(results.map(({ run }) => run.round_id));
  const annotations = pair && resultRole() === pair.role && shown.has(pair.before) && shown.has(pair.after)
    && pair.highlighted_group_ids?.length ? `平方误差增量居前的配方为 ${pair.highlighted_group_ids.join("、")}。` : "";
  caption.textContent = `${roleLabel(resultRole())} · 实心为 RMSE，空心为 MAE。显示${results.map(({ run }) => roundName(run)).join("、")}。${annotations}`;
}

function pairedResiduals() {
  const pair = comparison?.diagnostics?.paired_residuals || comparison?.diagnostics?.andrade_pair;
  return pair?.role === "train_oof" && pair.groups?.length ? pair : null;
}

function signedNumber(value) {
  return Number.isFinite(value) && value > 0 ? `+${formatNumber(value)}` : formatNumber(value);
}

function showPairedResiduals(groupId, focusHeading = false) {
  const pair = pairedResiduals();
  if (!pair) return;
  const pairedRuns = runs.filter((run) => [pair.before, pair.after].includes(run.round_id));
  if (pairedRuns.length !== 2) return;
  active.clear();
  pairedRuns.forEach((run) => active.add(run.index));
  syncRoundChoices();
  byId("result-role").value = pair.role;
  byId("diagnosis-round").value = String(pairedRuns.at(-1).index);
  populateResultGroups(groupId || pair.highlighted_group_ids?.[0] || pair.groups[0].group_id);
  byId("result-choice").value = "temperature-residual";
  byId("comparison-overview").open = true;
  renderRounds();
  if (focusHeading) byId("paired-title").focus();
}

function addPairedRow(values, positiveIndex) {
  const row = element("tr");
  const name = element("th", values[0]);
  name.scope = "row";
  row.append(name);
  values.slice(1).forEach((value, index) => {
    const cell = element("td", value);
    if (index + 1 === positiveIndex && value.startsWith("+")) cell.className = "paired-increase";
    row.append(cell);
  });
  return row;
}

function drawPairedAttribution(pair, groupId) {
  const section = byId("paired-attribution");
  const evidence = pair.attribution;
  section.hidden = !evidence?.overall;
  if (section.hidden) return;
  const { overall } = evidence;
  const heading = element("h3", "曲线参数与 GPR 诊断");
  const summary = element("p", "下面三项是同一批折外样本的 RMSE，单位为 Pa·s。");
  summary.className = "muted";
  const steps = element("dl");
  steps.className = "records";
  steps.append(textEntry("第 4 轮 · 五点曲线", formatMetric(overall.rmse_round4)),
    textEntry("只替换训练 B · 固定第 4 轮 GPR 核", formatMetric(overall.rmse_round5_labels_fixed_r4_kernel)),
    textEntry("第 5 轮 · 重新优化 GPR 核", formatMetric(overall.rmse_round5)));
  const effect = element("p", `替换训练 B 的 ΔSSE 为 ${signedNumber(overall.label_change_sse)}，继续优化 GPR 核的 ΔSSE 为 ${signedNumber(overall.kernel_refit_sse)} (Pa·s)²。`);
  effect.className = "muted";
  section.replaceChildren(heading, summary, steps, effect);
  const group = evidence.groups?.find((item) => item.group_id === groupId);
  if (!group) return;
  const fit4 = group.curve_fit_round4;
  const fit5 = group.curve_fit_round5;
  const values = element("table");
  values.className = "metrics";
  values.append(element("caption", `${groupId} · 第 ${formatNumber(group.fold)} 折`));
  const tableHead = element("thead");
  const row = element("tr");
  ["参数", "第 4 轮", "第 5 轮"].forEach((label) => {
    const item = element("th", label);
    item.scope = "col";
    row.append(item);
  });
  tableHead.append(row);
  const tableBody = element("tbody");
  tableBody.append(addPairedRow(["事后拟合 A（Pa·s）", formatNumber(fit4?.a_pa_s), formatNumber(fit5?.a_pa_s)]),
    addPairedRow(["事后拟合 B（K）", formatNumber(fit4?.b_k), formatNumber(fit5?.b_k)]),
    addPairedRow(["折外预测 B（K）", formatNumber(group.b_pred_round4), formatNumber(group.b_pred_round5)]));
  values.append(tableHead, tableBody);
  const explanation = element("p", `表中事后拟合的 A、B 只用于诊断该留出配方。两轮重建黏度时的 A 都为 ${formatNumber(evidence.fixed_a_pa_s)} Pa·s。用同一组实测点计算的参考 B 为 ${formatNumber(group.b_reference_fixed_a)} K。`);
  explanation.className = "muted";
  section.append(values, explanation);
  const leading = group.training_label_contributions?.[0];
  if (leading && Number.isFinite(leading.prediction_change_k)) {
    const source = element("p", `固定第 4 轮的 GPR 核时，影响最大的是训练配方 ${leading.group_id}。其 B 从 ${formatNumber(leading.b_round4_k)} 变为 ${formatNumber(leading.b_round5_k)} K，使此配方的折外 B 预测变化 ${signedNumber(leading.prediction_change_k)} K。`);
    source.className = "muted";
    section.append(source);
  }
}

function drawPairedResiduals() {
  const pair = pairedResiduals();
  byId("paired-residuals").hidden = byId("open-paired-residuals").hidden = !pair;
  if (!pair) return;
  const groups = new Map(pair.groups.map((group) => [group.group_id, group]));
  const highlighted = (pair.highlighted_group_ids || []).map((id) => groups.get(id)).filter(Boolean);
  const selectedGroup = (resultRole() === pair.role ? groups.get(byId("result-group").value) : null)
    || highlighted[0] || pair.groups[0];
  const offset = pair.groups.at(-1);
  const entries = offset?.delta_sse < 0 ? [...highlighted, offset] : highlighted;
  const scale = Math.max(1, ...entries.map((group) => Math.abs(group.delta_sse)));
  byId("paired-summary").textContent = `同一冻结划分的 ${formatNumber(pair.count)} 个训练组折外点。RMSE 从 ${formatMetric(pair.rmse_before)} 升至 ${formatMetric(pair.rmse_after)} Pa·s，总平方误差净增 ${formatNumber(pair.delta_sse)} (Pa·s)²。`;
  byId("paired-highlights").replaceChildren(...entries.map((group) => {
    const entry = element("li");
    const button = element("button", group.group_id);
    button.type = "button";
    button.className = "node-button";
    button.dataset.group = group.group_id;
    button.setAttribute("aria-pressed", String(group.group_id === selectedGroup.group_id));
    button.addEventListener("click", () => {
      showPairedResiduals(group.group_id);
      [...byId("paired-highlights").querySelectorAll("button")]
        .find((item) => item.dataset.group === group.group_id)?.focus();
    });
    const track = element("span");
    track.className = "paired-track";
    track.setAttribute("aria-hidden", "true");
    const bar = element("span");
    bar.className = group.delta_sse >= 0 ? "paired-bar" : "paired-bar paired-offset";
    bar.style.width = `${100 * Math.abs(group.delta_sse) / scale}%`;
    track.append(bar);
    const amount = element("strong", signedNumber(group.delta_sse));
    amount.className = group.delta_sse > 0 ? "paired-increase" : "";
    entry.append(button, track, amount);
    return entry;
  }));
  const sensitivity = pair.sensitivity_without_first;
  byId("paired-sensitivity").textContent = sensitivity?.excluded_group_ids?.length && highlighted.length ?
    `${sensitivity.excluded_group_ids[0]} 占正向增量的 ${percentFormat.format(highlighted[0]?.gross_increase_share)}。仅比较其余 ${formatNumber(sensitivity.count)} 点时，RMSE 为 ${formatMetric(sensitivity.rmse_before)} → ${formatMetric(sensitivity.rmse_after)} Pa·s。` : "";
  byId("paired-temperature-rows").replaceChildren(...(pair.temperatures || []).map((temperature) =>
    addPairedRow([`${formatNumber(temperature.nominal_temperature_c)} °C`, formatNumber(temperature.count),
      signedNumber(temperature.delta_sse), Number.isFinite(temperature.net_delta_share)
        ? percentFormat.format(temperature.net_delta_share) : "—"], 2)));
  fillSelect(byId("paired-group"), pair.groups.map((group) => [group.group_id, group.group_id]), selectedGroup.group_id);
  byId("paired-group-summary").textContent = `配方 ΔSSE ${signedNumber(selectedGroup.delta_sse)} (Pa·s)²`;
  byId("paired-rows").replaceChildren(...(selectedGroup.points || []).map((point) =>
    addPairedRow([`${formatNumber(point.temperature_c)} °C`, formatNumber(point.y_true),
      signedNumber(point.residual_before), signedNumber(point.residual_after), signedNumber(point.delta_sse)], 4)));
  drawPairedAttribution(pair, selectedGroup.group_id);
}

function drawDistribution() {
  const role = byId("data-role").value;
  const group = byId("data-group").value;
  const logarithmic = byId("data-scale").value === "log";
  const activeRoles = role ? [role] : Object.keys(comparison.diagnostics?.roles || {});
  const measured = activeRoles.flatMap(observationsByRole).filter(({ group_id }) => !group || group === group_id);
  const grouped = new Map();
  for (const point of measured) {
    if (!grouped.has(point.group_id)) grouped.set(point.group_id, []);
    grouped.get(point.group_id).push(point);
  }
  const ordered = [...grouped.entries()].map(([id, values]) => [id, values.sort((a, b) => a.y_true - b.y_true)])
    .sort((a, b) => b[1].at(-1).y_true - a[1].at(-1).y_true);
  const canvas = byId("data-plot");
  canvas.style.height = `${Math.max(240, ordered.length * 21 + 53)}px`;
  byId("distribution-rows").replaceChildren(...ordered.map(([id, points]) => {
    const row = element("tr");
    const label = element("th", id);
    label.scope = "row";
    const middle = Math.floor(points.length / 2);
    const median = points.length % 2 ? points[middle].y_true : (points[middle - 1].y_true + points[middle].y_true) / 2;
    row.append(label, ...[points.length, median, points[0].y_true, points.at(-1).y_true].map((value) => element("td", formatNumber(value))));
    return row;
  }));
  const caption = byId("data-caption");
  if (!measured.length) {
    caption.textContent = "当前角色没有逐配方实测记录。";
    blankPlot(canvas, caption.textContent);
    return;
  }
  const points = logarithmic ? measured.filter(({ y_true }) => y_true > 0) : measured;
  if (!points.length) {
    caption.textContent = "当前没有可在对数轴上显示的正值。可切换线性轴。";
    blankPlot(canvas, caption.textContent);
    return;
  }
  const transform = logarithmic ? Math.log10 : (value) => value;
  const values = points.map(({ y_true }) => transform(y_true));
  const xAxis = axisRange(values);
  const yAxis = { start: -.5, end: ordered.length - .5, ticks: ordered.map((_, index) => index) };
  const plot = plotFrame(canvas, xAxis, yAxis, {
    xLabel: `实测黏度（Pa·s${logarithmic ? "，对数轴" : ""}）`,
    xLabelOf: logarithmic ? (value) => formatNumber(Number((10 ** value).toPrecision(3))) : formatNumber,
    yLabelOf: (index) => ordered[ordered.length - 1 - index][0], wideLeft: true,
  });
  if (!plot) return;
  const plotRows = new Map(ordered.map(([id], index) => [id, ordered.length - 1 - index]));
  const { ctx, x, y } = plot;
  for (const point of points) {
    const isDev = point.role === "dev";
    mark(ctx, x(transform(point.y_true)), y(plotRows.get(point.group_id)), isDev ? "#965f38" : "#246450", isDev ? "square" : "circle", 3.5);
  }
  const omitted = measured.length - points.length;
  const range = role ? roleLabel(role) : "绿色圆点为训练组，棕色方点为开发留出";
  caption.textContent = `${range} · ${ordered.length} 个配方 · ${points.length} 个实测点。${omitted ? `另有 ${omitted} 个非正值可在线性轴查看。` : ""}`;
}

function populateDataGroups() {
  const selectedRole = byId("data-role").value;
  const activeRoles = selectedRole ? [selectedRole] : Object.keys(comparison.diagnostics?.roles || {});
  const groups = [...new Set(activeRoles.flatMap(observationsByRole).map(({ group_id }) => group_id))].sort();
  const select = byId("data-group");
  fillSelect(select, [["", "全部配方"], ...groups.map((id) => [id, id])], select.value);
  select.disabled = !groups.length;
}

function moduleDisclosure(run) {
  const { algorithm } = run;
  const details = element("details");
  details.className = "module-source";
  const message = element("p");
  message.className = "muted";
  message.setAttribute("role", "status");
  const source = element("pre");
  source.hidden = true;
  source.tabIndex = 0;
  const code = element("code");
  source.append(code);
  details.append(element("summary", "查看归档源码"), message, source);
  let pending = false;
  details.addEventListener("toggle", async () => {
    if (!details.open || !source.hidden || pending) return;
    pending = true;
    message.textContent = "校验并读取归档源码…";
    const query = run.round_id ? `?round_id=${encodeURIComponent(run.round_id)}` : "";
    try {
      const response = await fetch(`/api/workbench/module-source${query}`, { cache: "no-store" });
      const payload = await response.json();
      if (!response.ok) message.textContent = payload.error || "归档源码暂不可读。";
      else if (payload.sha256 !== algorithm.sha256 || payload.path !== algorithm.path.replace(/^source\//, "")) {
        message.textContent = "归档源码与此轮登记的模块记录不一致。";
      } else {
        code.textContent = payload.source;
        source.hidden = false;
        message.textContent = algorithm.path;
      }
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
  );
  byId("run-records").replaceChildren(...runs.map((run) => {
    const section = element("details");
    const entries = element("dl");
    entries.className = "records";
    entries.append(textEntry("运行 ID", formatValue(run.id), true),
      textEntry("Git 提交", formatValue(run.git_commit), true),
      textEntry("执行参数", parameterText(run.params), true));
    if (run.algorithm) entries.append(textEntry("算法模块", formatValue(run.algorithm.path), true),
      textEntry("模块 SHA-256", formatValue(run.algorithm.sha256), true));
    const inputs = run.algorithm_inputs;
    if (inputs) entries.append(
      textEntry("描述符工作表", `${inputs.workbook} · ${inputs.sheet}`),
      textEntry("工作簿 SHA-256", formatValue(inputs.workbook_sha256), true),
      textEntry("列", formatValue(inputs.columns), true),
      textEntry("描述符记录 SHA-256", formatValue(inputs.descriptor_rows_sha256), true),
    );
    if (inputs?.curve_workbook) entries.append(
      textEntry("原始曲线工作簿", formatValue(inputs.curve_workbook)),
      textEntry("原始曲线 SHA-256", formatValue(inputs.curve_workbook_sha256), true),
      textEntry("曲线读取角色", inputs.curve_roles?.map(roleLabel).join("、") || "—"),
    );
    section.append(element("summary", `${roundName(run)} · ${modelName(run)}`), entries);
    if (run.algorithm) section.append(moduleDisclosure(run));
    return section;
  }));
  if (paper?.title || paper?.doi) {
    const node = byId("project-provenance");
    const linkText = paper.title || paper.doi;
    node.replaceChildren("论文与数据来源 · ");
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
  if (reproduction?.sha256) byId("package-record").replaceChildren(
    textEntry("文件", formatValue(reproduction.filename), true),
    textEntry("SHA-256", reproduction.sha256, true),
  );
}

function renderResults() {
  if (byId("results").hidden) return;
  const selected = allSelected();
  drawMetrics(selected);
  drawResultPlot(selected);
  drawMeasurementDetails(selected);
  drawOverview(selected);
  drawPairedResiduals();
}

function activateTab(id, focus = false) {
  const tab = tabs.find((item) => item.getAttribute("aria-controls") === id);
  if (!tab) return;
  for (const item of tabs) {
    item.setAttribute("aria-selected", String(item === tab));
    item.tabIndex = item === tab ? 0 : -1;
    byId(item.getAttribute("aria-controls")).hidden = item !== tab;
  }
  if (focus) tab.focus();
  if (comparison && id === "data") drawDistribution();
  if (comparison && id === "results") renderResults();
}

function renderRounds() {
  const selected = allSelected();
  if (!selected.includes(inspected?.run)) inspected = selected.length ? { run: selected.at(-1), phase: "preprocessing" } : null;
  drawWorkflow(selected);
  renderInspector();
  renderResults();
}

function syncRoundChoices() {
  document.querySelectorAll(".round-choices input").forEach((input) => {
    input.checked = active.has(Number(input.value));
  });
}

function populateRoundChoices(fieldset) {
  fieldset.querySelectorAll("label").forEach((label) => label.remove());
  fieldset.append(...runs.map((run) => {
    const label = element("label");
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.value = String(run.index);
    checkbox.checked = active.has(run.index);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) active.add(run.index);
      else active.delete(run.index);
      syncRoundChoices();
      renderRounds();
    });
    label.append(checkbox, roundMarker(run), roundName(run));
    return label;
  }));
}

function openLocation() {
  const fragment = window.location.hash.slice(1);
  activateTab(fragment === "andrade-residuals" ? "results" : (fragment || "flow"));
  if (fragment === "andrade-residuals") showPairedResiduals(undefined, true);
}

function renderProject(payload) {
  comparison = payload.comparison;
  runs = comparison.runs.map((run, index) => ({ ...run, index }));
  byId("project-title").textContent = comparison.project.name || "PU 预聚体黏度预测";
  const { dataset, protocol } = comparison;
  byId("dataset-summary").replaceChildren(
    textEntry("样本数", `${formatValue(dataset.rows)} 个测点 · ${formatValue(dataset.groups)} 个配方`),
    textEntry("预测目标", `黏度（${dataset.unit || "Pa·s"}）`),
    textEntry("分组依据", formatValue(dataset.group_column), true),
    textEntry("冻结验证", describeProtocol(protocol)),
    textEntry("原始量纲", "预测与误差均以 Pa·s 衡量"),
    textEntry("预处理拟合范围", "训练折内拟合，应用到对应验证折"),
  );
  active.clear();
  for (const run of runs) active.add(run.index);
  document.querySelectorAll(".round-choices").forEach(populateRoundChoices);
  const available = Object.keys(comparison.diagnostics?.roles || {});
  const resultRoles = available.length ? available : [comparison.comparison_role || "train_oof"];
  fillSelect(byId("result-role"), resultRoles.map((role) => [role, roleLabel(role)]), "dev");
  const rankRounds = runs.map((run) => [String(run.index), `${roundName(run)} · ${modelName(run)}`]);
  fillSelect(byId("diagnosis-round"), rankRounds, String(runs[1]?.index ?? 0));
  populateResultGroups();
  byId("result-choice").value = available.length ? "temperature" : "parity";
  fillSelect(byId("data-role"), [["", "训练与开发"], ...available.map((role) => [role, roleLabel(role)])]);
  populateDataGroups();
  byId("metric-unit").textContent = "按所选验证范围汇总。MedAE 为绝对误差中位数，误差单位为 Pa·s。";
  byId("package-link").hidden = !payload.reproduction_available;
  byId("package-status").textContent = payload.reproduction_available ? "可从页首下载已登记的复现包。" : "复现包尚未就绪。";
  renderEvidence();
  byId("load-state").hidden = true;
  byId("project-content").hidden = false;
  renderRounds();
  openLocation();
}

async function loadProject() {
  byId("reload").hidden = true;
  byId("load-message").textContent = "正在读取项目交付物…";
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
    byId("load-message").textContent = "未能读取项目交付物，请确认本地工作台服务已启动。";
    byId("reload").hidden = false;
  }
}

byId("reload").addEventListener("click", loadProject);
for (const tab of tabs) {
  tab.addEventListener("click", () => activateTab(tab.getAttribute("aria-controls")));
  tab.addEventListener("keydown", (event) => {
    const index = tabs.indexOf(tab);
    const nav = { ArrowLeft: (index + tabs.length - 1) % tabs.length, ArrowRight: (index + 1) % tabs.length,
      Home: 0, End: tabs.length - 1 };
    if (nav[event.key] === undefined) return;
    event.preventDefault();
    activateTab(tabs[nav[event.key]].getAttribute("aria-controls"), true);
  });
}
for (const id of ["data-scale", "data-group"]) byId(id).addEventListener("change", drawDistribution);
byId("data-role").addEventListener("change", () => {
  populateDataGroups();
  drawDistribution();
});
for (const id of ["result-choice", "result-group"]) byId(id).addEventListener("change", renderResults);
byId("result-role").addEventListener("change", () => {
  populateResultGroups();
  renderResults();
});
byId("diagnosis-round").addEventListener("change", () => {
  populateResultGroups(byId("result-group").value);
  renderResults();
});
for (const control of document.querySelectorAll(".chart-styles select, .chart-styles input")) {
  control.addEventListener("input", () => {
    document.querySelectorAll(".series[data-run]").forEach((mark) => {
      const run = runs[Number(mark.dataset.run)];
      mark.textContent = symbols[markerOf(run)];
      mark.style.setProperty("--series-color", colorOf(run));
    });
    renderResults();
  });
}
byId("chart-style-download").addEventListener("click", () => {
  const blob = new Blob([JSON.stringify(chartStyle(), null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = element("a");
  link.href = url;
  link.download = "pu-viscosity-chart-style.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
byId("comparison-overview").addEventListener("toggle", () => {
  if (comparison && !byId("results").hidden) drawOverview(allSelected());
});
byId("open-paired-residuals").addEventListener("click", () => showPairedResiduals(undefined, true));
byId("paired-group").addEventListener("change", (event) => showPairedResiduals(event.target.value));
window.addEventListener("hashchange", () => {
  if (comparison) openLocation();
});
window.addEventListener("resize", () => {
  if (!comparison) return;
  if (!byId("data").hidden) drawDistribution();
  renderResults();
});
loadProject();
