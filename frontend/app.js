// Read-only ML research log. No user-generated content or write API.
"use strict";
const $ = (selector) => document.querySelector(selector);

let currentCase = null;
let caseData = null;
let allCases = [];
let evFilter = "all";
let metricKey = null;
let loadVersion = 0;
let projectData = null;
let viewMode = "case";

const TYPE_META = {
  "plan.proposed": { label: "方案已提出", group: "plan" },
  "plan.approved": { label: "方案已批准", group: "plan" },
  "task.created": { label: "实验任务已创建", group: "run" },
  "run.completed": { label: "实验已完成", group: "run" },
  "run.reproducibility_verified": { label: "实验已复算", group: "run" },
  "finding.proposed": { label: "结论已提出", group: "finding" },
  "finding.confirmed": { label: "结论已确认", group: "finding" },
  "decision.recorded": { label: "决策已记录", group: "decision" },
  "round.closed": { label: "轮次已归档", group: "round" },
};

/* 指标方向：六个策展案例的数值指标全部越高越好。未收录的指标按「方向未知」中性呈现，
   不再默认绿色——避免把 loss 类指标的上升误报为提升。 */
const HIGHER_IS_BETTER = new Set(["roc_auc", "pr_auc", "val_auc", "accuracy", "f1", "recall", "precision"]);

function metricDirection(key) {
  return HIGHER_IS_BETTER.has(key) ? "up" : "unknown";
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[char]));
}

function fmt(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return value.toFixed(4);
}

function signed(value) {
  if (!Number.isFinite(value)) return "—";
  return (value >= 0 ? "+" : "−") + Math.abs(value).toFixed(4);
}

function metricLabel(key) {
  return ({ roc_auc: "ROC-AUC", pr_auc: "PR-AUC", val_auc: "Val-AUC", accuracy: "Accuracy", f1: "F1" })[key]
    || String(key).replaceAll("_", " ");
}

function getMetricKeys(rounds) {
  const counts = new Map();
  for (const round of rounds) {
    for (const run of round.runs) {
      for (const [key, value] of Object.entries(run.metrics || {})) {
        if (typeof value !== "number" || !Number.isFinite(value) || key.startsWith("n_feature") || key.endsWith("_std")) continue;
        counts.set(key, (counts.get(key) || 0) + 1);
      }
    }
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([key]) => key);
}

function getRoundBest(round, key) {
  const values = round.runs.map((run) => run.metrics?.[key])
    .filter((value) => typeof value === "number" && Number.isFinite(value));
  return values.length ? Math.max(...values) : null;
}

function bestRun(round, key) {
  return round.runs.filter((run) => typeof run.metrics?.[key] === "number" && Number.isFinite(run.metrics[key]))
    .sort((a, b) => b.metrics[key] - a.metrics[key])[0] || null;
}

function formatTime(timestamp) {
  const match = String(timestamp || "").match(/T(\d{2}:\d{2}:\d{2})/);
  return match ? match[1] + " UTC" : "—";
}

function flattenConfig(config) {
  return Object.entries(config || {})
    .filter(([, value]) => value !== null && value !== undefined)
    .map(([key, value]) => key + "=" + (typeof value === "object" ? JSON.stringify(value) : String(value)))
    .join(" · ");
}

function extraMetrics(metrics, key) {
  return Object.entries(metrics || {})
    .filter(([name, value]) => name !== key && !name.startsWith("n_feature"))
    .map(([name, value]) => metricLabel(name) + " " + (typeof value === "number" ? fmt(value) : value))
    .join(" · ");
}

function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast show" + (isError ? " err" : "");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => { el.className = "toast"; }, 4200);
}

