"use strict";

const byId = (id) => document.getElementById(id);
const format = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 9 });
const taskNames = { regression: "回归", binary: "二分类", multiclass: "多分类" };
const roleNames = { train: "训练", dev: "开发验证", test: "封存测试" };
const strategies = { group: "分组", stratified_group: "分组分层", iid: "随机" };
const sections = [
  ["flow", "流程"],
  ["data", "数据与预处理"],
  ["results", "结果"],
  ["records", "复现记录"],
];
const statuses = {
  synthetic_ready: "模拟示例已就绪",
  awaiting_review: "等待验收",
  awaiting_freeze: "等待冻结",
  accepted: "已验收",
  pass: "通过",
  warning: "需关注",
  blocked: "待处理",
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function anchor(label, id) {
  const link = element("a", label);
  link.href = `#${id}`;
  return link;
}

function count(value) {
  return Number.isFinite(value) ? format.format(value) : "—";
}

function targetRange(metrics) {
  const values = metrics.target_range;
  return Array.isArray(values) && values.length === 2 ? values.map(count).join(" 至 ") : "—";
}

function badge(node, status) {
  const text = statuses[status];
  node.hidden = !text;
  if (text) {
    node.dataset.level = status;
    node.textContent = text;
  }
  return node;
}

function panel(title, description) {
  const section = element("section", undefined, "panel");
  section.append(element("h3", title));
  if (description) section.append(element("p", description, "muted"));
  return section;
}

function metricList(entries) {
  const list = element("dl", undefined, "metrics-grid");
  for (const [label, value] of entries) {
    if (value === undefined || value === null || value === "") continue;
    const field = element("div", undefined, "metric");
    field.append(element("dt", label), element("dd", count(value)));
    list.append(field);
  }
  return list;
}

function facts(entries) {
  const list = element("dl", undefined, "facts");
  for (const [label, value, mono] of entries) {
    if (value === undefined || value === null || value === "") continue;
    const answer = element("dd");
    answer.append(mono ? element("code", value) : value);
    list.append(element("dt", label), answer);
  }
  return list;
}

function dataTable(caption, headings, rows) {
  const scroll = element("div", undefined, "scroller");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", caption);
  const table = element("table");
  table.append(element("caption", caption));
  const head = element("tr");
  for (const heading of headings) {
    const cell = element("th", heading);
    cell.scope = "col";
    head.append(cell);
  }
  table.createTHead().append(head);
  const body = table.createTBody();
  for (const [rowLabel, ...values] of rows) {
    const row = element("tr");
    const label = element("th", rowLabel);
    label.scope = "row";
    row.append(label);
    for (const value of values) {
      const cell = element("td");
      if (typeof value === "object" && value !== null) {
        cell.textContent = value.text;
        if (value.numeric) cell.className = "counts";
        if (value.missing) cell.dataset.missing = "true";
      } else {
        cell.textContent = value;
      }
      row.append(cell);
    }
    body.append(row);
  }
  scroll.append(table);
  return scroll;
}

function leakagePanel(task) {
  const section = panel("标签泄漏检查", task.input_scope);
  const leakage = task.leakage ?? {};
  const checks = Array.isArray(leakage.checks) ? leakage.checks : [];
  if (checks.length) {
    const list = element("ul", undefined, "audit-list");
    for (const check of checks) {
      const item = element("li");
      item.append(badge(element("span", undefined, "badge"), check.status), element("strong", check.label));
      if (check.detail) item.append(element("p", check.detail, "audit-detail"));
      list.append(item);
    }
    section.append(list);
  }
  const exclusions = Array.isArray(leakage.excluded) ? leakage.excluded : [];
  if (exclusions.length) {
    const rows = exclusions.map((column) => [column.column ?? String(column), column.reason ?? "—"]);
    section.append(dataTable("排除列与理由", ["列名", "理由"], rows));
  }
  return section;
}

function featuresPanel(task) {
  const section = panel("输入特征", task.input_scope);
  section.append(facts([
    [task.task_type === "regression" ? "目标列" : "标签列", targetName(task)],
    ["登记样本", count(task.rows)],
    ["选用特征", count(task.feature_count)],
  ]));
  const selected = Array.isArray(task.features) ? task.features : [];
  if (selected.length) {
    const missing = new Map((task.data_quality ?? []).filter((item) => item.code === "missing_values")
      .map((item) => [item.column, item.count]));
    const rows = selected.map((column) => [
      column, { numeric: "数值", categorical: "类别" }[task.feature_types?.[column]] ?? "—",
      { text: count(missing.get(column) ?? 0), numeric: true },
    ]);
    section.append(dataTable("选用特征及缺失量", ["列名", "类型", "缺失行数"], rows));
  }
  return section;
}

function duplicatePanel(task) {
  const section = panel("重复输入分组", "按所选特征识别完全相同的输入，同一组的样本在每次划分中都留在同一侧。");
  const groups = task.duplicates ?? {};
  const metrics = metricList([
    ["输入组", groups.group_count],
    ["重复组", groups.duplicate_group_count],
    ["重复样本行", groups.rows_in_duplicate_groups],
    ["最大组行数", groups.largest_group],
    [task.task_type === "regression" ? "目标值不同的组" : "标签不同的组", groups.conflicting_target_groups],
    ["跨角色或内折组", task.freeze?.crossing_groups],
  ]);
  if (metrics.children.length) section.append(metrics);
  if (groups.note) section.append(element("p", groups.note, "muted"));
  return section;
}

function distributionPanel(task) {
  const freeze = task.freeze ?? {};
  const labels = Array.isArray(task.labels) ? task.labels : [];
  const roles = Array.isArray(freeze.roles) ? freeze.roles : [];
  const folds = Array.isArray(freeze.inner_folds) ? freeze.inner_folds : [];
  const section = panel("冻结划分与逐折分布", freeze.note);
  const columns = ["样本数", "输入组数", ...labels];
  function cells(metrics) {
    const sizes = [{ text: count(metrics.rows), numeric: true }, { text: count(metrics.groups), numeric: true }];
    if (labels.length) {
      return [...sizes, ...labels.map((label) => {
        const value = metrics.class_counts?.[label];
        return { text: count(value), numeric: true, missing: value === 0 };
      })];
    }
    return [...sizes, { text: targetRange(metrics), numeric: true }];
  }
  if (!labels.length) columns.push(task.target_unit ? `目标范围（${task.target_unit}）` : "目标范围");
  if (roles.length) {
    section.append(dataTable("外层角色分布", ["角色", ...columns], roles.map((role) => [
      roleNames[role.role] ?? role.role, ...cells(role),
    ])));
  }
  if (folds.length) {
    const rows = folds.flatMap((fold) => [
      [`第 ${fold.fold} 折 · 拟合`, ...cells(fold.fit ?? {})],
      [`第 ${fold.fold} 折 · 验证`, ...cells(fold.validation ?? {})],
    ]);
    section.append(dataTable("训练范围内的拟合与验证折", ["折内角色", ...columns], rows));
  }
  if (freeze.error) {
    section.append(element("p", freeze.error, "notice"));
  }
  return section;
}

function classCoverage(task) {
  const labels = task.labels ?? [];
  const folds = task.freeze?.inner_folds ?? [];
  if (!labels.length || !folds.length) return null;
  const covered = folds.filter(({ fit, validation }) => labels.every((label) =>
    fit?.class_counts?.[label] > 0 && validation?.class_counts?.[label] > 0)).length;
  return `${covered} / ${folds.length} 折的拟合与验证集均含所有类别`;
}

function freezePanel(task, coverage) {
  const freeze = task.freeze ?? {};
  const section = panel("冻结协议", "封存测试只显示划分汇总。");
  section.append(facts([
    ["协议", freeze.protocol_id, true],
    ["策略", strategies[freeze.strategy] ?? freeze.strategy],
    ["交叉验证折数", freeze.folds == null ? null : count(freeze.folds)],
    ["随机种子", freeze.seed == null ? null : count(freeze.seed)],
    ["跨角色或内折组", freeze.crossing_groups == null ? null : count(freeze.crossing_groups)],
    ["类别覆盖", coverage],
  ]));
  return section;
}

function sourcePanel(task) {
  const section = panel("数据与协议来源");
  const source = task.source ?? {};
  const freeze = task.freeze ?? {};
  const artifacts = task.artifacts ?? {};
  let filename = source.filename;
  if (filename && typeof source.url === "string") {
    try {
      const url = new URL(source.url);
      if (url.protocol === "https:" || url.protocol === "http:") {
        const link = element("a", filename);
        link.href = url.href;
        link.target = "_blank";
        link.rel = "noopener";
        filename = link;
      }
    } catch {
      // The filename still identifies the supplied source.
    }
  }
  section.append(facts([
    ["来源文件", filename],
    ["生成器", source.generator, true],
    ["数据生成种子", source.seed],
    ["来源提交", source.git_sha, true],
    ["来源 SHA-256", source.sha256, true],
    ["项目 ID", task.project_id, true],
    ["数据 ID", artifacts.dataset_id ?? task.dataset_id, true],
    ["登记数据 SHA-256", artifacts.dataset_sha256, true],
    ["冻结协议", freeze.protocol_id, true],
    ["冻结划分 SHA-256", freeze.assignments_sha256, true],
  ]));
  return section;
}

function targetName(task) {
  return task.target_unit ? `${task.target}（${task.target_unit}）` : task.target;
}

function showWorkflow(task, report, article, { status, ready, auditLevel }) {
  const kind = taskNames[task.task_type] ?? task.task_type;
  const freeze = task.freeze ?? {};
  const audit = task.leakage?.checks ?? [];
  const steps = [
    {
      phase: "方案", name: task.title, status: kind,
      description: "当前任务的预测目标与样本范围。",
      fields: [["目标", targetName(task)], ["样本", count(task.rows)], ["类别", task.labels?.join("、")]],
    },
    {
      phase: "数据与切分", name: report.data_kind === "synthetic" ? "模拟数据登记与重复分组" : "公开数据登记与重复分组",
      status: freeze.status === "FROZEN" ? "已冻结" : "待冻结",
      description: "以入模特征识别重复输入，冻结训练、开发验证与封存测试的分组边界。",
      fields: [
        ["来源文件", task.source?.filename],
        ["输入组数", count(task.duplicates?.group_count)],
        ["切分策略", strategies[freeze.strategy] ?? freeze.strategy],
      ],
      view: "data", link: "查看数据与分组",
    },
    {
      phase: "预处理", name: "输入特征与标签泄漏检查",
      status: statuses[auditLevel] ?? (audit.length ? "已检查" : "待检查"), level: auditLevel,
      description: "登记候选特征的类型及缺失情况，检查目标列和可识别的标签代理列。",
      fields: [["选用特征", count(task.feature_count)], ["排除列", count(task.leakage?.excluded?.length)]],
      view: "data", link: "查看特征与排除列",
    },
    {
      phase: "算法", name: "模型与调参",
      status: ready ? "可进入第 2 阶段" : "预检通过后开始",
      description: "第 2 阶段的模块运行使用当前任务的冻结协议。",
      fields: [["预检时的训练运行", count(report.training_runs)]],
    },
    {
      phase: "验证与结论", name: "角色与逐折分布",
      status: freeze.inner_folds?.length ? "分布已生成" : "待生成",
      description: "查看外层角色与内折拟合、验证子集的样本数及目标分布。",
      fields: [["交叉验证折数", count(freeze.folds)], ["跨角色或内折组", count(freeze.crossing_groups)]],
      view: "results", link: "查看冻结划分与逐折分布",
    },
    {
      phase: "决策", name: "第 1 阶段冻结预检", status: statuses[status], level: status,
      description: "数据来源、冻结协议和验收报告可在复现记录中核对。",
      fields: [["状态", statuses[status]], ["冻结协议", freeze.protocol_id, true]],
      view: "records", link: "查看复现记录",
    },
  ];
  const buttons = [];
  const content = article.querySelector("[data-inspect-content]");
  const workflow = article.querySelector("[data-workflow-steps]");
  const link = article.querySelector("[data-inspect-link]");
  content.id = `${article.id}-inspector`;
  const titleId = `${content.id}-title`;
  content.closest("aside").setAttribute("aria-labelledby", titleId);
  function inspect(index) {
    const step = steps[index];
    buttons.forEach((button, buttonIndex) => button.setAttribute("aria-pressed", String(buttonIndex === index)));
    const title = element("h3", step.phase);
    title.id = titleId;
    content.replaceChildren(title, element("p", step.description, "muted"), facts(step.fields));
    link.hidden = !step.view;
    link.textContent = step.link ?? "";
    if (step.view) link.href = `#${article.id}-${step.view}`;
    else link.removeAttribute("href");
  }
  workflow.replaceChildren(...steps.map((step, index) => {
    const row = element("li");
    const button = element("button", undefined, "workflow-step");
    button.type = "button";
    button.setAttribute("aria-controls", content.id);
    const status = element("span", step.status, "node-status");
    if (step.level) status.dataset.level = step.level;
    button.append(element("strong", step.name), status);
    button.addEventListener("click", () => inspect(index));
    buttons.push(button);
    row.append(element("span", step.phase, "stage-name"), button);
    return row;
  }));
  inspect(0);
}

function renderTaskSummary(article, task, { synthetic, status, ready, auditLevel, coverage }) {
  const context = article.querySelector("[data-task-context]");
  context.textContent = synthetic ? "第 1 阶段 · 模拟数据预检" : `第 1 阶段 · ${taskNames[task.task_type] ?? "公开数据"}预检`;
  context.hidden = false;
  badge(article.querySelector("[data-task-status]"), status);

  const missing = (task.data_quality ?? []).filter((item) =>
    item.code === "missing_values" && task.features?.includes(item.column) && item.count > 0);
  const onlyMissing = missing.length === 1 ? missing[0] : null;
  const missingLabel = onlyMissing?.column === "cure_temp_c" ? "条温度缺失"
    : onlyMissing ? `条 ${onlyMissing.column} 缺失` : "项特征有缺失";
  const items = [
    [task.rows, synthetic ? "条测量" : "条样本", "features"],
    [task.duplicates?.group_count, synthetic ? "个配方" : "个输入组", "duplicates"],
    [Array.isArray(task.data_quality) ? (onlyMissing?.count ?? missing.length) : null, missingLabel, "features"],
    [task.freeze?.crossing_groups, "个跨分区组", "freeze"],
  ];
  article.querySelector("[data-summary-metrics]").replaceChildren(...items
    .filter(([value]) => Number.isFinite(value))
    .map(([value, label, panelId]) => {
      const link = anchor("", `${article.id}-${panelId}`);
      link.className = "summary-metric";
      link.append(element("strong", count(value), "summary-value"), element("span", label, "summary-label"));
      return link;
    }));

  const leakage = article.querySelector("[data-summary-leakage]");
  const excludedCopy = synthetic && task.leakage?.excluded?.some(({ column }) => column === "post_test_strength_copy_mpa")
    && task.leakage?.checks?.some((check) => check.label === "后测字段排除" && check.status === "pass");
  leakage.href = `#${article.id}-leakage`;
  if (auditLevel) {
    leakage.dataset.level = auditLevel;
    leakage.textContent = `标签泄漏检查 · ${statuses[auditLevel]}`;
  } else if (excludedCopy) {
    leakage.textContent = "已排除后测强度副本";
  } else {
    const passed = task.leakage?.checks?.length && task.leakage.checks.every((check) => check.status === "pass");
    leakage.textContent = passed ? "标签泄漏检查通过" : "查看标签泄漏检查";
  }

  if (coverage) {
    const coverageLink = article.querySelector("[data-summary-coverage]");
    coverageLink.href = `#${article.id}-distribution`;
    coverageLink.textContent = coverage;
    coverageLink.hidden = false;
  }

  const next = article.querySelector("[data-summary-next]");
  if (ready) {
    if (!synthetic && task.id) {
      next.href = `${next.getAttribute("href")}?task=${encodeURIComponent(task.id)}`;
    }
    next.textContent = "进入模块接入与运行";
  } else if (auditLevel === "blocked") {
    next.href = leakage.getAttribute("href");
    next.textContent = "查看待处理项";
  } else if (status === "blocked" || status === "awaiting_freeze") {
    next.href = `#${article.id}-results`;
    next.textContent = "查看冻结划分";
  } else {
    next.href = `#${article.id}-data`;
    next.textContent = "查看预检明细";
  }
  article.querySelector("[data-summary-source]").hidden = !synthetic || task.source?.path !== "sources/synthetic_pu_tensile.csv";
  article.querySelector("[data-task-summary]").hidden = false;
}

function renderTask(task, report, index, syntheticLanding) {
  const article = byId("task-template").content.firstElementChild.cloneNode(true);
  article.id = `task-${index + 1}`;
  const synthetic = report.data_kind === "synthetic";
  let title = article.querySelector("[data-task-title]");
  if (syntheticLanding) {
    const mainTitle = element("h1");
    mainTitle.dataset.taskTitle = "";
    title.replaceWith(mainTitle);
    title = mainTitle;
  }
  title.id = `${article.id}-title`;
  title.textContent = task.title;
  article.setAttribute("aria-labelledby", title.id);
  article.tabIndex = -1;
  const field = task.task_type === "regression" ? "目标列" : "标签列";
  const detail = [`${field} ${targetName(task)}`, `${count(task.feature_count)} 个输入特征`];
  if (task.labels?.length) detail.push(`标签 ${task.labels.join("、")}`);
  article.querySelector("[data-task-subtitle]").textContent = detail.join("  ·  ");
  const navigation = article.querySelector("[data-task-nav]");
  navigation.setAttribute("aria-label", `${task.title}内容`);
  navigation.replaceChildren(...sections.map(([section, label]) => {
    const target = article.querySelector(`[data-section="${section}"]`);
    target.id = `${article.id}-${section}`;
    target.tabIndex = -1;
    return anchor(label, target.id);
  }));
  const checks = task.leakage?.checks ?? [];
  const auditLevel = ["blocked", "warning"].find((level) => checks.some((check) => check.status === level));
  let status = report.status ?? "awaiting_review";
  if (auditLevel === "blocked" || task.freeze?.error || task.freeze?.crossing_groups > 0) {
    status = "blocked";
  } else if (task.freeze?.status !== "FROZEN") {
    status = "awaiting_freeze";
  }
  const ready = status === "accepted" || status === "synthetic_ready";
  const coverage = classCoverage(task);
  showWorkflow(task, report, article, { status, ready, auditLevel });
  const features = featuresPanel(task);
  const leakage = leakagePanel(task);
  const duplicates = duplicatePanel(task);
  const distribution = distributionPanel(task);
  const freeze = freezePanel(task, coverage);
  article.querySelector("[data-feature-panel]").append(features);
  article.querySelector("[data-audit-panel]").append(leakage, duplicates);
  article.querySelector("[data-distribution-panel]").append(distribution);
  article.querySelector("[data-freeze-panel]").append(freeze);
  article.querySelector("[data-source-panel]").append(sourcePanel(task));
  for (const [key, target] of Object.entries({ features, leakage, duplicates, distribution, freeze })) {
    target.id = `${article.id}-${key}`;
    target.tabIndex = -1;
  }
  renderTaskSummary(article, task, { synthetic, status, ready, auditLevel, coverage });
  return article;
}

function showReport(report, acceptance) {
  const tasks = report.tasks;
  const synthetic = report.data_kind === "synthetic";
  const syntheticLanding = synthetic && tasks.length === 1;
  const ready = acceptance?.status === "accepted" || report.status === "accepted";
  if (ready) report = { ...report, status: synthetic ? "synthetic_ready" : "accepted" };
  byId("report-title").textContent = synthetic ? "PU 模拟数据冻结预检" : "公开 PU 数据冻结预检";
  document.title = synthetic ? "模拟数据冻结预检 · 机器学习建模工作台" : "冻结预检 · 机器学习建模工作台";
  const projectHead = byId("project-head");
  projectHead.hidden = syntheticLanding;
  projectHead.classList.toggle("has-task-directory", !syntheticLanding);
  const sourceCount = new Set(tasks.map((task) => task.source?.filename).filter(Boolean)).size;
  const sourceType = synthetic ? "模拟 PU 表格" : "公开 PU 表格";
  const summary = [`${tasks.length} 项任务`, sourceCount && `${sourceCount} 份${sourceType}`];
  byId("overview").textContent = summary.filter(Boolean).join("  ·  ");
  const notes = Array.isArray(report.notes) ? report.notes : [];
  byId("notes-list").replaceChildren(...notes.map((note) => element("li", note)));
  const articles = tasks.map((task, index) => renderTask(task, report, index, syntheticLanding));
  const directory = byId("task-directory");
  directory.hidden = syntheticLanding;
  directory.replaceChildren(...articles.map((article, index) => anchor(tasks[index].title, article.id)));
  byId("task-list").replaceChildren(...articles);
  byId("load-state").hidden = true;
  byId("report").hidden = false;
  if (location.hash) byId(location.hash.slice(1))?.scrollIntoView();
}

async function loadReport() {
  byId("reload").hidden = true;
  byId("load-message").textContent = "正在读取报告…";
  try {
    const response = await fetch(byId("report-json").href, { cache: "no-store" });
    const payload = await response.json();
    if (response.ok && payload.ready && payload.report?.tasks?.length) {
      showReport(payload.report, payload.acceptance);
      return;
    }
    byId("load-message").textContent = payload.error || payload.message || "报告中尚待登记验收任务。";
  } catch {
    byId("load-message").textContent = "预检报告读取失败，请重新读取。";
  }
  byId("reload").hidden = false;
}

byId("reload").addEventListener("click", loadReport);
loadReport();
