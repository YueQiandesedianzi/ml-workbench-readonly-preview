"use strict";

const endpoint = "/api/workbench/stage3";
const byId = (id) => document.getElementById(id);
const deepLinkParent = new URLSearchParams(location.search).get("parent");
const slotNames = { algorithm: "算法", preprocessing: "预处理" };
const metricNames = {
  rmse: "RMSE", mae: "MAE", r2: "R²",
  balanced_accuracy: "平衡准确率", accuracy: "准确率", macro_f1: "宏平均 F1",
};
const formatMetric = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });
const formatPercent = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 2 });
const treeLayout = { step: 104, inset: 10, nodeHeight: 75 };
const state = {
  tasks: [],
  modules: new Map(),
  runs: [],
  rounds: [],
  hidden: new Set(),
  busy: false,
};

async function request(path = "", body) {
  const options = { cache: "no-store", credentials: "same-origin" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(endpoint + path, options);
  const data = await response.json();
  if (!response.ok || data.error) throw new Error(data.error || "暂时无法读取轮次，请重试。");
  return data;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function selectOptions(select, items, placeholder, preferred = "") {
  const options = items.map(([value, label]) => new Option(label, value));
  if (!options.length) {
    const empty = new Option(placeholder, "");
    empty.disabled = true;
    options.push(empty);
  }
  select.replaceChildren(...options);
  if (items.some(([value]) => value === preferred)) select.value = preferred;
}

function sortedRounds(runs) {
  const byTime = [...runs].sort((a, b) =>
    (a.started_at ?? "").localeCompare(b.started_at ?? "") || a.id.localeCompare(b.id));
  const byId = new Map(byTime.map((run) => [run.id, run]));
  const visited = new Set();
  const result = [];
  function visit(run) {
    if (visited.has(run.id)) return;
    visited.add(run.id);
    const parent = byId.get(run.parent_id);
    if (parent) visit(parent);
    result.push(run);
  }
  for (const run of byTime) visit(run);
  return result;
}

function runModule(run, slot) {
  const preprocessing = slot === "preprocessing";
  const id = preprocessing ? run.preprocessing_id : run.module_id;
  const saved = state.modules.get(id);
  return {
    id,
    name: saved?.name ?? (id || (preprocessing ? "默认预处理" : "算法")),
    commit: preprocessing ? run.preprocessing_git_commit : run.git_commit,
    source: (preprocessing ? run.preprocessing_source_sha256 : run.source_sha256) ?? saved?.source_sha256,
    params: preprocessing ? run.preprocessing_params : run.params,
  };
}

function roundLabel(entry) {
  return "第 " + entry.number + " 轮 · " + runModule(entry.run, "algorithm").name;
}

function reference(text, label) {
  const code = element("code", text.length > 14 ? text.slice(0, 12) + "…" : text);
  code.title = label + " " + text;
  return code;
}

function shadowHeader(visible) {
  const row = element("tr", undefined, "column-labels");
  for (const [index, entry] of [null, ...visible].entries()) {
    const heading = element("th");
    heading.scope = "col";
    heading.id = entry ? "column-" + entry.run.id : "column-phase";
    heading.append(element("span", index ? roundLabel(entry) : "流程阶段"));
    row.append(heading);
  }
  return row;
}

function phaseHeading(text, id) {
  const heading = element("th", text, "phase-cell");
  heading.scope = "row";
  heading.id = id;
  return heading;
}

function edge(tree, x, y, width, height) {
  const segment = element("span", undefined, "tree-edge");
  segment.setAttribute("aria-hidden", "true");
  for (const [name, value] of [["x", x], ["y", y], ["edge-width", width], ["edge-height", height]]) {
    segment.style.setProperty("--" + name, value);
  }
  tree.append(segment);
}

function renderLineage(visible) {
  const tree = element("div", undefined, "lineage");
  const columns = visible.length;
  const placements = new Map();
  const all = new Map(state.rounds.map((entry) => [entry.run.id, entry]));
  const { step, inset, nodeHeight } = treeLayout;
  let tiers = 1;
  tree.style.setProperty("--round-columns", columns);
  tree.style.setProperty("--lineage-step", step + "px");
  tree.style.setProperty("--node-inset", inset + "px");
  tree.style.setProperty("--node-height", nodeHeight + "px");

  for (const [column, entry] of visible.entries()) {
    const { run, number } = entry;
    const parent = placements.get(run.parent_id);
    const x = (column + 0.5) * 100 / columns;
    const depth = parent ? parent.depth + 1 : 0;
    const top = depth * step + inset;
    placements.set(run.id, { x, depth });
    tiers = Math.max(tiers, depth + 1);
    if (parent) {
      const start = parent.depth * step + inset + nodeHeight;
      const elbow = top - 10;
      edge(tree, parent.x + "%", start + "px", "1px", elbow - start + "px");
      edge(tree, Math.min(parent.x, x) + "%", elbow + "px", Math.abs(x - parent.x) + "%", "1px");
      edge(tree, x + "%", elbow + "px", "1px", "10px");
    }
    const node = element("div", undefined, "round-node");
    node.style.setProperty("--node-column", column + 1);
    node.style.setProperty("--node-tier", depth + 1);
    const name = element("strong", roundLabel(entry));
    name.title = name.textContent;
    const previous = all.get(run.parent_id);
    const lineage = previous ? "来自第 " + previous.number + " 轮" + (parent ? "" : "（父轮未显示）") : "起始轮次";
    const suffix = element("small", lineage + " · " + run.id);
    suffix.title = suffix.textContent;
    const branch = element("button", "从此轮开分支", "branch-node-button");
    branch.type = "button";
    branch.dataset.branchFrom = run.id;
    branch.setAttribute("aria-label", "从第 " + number + " 轮开分支");
    branch.disabled = state.busy;
    node.append(name, suffix, branch);
    tree.append(node);
  }
  tree.style.setProperty("--lineage-tiers", tiers);
  return tree;
}

function moduleContent(cell, run, slot) {
  const selected = runModule(run, slot);
  cell.append(element("strong", selected.name));
  if (run.changed_slot === slot && run.parent_id) {
    cell.classList.add("changed-module");
    cell.dataset.changedSlot = slot;
    cell.append(element("span", "已替换", "change-tag"));
  }
  if (selected.commit) {
    const detail = element("span", undefined, "cell-detail");
    detail.append(reference(selected.commit, "Git 提交"));
    cell.append(detail);
  }
  const params = Object.entries(selected.params ?? {}).map(([key, value]) => key + "=" + JSON.stringify(value));
  if (params.length) cell.append(element("span", params.join("、"), "cell-detail"));
}

function metricContent(cell, run, split) {
  const list = element("dl", undefined, "cell-metrics");
  for (const [metric, value] of Object.entries(run.metrics?.[split] ?? {})) {
    if (!Object.hasOwn(metricNames, metric)) continue;
    const formatter = ["balanced_accuracy", "accuracy"].includes(metric) ? formatPercent : formatMetric;
    list.append(element("dt", metricNames[metric]), element("dd", Number.isFinite(value) ? formatter.format(value) : "—"));
  }
  if (list.childElementCount) cell.append(list);
  else cell.append(element("span", "暂无结果", "muted"));
  const count = split === "oof" ? run.counts?.oof ?? run.counts?.train : run.counts?.dev;
  if (Number.isFinite(count)) cell.append(element("span", count + " 个样本", "cell-detail"));
}

function renderTree(visible) {
  const task = currentTask();
  const table = element("table", undefined, "flow-tree");
  table.setAttribute("aria-label", "轮次流程树与横向对照");
  table.style.setProperty("--min-table-width", 126 + 224 * visible.length + "px");
  const columns = element("colgroup");
  columns.append(element("col", undefined, "phase-column"));
  for (const _ of visible) columns.append(element("col"));
  const head = element("thead");
  head.append(shadowHeader(visible));
  const intro = element("tr");
  intro.append(phaseHeading("轮次关系", "phase-lineage"));
  const nodes = element("td", undefined, "lineage-cell");
  nodes.colSpan = visible.length;
  nodes.append(renderLineage(visible));
  intro.append(nodes);
  head.append(intro);
  const body = element("tbody");
  const rows = [
    ["data", "数据", (cell) => {
      cell.append(element("strong", task.title));
      if (Number.isFinite(task.rows)) cell.append(element("span", task.rows + " 行登记样本", "cell-detail"));
    }],
    ["freeze", "冻结划分", (cell, run) => {
      cell.append(reference(run.protocol_id, "冻结协议"));
      if (run.assignments_sha256) {
        const detail = element("span", undefined, "cell-detail");
        detail.append(reference(run.assignments_sha256, "划分 SHA-256"));
        cell.append(detail);
      }
    }],
    ["preprocessing", "预处理", (cell, run) => moduleContent(cell, run, "preprocessing")],
    ["algorithm", "算法", (cell, run) => moduleContent(cell, run, "algorithm")],
    ["oof", "折外验证", (cell, run) => metricContent(cell, run, "oof")],
    ["dev", "开发验证", (cell, run) => metricContent(cell, run, "dev")],
  ];
  for (const [key, label, render] of rows) {
    const row = element("tr");
    row.dataset.phase = key;
    row.append(phaseHeading(label, "phase-" + key));
    for (const { run } of visible) {
      const cell = element("td");
      cell.dataset.runId = run.id;
      cell.headers = "phase-" + key + " column-" + run.id;
      render(cell, run);
      row.append(cell);
    }
    body.append(row);
  }
  table.append(columns, head, body);
  return table;
}

function renderComparison() {
  const visible = state.rounds.filter(({ run }) => !state.hidden.has(run.id));
  const chart = byId("flow-scroll");
  const empty = byId("comparison-empty");
  chart.hidden = !visible.length;
  empty.hidden = !!visible.length;
  empty.textContent = state.rounds.length ? "当前隐藏了所有轮次。可以通过上方开关重新显示。" : "这个任务还没有已完成的轮次。";
  byId("change-legend").hidden = !visible.some(({ run }) => run.changed_slot);
  const scroll = chart.scrollLeft;
  chart.replaceChildren(...(visible.length ? [renderTree(visible)] : []));
  chart.scrollLeft = scroll;
}

function renderVisibility() {
  byId("visibility-controls").hidden = !state.rounds.length;
  const items = state.rounds.map((entry) => {
    const label = element("label", undefined, "round-choice");
    const input = element("input");
    input.type = "checkbox";
    input.value = entry.run.id;
    input.checked = !state.hidden.has(entry.run.id);
    label.append(input, element("span", roundLabel(entry)));
    return label;
  });
  byId("round-choices").replaceChildren(...items);
}

function currentTask() {
  return state.tasks.find(({ id }) => id === byId("iteration-task").value);
}

function currentParent() {
  return state.rounds.find(({ run }) => run.id === byId("branch-parent").value)?.run;
}

function replacements(parent, slot) {
  if (!parent) return [];
  const original = runModule(parent, slot);
  const taskType = slot === "preprocessing" ? "preprocessing"
    : currentTask()?.task_type === "regression" ? "regression" : "classification";
  return [...state.modules.values()].filter((module) => {
    if (module.task_type !== taskType || module.id === original.id) return false;
    if (original.source) return module.source_sha256 !== original.source;
    return !original.commit || module.git_commit !== original.commit;
  });
}

function renderBranchPlan() {
  const parent = currentParent();
  const slot = byId("branch-slot").value;
  const picked = state.modules.get(byId("branch-module").value);
  const panel = byId("branch-plan");
  panel.replaceChildren();
  panel.hidden = !parent;
  byId("branch-pickers").disabled = state.busy || !parent;
  byId("branch-module").disabled = !picked;
  byId("branch-submit").disabled = state.busy || !parent || !picked;
  byId("branch-hint").textContent = !parent ? "完成一次冻结任务运行后可以从该轮次开分支。"
    : !picked ? "暂无其他已收录的" + slotNames[slot] + "模块，可以在模块接入页收录。" : "";
  if (!parent) return;

  const original = runModule(parent, slot);
  const unchanged = slot === "algorithm" ? "preprocessing" : "algorithm";
  const facts = [
    ["本次替换", original.name + " → " + (picked?.name ?? "待选择")],
    ["沿用" + slotNames[unchanged], runModule(parent, unchanged).name],
    ["继承冻结划分", reference(parent.protocol_id, "冻结协议")],
  ];
  for (const [label, value] of facts) {
    const detail = element("dd");
    detail.append(value);
    panel.append(element("dt", label), detail);
  }
}

function renderBranchModules(preferred = "") {
  const options = replacements(currentParent(), byId("branch-slot").value);
  selectOptions(byId("branch-module"), options.map(({ id, name }) => [id, name]), "暂无其他已收录模块", preferred);
  renderBranchPlan();
}

function renderTask(parentId = "") {
  const task = currentTask();
  const items = task ? state.runs.filter((run) => run.task_id === task.id && run.protocol_id === task.protocol_id) : [];
  const selected = items.find((run) => run.id === parentId);
  const hash = (selected ?? items[0])?.assignments_sha256;
  state.rounds = sortedRounds(hash ? items.filter((run) => run.assignments_sha256 === hash) : items)
    .map((run, index) => ({ run, number: index + 1 }));
  const protocol = byId("protocol-note");
  protocol.replaceChildren();
  if (task?.protocol_id) {
    protocol.append("共用冻结划分 ", reference(task.protocol_id, "冻结协议"), " · 封存测试集保留到最终评估");
  }
  selectOptions(byId("branch-parent"), state.rounds.map((entry) =>
    [entry.run.id, roundLabel(entry) + " · " + entry.run.id]), "暂无历史轮次", parentId);
  renderBranchModules();
  renderVisibility();
  renderComparison();
}

function feedback(text, stateName) {
  const status = byId("branch-message");
  status.textContent = text;
  status.dataset.state = stateName;
}

async function load() {
  byId("iteration-status").textContent = "正在读取冻结任务与历史轮次。";
  byId("iteration-retry").hidden = true;
  try {
    const catalog = await request();
    if (!catalog.ready) throw new Error(catalog.message || "当前服务尚未配置冻结任务。");
    const synthetic = catalog.data_kind === "synthetic";
    byId("data-kind-badge").hidden = !synthetic;
    document.title = synthetic ? "模拟任务轮次流程树 · 机器学习建模工作台" : "轮次流程树 · 机器学习建模工作台";
    state.tasks = catalog.tasks ?? [];
    state.runs = catalog.runs ?? [];
    state.modules = new Map((catalog.modules ?? []).map((item) => [item.id, item]));
    const preferred = state.runs.find((item) => item.id === deepLinkParent)?.task_id ??
      state.tasks.find((item) => item.id === "tg-regression")?.id;
    selectOptions(byId("iteration-task"), state.tasks.map(({ id, title }) => [id, title]), "暂无冻结任务", preferred);
    byId("iteration-loading").hidden = true;
    byId("task-control").hidden = false;
    byId("iteration-workspace").hidden = false;
    renderTask(deepLinkParent ?? "");
    if (deepLinkParent && location.hash === "#new-branch") byId("new-branch").scrollIntoView();
  } catch (error) {
    byId("iteration-loading").hidden = false;
    byId("iteration-workspace").hidden = true;
    byId("task-control").hidden = true;
    byId("iteration-status").textContent = error.message || "读取失败，请重试。";
    byId("iteration-retry").hidden = false;
  }
}

byId("iteration-retry").addEventListener("click", load);
byId("iteration-task").addEventListener("change", () => {
  byId("branch-slot").value = "algorithm";
  feedback("", "");
  renderTask();
});
byId("round-choices").addEventListener("change", (event) => {
  const input = event.target;
  if (input.type !== "checkbox") return;
  if (input.checked) state.hidden.delete(input.value);
  else state.hidden.add(input.value);
  renderComparison();
});
byId("flow-scroll").addEventListener("click", (event) => {
  const button = event.target.closest("[data-branch-from]");
  if (!button || state.busy) return;
  byId("branch-parent").value = button.dataset.branchFrom;
  byId("branch-slot").value = "algorithm";
  feedback("", "");
  renderBranchModules();
  byId("new-branch").scrollIntoView({ block: "start" });
  byId("branch-slot").focus({ preventScroll: true });
});
byId("branch-parent").addEventListener("change", () => {
  feedback("", "");
  renderBranchModules();
});
byId("branch-slot").addEventListener("change", () => {
  feedback("", "");
  renderBranchModules();
});
byId("branch-module").addEventListener("change", renderBranchPlan);
byId("branch-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const parent = currentParent();
  const changed_slot = byId("branch-slot").value;
  const module_id = byId("branch-module").value;
  if (state.busy || !parent || !module_id) return;
  state.busy = true;
  byId("iteration-task").disabled = true;
  renderBranchPlan();
  renderComparison();
  feedback("正在沿用父轮的冻结划分运行分支。", "");
  try {
    const { run } = await request("/branch", { parent_id: parent.id, changed_slot, module_id });
    state.runs = [...state.runs.filter((item) => item.id !== run.id), run];
    state.hidden.delete(parent.id);
    state.hidden.delete(run.id);
    renderTask(run.id);
    byId("comparison").open = true;
    feedback("分支已完成并加入流程树。", "success");
    byId("comparison").scrollIntoView({ block: "start" });
  } catch (error) {
    feedback(error.message || "分支运行失败，请重试。", "error");
  } finally {
    state.busy = false;
    byId("iteration-task").disabled = false;
    renderBranchPlan();
    renderComparison();
  }
});
load();