async function fetchJSON(url, timeoutMs = 15000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { signal: controller.signal });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || "HTTP " + response.status);
    return data;
  } catch (error) {
    if (error && error.name === "AbortError") throw new Error("请求超时（" + Math.round(timeoutMs / 1000) + " 秒），请确认本地服务仍在运行");
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

function renderStats(data) {
  const runs = data.rounds.flatMap((round) => round.runs);
  const key = metricKey || getMetricKeys(data.rounds)[0];
  const values = data.rounds.map((round) => getRoundBest(round, key)).filter((value) => value !== null);
  const first = values[0] ?? null;
  const last = values.at(-1) ?? null;
  const change = first !== null && last !== null ? last - first : null;
  const best = values.length ? Math.max(...values) : null;
  const direction = metricDirection(key);
  const deltaTone = change === null || direction === "unknown" ? "" : (change < 0 ? "loss" : "gain");
  const problems = data.rounds.filter((round) => ["problem", "anomaly"].includes(round.finding?.type)).length;
  const stats = [
    { label: metricLabel(key), value: fmt(best), sub: direction === "unknown" ? "该指标方向未知，最高值仅供参考" : "全部候选实验中的最高值", mark: "BEST SCORE", primary: true },
    { label: "探索轮次", value: String(data.rounds.length).padStart(2, "0"), sub: runs.length + " 组实验 · " + data.events_count + " 条事件", mark: "ROUNDS" },
    { label: "首轮至末轮", value: change === null ? "—" : signed(change), sub: (first === null ? "暂无可比较指标" : "起点 " + fmt(first) + " → 末轮 " + fmt(last)) + (direction === "unknown" && change !== null ? " · 方向未知" : ""), mark: "DELTA", tone: deltaTone },
    { label: "异常与负结果", value: String(problems).padStart(2, "0"), sub: problems ? "已记录，保留真实探索轨迹" : "本案例未标记问题", mark: "FINDINGS", tone: problems ? "loss" : "" },
  ];
  $("#stats").innerHTML = stats.map((stat) => `<article class="stat ${stat.primary ? "stat-primary" : ""} ${stat.tone ? "stat-" + stat.tone : ""}">
    <div class="stat-top"><span class="stat-label">${esc(stat.label)}</span><span class="stat-mark">${esc(stat.mark)}</span></div>
    <div class="stat-value">${esc(stat.value)}</div>
    <div class="stat-sub">${esc(stat.sub)}</div>
  </article>`).join("");
}

function renderMetricChoices(data) {
  const keys = getMetricKeys(data.rounds);
  if (!keys.includes(metricKey)) metricKey = keys[0] || null;
  $("#metricChoices").innerHTML = keys.map((key) => `<button type="button" class="metric-choice ${key === metricKey ? "active" : ""}" data-metric="${esc(key)}" aria-pressed="${key === metricKey}">${esc(metricLabel(key))}</button>`).join("");
  $("#metricChoices").classList.toggle("hidden", keys.length < 2);
  $("#chartSubtitle").textContent = metricKey ? metricLabel(metricKey) + " · 每个点代表该轮候选实验的最佳结果" : "本案例暂无可绘制的数值指标";
}

function renderTrend(data) {
  renderMetricChoices(data);
  const points = data.rounds.map((round) => ({ no: round.round_no, value: getRoundBest(round, metricKey) }))
    .filter((point) => point.value !== null);
  const box = $("#trend");
  if (!metricKey || points.length === 0) {
    box.innerHTML = '<div class="empty">本案例没有可比较的数值指标。</div>';
    return;
  }
  const width = 900;
  const height = points.length === 1 ? 195 : 260;
  const left = 66;
  const right = 48;
  const top = 30;
  const bottom = 48;
  const minValue = Math.min(...points.map((point) => point.value));
  const maxValue = Math.max(...points.map((point) => point.value));
  const span = maxValue - minValue;
  const padding = Math.max(span * 0.16, 0.005);
  const minAxis = minValue - padding;
  const maxAxis = maxValue + padding;
  const axisSpan = Math.max(maxAxis - minAxis, 0.001);
  const x = (index) => points.length === 1 ? left + (width - left - right) / 2
    : left + (width - left - right) * index / (points.length - 1);
  const y = (value) => top + (maxAxis - value) / axisSpan * (height - top - bottom);
  const ticks = Array.from({ length: 5 }, (_, index) => maxAxis - axisSpan * index / 4);
  const bestPoint = points.find((point) => point.value === maxValue);
  const bestIndex = points.indexOf(bestPoint);
  const coordinates = points.map((point, index) => [x(index), y(point.value)]);
  const linePoints = coordinates.map(([cx, cy]) => cx.toFixed(2) + "," + cy.toFixed(2)).join(" ");
  const areaPath = "M " + coordinates.map(([cx, cy]) => cx.toFixed(2) + " " + cy.toFixed(2)).join(" L ")
    + " L " + coordinates.at(-1)[0].toFixed(2) + " " + (height - bottom) + " L " + coordinates[0][0].toFixed(2) + " " + (height - bottom) + " Z";
  const grid = ticks.map((tick) => `<line class="chart-grid" x1="${left}" x2="${width - right}" y1="${y(tick)}" y2="${y(tick)}"/>
    <text class="chart-axis-label" x="${left - 13}" y="${y(tick) + 3}" text-anchor="end">${tick.toFixed(3)}</text>`).join("");
  const labels = points.map((point, index) => {
    const isBest = index === bestIndex;
    const labelY = y(point.value) < 57 ? y(point.value) + 24 : y(point.value) - 17;
    const labelX = index === 0 ? Math.max(x(index), left + 12) : index === points.length - 1 ? Math.min(x(index), width - right - 12) : x(index);
    return `<text class="chart-round-label" x="${x(index)}" y="${height - 16}" text-anchor="middle">ROUND ${String(point.no).padStart(2, "0")}</text>
      <text class="chart-value ${isBest ? "best" : ""}" x="${labelX}" y="${labelY}" text-anchor="middle">${fmt(point.value)}${isBest ? " ↗" : ""}</text>
      <circle class="chart-point ${isBest ? "best" : ""}" cx="${x(index)}" cy="${y(point.value)}" r="${isBest ? 6 : 4.5}">
        <title>第 ${point.no} 轮 · ${esc(metricLabel(metricKey))} ${fmt(point.value)}</title>
      </circle>`;
  }).join("");
  const first = points[0].value;
  const last = points.at(-1).value;
  const delta = last - first;
  const trendDirection = metricDirection(metricKey);
  const deltaClass = trendDirection === "unknown" ? "" : (delta >= 0 ? "positive" : "negative");
  box.innerHTML = `<div class="chart-scroll"><svg class="trend-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(metricLabel(metricKey))}：${points.map((point) => "第" + point.no + "轮" + fmt(point.value)).join("，")}">
    ${grid}<path d="${areaPath}" fill="rgb(23 122 115 / 5%)"/><polyline class="chart-line" points="${linePoints}"/>${labels}
  </svg></div>
  <div class="trend-foot">
    <div class="trend-stat"><span>首轮基线</span><strong>${fmt(first)}</strong></div>
    <div class="trend-stat"><span>最佳结果 · 第 ${bestPoint.no} 轮</span><strong>${fmt(maxValue)}</strong></div>
    <div class="trend-stat"><span>末轮较首轮${trendDirection === "unknown" ? "（方向未知）" : ""}</span><strong class="${deltaClass}">${signed(delta)}</strong></div>
  </div>
  <p class="chart-caption">纵轴按当前数据范围缩放，不从零开始。异常轮次也保留在轨迹中，不代表可直接用于生产。</p>`;
}

function renderInsight(data) {
  const last = data.rounds.at(-1);
  const finding = last?.finding;
  const decision = last?.decision;
  const hasFinding = Boolean(finding);
  const anomaly = finding?.type === "anomaly";
  $("#caseInsight").innerHTML = `<div>
    <div class="insight-label"><span class="finding-label ${anomaly ? "anomaly" : ""}">${anomaly ? "!" : "✓"}</span>末轮结论 · ${esc(finding ? { conclusion: "正向 / 中性", problem: "负结果", anomaly: "异常" }[finding.type] || finding.type : "未记录")}</div>
    <p class="insight-text">${esc(hasFinding ? finding.claim : "当前案例没有记录末轮结论。")}</p>
  </div>
  <div class="insight-decision">
    <div class="insight-label">末轮决策</div>
    <div class="decision-title">${esc(decision ? decision.action === "stop" ? "停止探索 / STOP" : "继续迭代 / REDIRECT" : "未记录决策")}</div>
    <p class="decision-reason">${esc(decision?.reason || "—")}</p>
    ${decision ? '<div class="authority-label">决策权限 · ' + esc({ human_final: "人终审", ai_auto: "AI 自主", joint: "人机共同" }[decision.authority] || decision.authority) + "</div>" : ""}
  </div>`;
}

function renderRounds(data) {
  if (!data.rounds.length) {
    $("#rounds").innerHTML = '<div class="empty">这份档案没有可回放的轮次。</div>';
    return;
  }
  $("#rounds").innerHTML = data.rounds.map((round, index) => {
    const expanded = index === 0;
    const best = bestRun(round, metricKey);
    const runs = [...round.runs].sort((a, b) => (b.metrics?.[metricKey] ?? -Infinity) - (a.metrics?.[metricKey] ?? -Infinity));
    const runMarkup = runs.map((run) => {
      const value = run.metrics?.[metricKey];
      const numeric = typeof value === "number" && Number.isFinite(value);
      const isBest = best === run;
      const config = flattenConfig(run.config);
      const seed = run.seed !== null && run.seed !== undefined ? " · seed=" + run.seed : "";
      const secondary = extraMetrics(run.metrics, metricKey);
      const reproducible = run.reproducible === true ? '<span class="repro verified" title="原型脚本对实验函数进行复算">✓ 已复算</span>'
        : run.reproducible === false ? '<span class="repro failed">× 复算失败</span>' : '<span class="repro">未复算</span>';
      return `<div class="run-row ${isBest ? "is-best" : ""}">
        <div class="run-info"><span class="run-name">${esc(run.name)}</span><span class="run-config">${esc([config, secondary].filter(Boolean).join(" · "))}${esc(seed)}</span></div>
        <div class="run-score"><strong>${esc(numeric ? fmt(value) : "—")}</strong><span class="score-label">${esc(metricLabel(metricKey))}</span><span class="run-bar" aria-hidden="true"><i style="width:${numeric ? Math.max(2, Math.min(100, value * 100)).toFixed(1) : 0}%"></i></span></div>
        ${reproducible}
      </div>`;
    }).join("");
    const finding = round.finding;
    const decision = round.decision;
    const findingLabel = finding ? ({ conclusion: "结论", problem: "负结果", anomaly: "异常" }[finding.type] || finding.type) : "结论";
    return `<article class="round ${expanded ? "is-expanded" : ""}">
      <button type="button" class="round-head" aria-expanded="${expanded}" aria-label="展开或折叠第 ${round.round_no} 轮">
        <span class="round-index">R${String(round.round_no).padStart(2, "0")}</span>
        <span class="round-title"><span class="round-kicker">${runs.length} EXPERIMENT${runs.length === 1 ? "" : "S"} · ${round.open ? "IN PROGRESS" : "ARCHIVED"}</span>${esc(round.rationale || "未记录方案理由")}</span>
        <span class="round-best"><strong>${best ? fmt(best.metrics[metricKey]) : "—"}</strong><span>${esc(metricLabel(metricKey))}</span></span>
        <span class="round-chevron" aria-hidden="true">⌄</span>
      </button>
      <div class="round-body">
        <p class="round-plan"><strong>本轮方案</strong>${esc(round.rationale || "未记录方案理由")}</p>
        <div class="run-table">
          <div class="run-table-head"><span>候选实验 / 配置</span><span>${esc(metricLabel(metricKey))}</span><span>复算</span></div>
          ${runMarkup || '<div class="empty">本轮没有实验记录。</div>'}
        </div>
        ${finding ? `<div class="research-outcome"><div class="outcome-label ${finding.type === "anomaly" ? "anomaly" : ""}">${finding.type === "anomaly" ? "!" : "✓"} ${esc(findingLabel)} · ${esc(finding.status || "已记录")}</div><p class="outcome-text">${esc(finding.claim || "")}</p></div>` : ""}
        ${decision ? `<div class="round-decision"><span class="decision-badge">${decision.action === "stop" ? "■ STOP" : "→ REDIRECT"}</span><div class="decision-detail">${esc(decision.reason || "未记录理由")}<small>决策权限 · ${esc({ human_final: "人终审", ai_auto: "AI 自主", joint: "人机共同" }[decision.authority] || decision.authority)}</small></div></div>` : ""}
        ${round.summary ? '<div class="round-summary">' + esc(round.summary) + "</div>" : ""}
      </div>
    </article>`;
  }).join("");
}

function eventRound(event, events, index) {
  const planId = event.payload?.plan_id;
  const direct = event.payload?.round_no;
  if (direct !== undefined && direct !== null) return direct;
  if (planId) {
    const plan = events.find((candidate) => candidate.type === "plan.proposed" && candidate.payload?.id === planId);
    if (plan) return plan.payload.round_no || null;
  }
  for (let cursor = index; cursor >= 0; cursor--) {
    const candidate = events[cursor];
    if (candidate.type === "plan.proposed") return candidate.payload?.round_no || null;
  }
  return null;
}

function eventDetail(event) {
  const payload = event.payload || {};
  switch (event.type) {
    case "plan.proposed": return payload.rationale || "创建新的探索方案。";
    case "plan.approved": return "审批人：" + (payload.by || "研究员");
    case "task.created": return payload.goal || "创建建模实验任务。";
    case "run.completed": return Object.entries(payload.metrics || {}).map(([key, value]) => metricLabel(key) + " " + (typeof value === "number" ? fmt(value) : value)).join(" · ") || "实验结果已写入。";
    case "run.reproducibility_verified": return payload.ok ? "原型对实验函数进行复算，指标一致。" : "复算未通过。";
    case "finding.proposed": return payload.claim || "提出新的研究结论。";
    case "finding.confirmed": return "结论已确认，进入研究档案。";
    case "decision.recorded": return (payload.action || "—") + " · " + (payload.reason || "未记录理由");
    case "round.closed": return payload.summary || "轮次已归档。";
    default: return JSON.stringify(payload);
  }
}

function renderEventFilters(data) {
  const counts = {};
  for (const event of data.event_stream || []) {
    const group = TYPE_META[event.type]?.group || "other";
    counts[group] = (counts[group] || 0) + 1;
  }
  const defs = [["all", "全部", data.event_stream?.length || 0], ["plan", "方案", counts.plan || 0], ["run", "实验", counts.run || 0], ["finding", "结论", counts.finding || 0], ["decision", "决策", counts.decision || 0], ["round", "轮次", counts.round || 0]];
  $("#evFilters").innerHTML = defs.map(([key, label, count]) => `<button type="button" class="evf ${evFilter === key ? "active" : ""}" data-filter="${key}" aria-pressed="${evFilter === key}"><span>${label}</span><span>${count}</span></button>`).join("");
}

function renderEvents(data) {
  const all = (data.event_stream || []).map((event, index) => ({ event, index }));
  const visible = all.filter(({ event }) => evFilter === "all" || (TYPE_META[event.type]?.group || "other") === evFilter);
  $("#eventCount").textContent = visible.length + " / " + all.length + " 条";
  renderEventFilters(data);
  if (!visible.length) {
    $("#events").innerHTML = '<div class="empty">该分类下没有事件。</div>';
    return;
  }
  $("#events").innerHTML = visible.map(({ event, index }) => {
    const meta = TYPE_META[event.type] || { label: event.type, group: "other" };
    return `<article class="event-row event-${esc(meta.group)}">
      <span class="event-node" aria-hidden="true"></span>
      <div class="event-top"><span class="event-type">${esc(meta.label)}</span><time class="event-time" datetime="${esc(event.ts || "")}">${esc(formatTime(event.ts))}</time></div>
      <p class="event-detail" title="${esc(eventDetail(event))}">${esc(eventDetail(event))}</p>
      <div class="event-foot"><code>${esc(event.type)}</code><span>${eventRound(event, data.event_stream, index) ? "R" + String(eventRound(event, data.event_stream, index)).padStart(2, "0") : "—"}</span></div>
    </article>`;
  }).join("");
}

function shortHash(value) {
  return typeof value === "string" && value.length >= 12 ? value.slice(0, 12) : (value || "—");
}

function setView(mode) {
  viewMode = mode;
  const inProject = mode === "project";
  document.body.classList.toggle("view-project", inProject);
  $("#gateView").classList.toggle("hidden", !inProject);
  document.querySelectorAll(".case-surface").forEach((element) => {
    element.classList.toggle("hidden", inProject);
  });
  document.querySelector(".mobile-casebar")?.classList.toggle("hidden", inProject);
  $("#projectEntry").classList.toggle("active", inProject);
  const preview = $("#artifactPreview");
  if (!inProject && preview) preview.classList.add("hidden");
}

function renderProjectGates(data) {
  const gates = data.gates || {};
  const items = gates.items || [];
  $("#gateBoard").innerHTML = items.length
    ? items.map((item) => `<div class="gate-chip gate-${esc(item.state)}">
        <span class="gate-code">${esc(item.gate)}</span>
        <span class="gate-name">${esc(item.title)}</span>
        <span class="gate-state">${esc(item.label)}</span>
      </div>`).join("")
    : '<div class="empty">manifest 未声明有效门禁。</div>';
}

function renderProjectMeta(data) {
  const manifest = data.manifest || {};
  const cards = [
    { label: "当前门禁", value: manifest.current_gate || "—", mark: "GATE" },
    { label: "模式", value: manifest.mode || "—", mark: "MODE" },
    { label: "推理目标", value: manifest.inference_target || "未冻结", mark: "TARGET" },
    { label: "状态", value: manifest.status || "—", mark: "STATUS" },
    { label: "工件存在", value: (data.artifacts || []).filter((item) => item.exists).length + " / " + (data.artifacts || []).length, mark: "ARTIFACTS" },
    { label: "更新时间", value: (manifest.updated_at || "—").slice(0, 19).replace("T", " "), mark: "UPDATED" },
  ];
  $("#gateMeta").innerHTML = cards.map((card) => `<article class="stat gate-stat">
    <div class="stat-top"><span class="stat-label">${esc(card.label)}</span><span class="stat-mark">${esc(card.mark)}</span></div>
    <div class="stat-value">${esc(card.value)}</div>
  </article>`).join("");
}

function renderProjectBlockers(data) {
  const blockers = data.blockers || [];
  const allowed = Object.entries(data.allowed || {});
  const action = data.next_action;
  const flags = allowed.length
    ? allowed.map(([key, value]) => `<span class="flag ${value ? "flag-on" : "flag-off"}">${esc(key)} · ${value ? "允许" : "禁止"}</span>`).join("")
    : '<span class="flag flag-off">manifest 未声明 allowed 开关</span>';
  const actionMarkup = action
    ? `<div class="next-action"><div class="next-action-head">下一步 · ${esc(action.owner || "—")} / ${esc(action.skill || "—")}</div><p>${esc(action.reason || "未记录理由")}</p></div>`
    : '<div class="next-action"><div class="next-action-head">下一步</div><p>manifest 未记录 next_action。</p></div>';
  $("#gateBlockers").innerHTML = `${actionMarkup}
    <div class="gate-sub">blockers（${blockers.length}）</div>
    ${blockers.length ? "<ul class='gate-list'>" + blockers.map((item) => "<li>" + esc(item) + "</li>").join("") + "</ul>" : '<p class="gate-muted">manifest 未记录阻塞项；这不代表门禁已通过。</p>'}
    <div class="gate-sub">allowed 开关</div>
    <div class="flag-row">${flags}</div>`;
}

function renderProjectValidators(data) {
  const validators = data.validators || [];
  $("#gateValidators").innerHTML = validators.length
    ? validators.map((item) => `<div class="validator ${item.ok ? "validator-ok" : "validator-bad"}">
        <div class="validator-head"><span class="validator-name">${esc(item.name)}</span><span class="validator-state">${item.ok ? "脚本退出 0" : "未通过 / 未执行"}</span></div>
        <pre class="validator-output">${esc(item.output || "（无输出）")}</pre>
      </div>`).join("")
    : '<div class="empty">没有可运行的校验脚本输入。</div>';
}

function renderProjectArtifacts(data) {
  const artifacts = data.artifacts || [];
  const rows = artifacts.map((item) => `<tr class="${item.exists ? "" : "artifact-missing"}">
      <td><code>${esc(item.name)}</code></td>
      <td>${item.exists ? esc(String(item.bytes)) : "—"}</td>
      <td><code class="hash">${esc(item.exists ? shortHash(item.sha256) : "缺失")}</code></td>
      <td>${item.exists ? `<button type="button" class="mini-btn artifact-view" data-name="${esc(item.name)}">查看</button>` : '<span class="gate-muted">—</span>'}</td>
    </tr>`).join("");
  const box = $("#artifactPreview");
  box.classList.add("hidden");
  box.innerHTML = "";
  $("#gateArtifacts").innerHTML = artifacts.length
    ? `<div class="artifact-table-wrap"><table class="artifact-table">
        <thead><tr><th>相对路径</th><th>字节</th><th>sha256</th><th>只读预览</th></tr></thead>
        <tbody>${rows}</tbody></table></div>`
    : '<div class="empty">未发现白名单工件。</div>';
}

function renderProjectDecisions(data) {
  const decisions = data.decisions || [];
  $("#gateDecisions").innerHTML = decisions.length
    ? "<ul class='gate-list'>" + decisions.map((item) => `<li><span class="decision-actor">${esc(item.actor || "—")}</span>${esc(item.decision || "—")}<small>${esc(item.reason || "未记录理由")}</small></li>`).join("") + "</ul>"
    : '<p class="gate-muted">planning/decisions.jsonl 暂无记录或不存在。</p>';
}

function renderProject(data) {
  projectData = data;
  const manifest = data.manifest || {};
  $("#gateTitle").textContent = "项目门禁 · " + (manifest.project_id || data.project || "MMS 项目");
  $("#gateSubtitle").textContent = [manifest.domain_profile, manifest.mode ? manifest.mode + " 模式" : null, manifest.current_gate].filter(Boolean).join(" · ")
    + " · 状态来自 canonical 工件，仅作只读呈现";
  $("#gateWarningText").textContent = (data.gates || {}).note || "门禁位置由 current_gate 推断，不等于已验收。";
  renderProjectMeta(data);
  renderProjectGates(data);
  renderProjectBlockers(data);
  renderProjectValidators(data);
  renderProjectArtifacts(data);
  renderProjectDecisions(data);
  $("#projectName").textContent = manifest.project_id || data.project || "MMS 项目";
  $("#projectGate").textContent = "门禁 " + (manifest.current_gate || "—") + " · " + ((data.artifacts || []).filter((item) => item.exists).length) + " 个工件";
  document.title = (manifest.project_id || "MMS 项目") + " · 门禁视图";
}

async function loadProject() {
  setView("project");
  const version = ++projectLoadVersion;
  if (location.hash !== "#project") writeHash("#project");
  try {
    const data = await fetchJSON("/api/project");
    if (version !== projectLoadVersion) return;
    // P3：跳过 configured:false 的元素，优先渲染第一个可用项目
    const usable = (data.projects || []).filter((item) => item && item.configured !== false);
    if (!data.configured || !usable.length) {
      $("#gateSubtitle").textContent = data.message || "未配置 MMS 项目目录。";
      document.title = "未配置 MMS 项目 · 门禁视图";
      $("#gateMeta").innerHTML = '<div class="empty">启动服务时使用 --project &lt;MMS 项目目录&gt; 即可查看门禁状态。<button type="button" class="mini-btn gate-back-hint">← 返回案例档案</button></div>';
      document.querySelectorAll(".gate-back-hint").forEach((button) => button.addEventListener("click", () => {
        const target = currentCase || (allCases[0] || {}).file;
        if (target) loadCase(target, { force: true });
      }));
      $("#gateBoard").innerHTML = "";
      $("#gateBlockers").innerHTML = "";
      $("#gateValidators").innerHTML = "";
      $("#gateArtifacts").innerHTML = "";
      $("#gateDecisions").innerHTML = "";
      return;
    }
    renderProject(usable[0]);
    focusMainHeading();
  } catch (error) {
    if (version !== projectLoadVersion) return;
    toast("门禁数据载入失败：" + error.message, true);
    $("#gateSubtitle").textContent = "门禁数据载入失败。";
    document.title = "门禁载入失败 · ML Research Log";
  }
}

async function previewArtifact(name) {
  const box = $("#artifactPreview");
  box.classList.remove("hidden");
  box.innerHTML = '<div class="empty">正在读取…</div>';
  try {
    const data = await fetchJSON("/api/project/artifact?name=" + encodeURIComponent(name));
    const body = typeof data.content === "string" ? data.content : JSON.stringify(data.content, null, 2);
    box.innerHTML = `<div class="artifact-preview-head"><code>${esc(data.name)}</code><span>${esc(String(data.bytes))} 字节 · sha256 ${esc(shortHash(data.sha256))}</span></div>
      <pre class="artifact-text">${esc(body.slice(0, 12000))}</pre>`;
  } catch (error) {
    box.innerHTML = '<div class="empty">该工件无法只读预览：' + esc(error.message) + "</div>";
  }
}

function syncCaseNavigation() {
  document.querySelectorAll(".case-item").forEach((button) => {
    const active = button.dataset.file === currentCase;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  $("#mobileCaseSelect").value = currentCase || "";
  const index = allCases.findIndex((item) => item.file === currentCase);
  $("#caseIndex").textContent = String(Math.max(0, index) + 1).padStart(2, "0");
}

/* ---- URL hash 深链：#case=<file> / #project，可分享、刷新与前进后退保留视图 ---- */
let lastWrittenHash = "";
let projectLoadVersion = 0;

/** 用 pushState 写锚点：不产生 hashchange，前进/后退由 popstate 驱动。 */
function writeHash(hash) {
  if (!hash || location.hash === hash) return;
  lastWrittenHash = hash;
  history.pushState({ anchor: hash }, "", hash);
}

function caseHash(file) {
  return "#case=" + encodeURIComponent(file);
}

/** 解析当前 hash → {view:'case'|'project', file?}；无法识别返回 null。 */
function parseHash() {
  const raw = location.hash.replace(/^#/, "");
  if (raw === "project") return { view: "project" };
  if (raw.startsWith("case=")) {
    let file = "";
    try { file = decodeURIComponent(raw.slice("case=".length)); } catch { return null; }
    if (allCases.some((item) => item.file === file)) return { view: "case", file };
  }
  return null;
}

/** 手打地址的预检：语法合法但案例名未知（init 前 allCases 尚未载入时使用）。 */
function looksLikeCaseAnchor() {
  const raw = location.hash.replace(/^#/, "");
  return raw.startsWith("case=") && raw.length > 5;
}

/** 当前应处于的合法 hash（用于把非法/空白 hash 归一）。 */
function normalizeAnchor() {
  if (viewMode === "project") return "#project";
  const file = currentCase || (allCases[0] || {}).file;
  return file ? caseHash(file) : "";
}

async function applyHashTarget(target) {
  if (target.view === "project") loadProject();
  else await loadCase(target.file, { force: currentCase !== target.file || viewMode !== "case" });
}

async function handleNavigation() {
  // 前进/后退或手动改地址栏触发的 hashchange：统一按目标导航
  const target = parseHash();
  if (!target) {
    if (location.hash !== "" && location.hash !== "#") {
      toast("地址无法识别：" + location.hash + "，已回到当前内容", true);
    }
    const anchor = normalizeAnchor();
    if (anchor && anchor !== location.hash) {
      history.replaceState({ anchor }, "", anchor);
      return handleNavigation();
    }
    return;
  }
  await applyHashTarget(target);
}

window.addEventListener("hashchange", () => {
  if (location.hash === lastWrittenHash) return; // pushState 写入的锚点无需回退重放
  handleNavigation();
});
window.addEventListener("popstate", handleNavigation);

function showSkeleton() {
  const rounds = $("#rounds");
  rounds.setAttribute("aria-busy", "true");
  rounds.innerHTML = '<div class="round skel" style="min-height:100px"></div><div class="round skel" style="min-height:100px"></div>';
  $("#stats").innerHTML = '<div class="stat skel"></div>'.repeat(4);
  $("#events").innerHTML = "";
}

async function loadCase(file, options = {}) {
  if (!file) return;
  if (!options.force && file === currentCase && viewMode === "case") return;
  setView("case");
  const version = ++loadVersion;
  currentCase = file;
  metricKey = null;
  evFilter = "all";
  syncCaseNavigation();
  if (location.hash !== caseHash(file)) writeHash(caseHash(file));
  showSkeleton();
  try {
    const data = await fetchJSON("/api/case?name=" + encodeURIComponent(file));
    if (version !== loadVersion) return;
    $("#rounds").removeAttribute("aria-busy");
    caseData = data;
    $("#caseTitle").textContent = data.title;
    $("#caseDesc").textContent = data.desc + " · 从 " + data.events_count + " 条事件重建探索轨迹";
    renderStats(data);
    renderTrend(data);
    renderInsight(data);
    renderRounds(data);
    renderEvents(data);
    document.title = data.title + " · ML Research Log";
    $("#rounds").removeAttribute("aria-busy");
    if (options.focus !== false) focusMainHeading();
  } catch (error) {
    if (version !== loadVersion) return;
    $("#rounds").removeAttribute("aria-busy");
    toast("案例载入失败：" + error.message, true);
    $("#rounds").innerHTML = '<div class="empty">案例载入失败。<button type="button" class="mini-btn retry-case">重试</button></div>';
    document.querySelectorAll(".retry-case").forEach((button) => button.addEventListener("click", () => loadCase(file, { force: true })));
    $("#events").innerHTML = "";
  }
}

/** 视图切换后把焦点交给主标题，读屏与键盘用户能感知内容已更新。 */
function focusMainHeading() {
  const heading = viewMode === "project" ? $("#gateTitle") : $("#caseTitle");
  if (!heading) return;
  try { heading.focus({ preventScroll: true }); } catch { heading.focus(); }
}

async function init() {
  try {
    const project = await fetchJSON("/api/project").catch(() => null);
    const usableProjects = ((project && project.projects) || []).filter((item) => item && item.configured !== false);
    if (project && project.configured && usableProjects.length) {
      projectData = usableProjects[0];
      $("#projectNav").classList.remove("hidden");
      $("#projectName").textContent = projectData.manifest?.project_id || projectData.project || "MMS 项目";
      $("#projectGate").textContent = "门禁 " + (projectData.manifest?.current_gate || "—") + " · " + ((projectData.artifacts || []).filter((item) => item.exists).length) + " 个工件";
    }
    allCases = await fetchJSON("/api/cases");
    $("#caseTotal").textContent = String(allCases.length).padStart(2, "0");
    $("#caseList").innerHTML = allCases.map((item, index) => `<button type="button" class="case-item" data-file="${esc(item.file)}">
      <span class="case-number">${String(index + 1).padStart(2, "0")}</span>
      <span class="c-title">${esc(item.title)}</span>
      <span class="c-meta">${item.rounds} 轮 <i></i> ${item.events_count} 事件</span>
    </button>`).join("");
    $("#mobileCaseSelect").innerHTML = allCases.map((item, index) => `<option value="${esc(item.file)}">${String(index + 1).padStart(2, "0")} · ${esc(item.title)}</option>`).join("");
    syncCaseNavigation();
    const target = parseHash();
    if (target && target.view === "project") {
      await loadProject();
      return;
    }
    let fallbackFile = null;
    if (target && target.file) {
      fallbackFile = target.file;                      // hash 命中已知案例
    } else if (looksLikeCaseAnchor()) {
      fallbackFile = "events_credit.jsonl";            // 未知/损坏的 case= ：落回默认档案
      toast("地址中的案例不存在：" + location.hash + "，已打开默认档案", true);
    } else {
      fallbackFile = "events_credit.jsonl";            // 无 hash 或无法识别：默认档案
    }
    const chosen = allCases.find((item) => item.file === fallbackFile) || allCases[0];
    if (chosen) {
      await loadCase(chosen.file, { force: true });
      writeHash(caseHash(chosen.file));                // 把 URL 归一到实际渲染的案例
    }
  } catch (error) {
    toast("无法载入案例列表：" + error.message, true);
    $("#caseTitle").textContent = "无法连接回放服务";
    $("#caseDesc").textContent = "请使用 python frontend/server.py 启动服务，不要直接双击 HTML。";
    $("#rounds").innerHTML = '<div class="empty">未能连接本地回放服务。</div>';
  }
}

$("#caseList").addEventListener("click", (event) => {
  const button = event.target.closest(".case-item");
  if (!button) return;
  // 只写 hash，渲染统一交给 hashchange（单一事实源）；同案例重点击也回案例视图
  writeHash(caseHash(button.dataset.file));
});
$("#mobileCaseSelect").addEventListener("change", (event) => writeHash(caseHash(event.target.value)));
$("#projectEntry").addEventListener("click", () => writeHash("#project"));
$("#backToCases").addEventListener("click", () => {
  const target = currentCase || (allCases[0] || {}).file;
  if (target) writeHash(caseHash(target));
});
$("#gateArtifacts").addEventListener("click", (event) => {
  const button = event.target.closest(".artifact-view");
  if (button) previewArtifact(button.dataset.name);
});
$("#metricChoices").addEventListener("click", (event) => {
  const button = event.target.closest(".metric-choice");
  if (!button || !caseData) return;
  metricKey = button.dataset.metric;
  renderStats(caseData);
  renderTrend(caseData);
  renderRounds(caseData);
});
$("#rounds").addEventListener("click", (event) => {
  const button = event.target.closest(".round-head");
  if (!button) return;
  const round = button.closest(".round");
  const expanded = round.classList.toggle("is-expanded");
  button.setAttribute("aria-expanded", String(expanded));
});
$("#toggleRounds").addEventListener("click", () => {
  const rounds = [...document.querySelectorAll("#rounds .round")];
  if (!rounds.length) return;
  const shouldExpand = rounds.some((round) => !round.classList.contains("is-expanded"));
  rounds.forEach((round) => {
    round.classList.toggle("is-expanded", shouldExpand);
    round.querySelector(".round-head").setAttribute("aria-expanded", String(shouldExpand));
  });
  $("#toggleRounds").textContent = shouldExpand ? "全部收起" : "全部展开";
});
$("#evFilters").addEventListener("click", (event) => {
  const button = event.target.closest(".evf");
  if (!button || !caseData) return;
  evFilter = button.dataset.filter;
  renderEvents(caseData);
});
function closeHelp() { $("#helpModal").classList.add("hidden"); }
$("#helpBtn").addEventListener("click", () => $("#helpModal").classList.remove("hidden"));
$("#helpClose").addEventListener("click", closeHelp);
$("#helpModal").addEventListener("click", (event) => { if (event.target === $("#helpModal")) closeHelp(); });
document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeHelp(); });
init();
