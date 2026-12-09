"use strict";

const maxSourceSize = 64 * 1024;
const byId = (id) => document.getElementById(id);
const endpoint = document.querySelector('meta[name="workbench-stage2-api"]')?.content || "/api/workbench/stage2";
const roundsPath = byId("open-rounds").getAttribute("href");
const displayNumber = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 6 });
const state = {
  ready: false,
  busy: false,
  tasks: [],
  modules: [],
  drafts: [],
  runs: [],
  templates: {},
  draftId: "",
  confirmedId: "",
  pendingFile: null,
  sourceView: "template",
};

async function request(path = "", body) {
  const options = { cache: "no-store", credentials: "same-origin" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.referrerPolicy = "same-origin";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(endpoint + path, options);
  const payload = await response.json().catch(() => ({}));
  if (response.status === 401 || response.status === 403) {
    throw new Error(payload.error || "模块工作区需要已登录的本地 DSH 所有者会话。");
  }
  if (!response.ok || payload.error) throw new Error(payload.error || "请求失败，请重试。");
  return payload;
}

function message(id, text = "", tone = "") {
  const feedback = byId(id);
  feedback.textContent = text;
  feedback.dataset.state = tone;
}

function fillOptions(element, entries, emptyText, selected, keepEmpty = false) {
  const options = entries.map(([value, label]) => new Option(label, value));
  if (emptyText && (keepEmpty || !entries.length)) options.unshift(new Option(emptyText, ""));
  element.replaceChildren(...options);
  if (options.some((option) => option.value === selected) && (selected || keepEmpty)) {
    element.value = selected;
  } else if (entries.length && !keepEmpty) {
    element.value = entries[0][0];
  }
}

function readParams(element) {
  try {
    const params = JSON.parse(element.value.trim() || "{}");
    if (params && typeof params === "object" && !Array.isArray(params)) return params;
  } catch {
    // Syntax errors receive the same message as invalid parameter types.
  }
  throw new Error("参数须填写为有效的 JSON 对象。");
}

function writeParams(element, params) {
  element.value = JSON.stringify(params ?? {}, null, 2);
}

function factList(container, entries) {
  container.replaceChildren();
  for (const [label, value, monospace] of entries) {
    if (value === undefined || value === null || value === "") continue;
    const heading = document.createElement("dt");
    const item = document.createElement("dd");
    heading.textContent = label;
    if (monospace) {
      const code = document.createElement("code");
      code.textContent = value;
      item.append(code);
    } else {
      item.textContent = value;
    }
    container.append(heading, item);
  }
}

function upsert(records, record) {
  return [record, ...records.filter((entry) => entry.id !== record.id)];
}

const currentDraft = () => state.drafts.find((draft) => draft.id === state.draftId);
const currentTask = () => state.tasks.find(({ id }) => id === byId("task-select").value);
const currentModule = () => state.modules.find(({ id }) => id === byId("module-select").value);
const currentPreprocessing = () => state.modules.find(({ id }) => id === byId("preprocessing-select").value);

function selectedDraftSource() {
  const draft = currentDraft();
  return state.pendingFile ?? (draft && { filename: draft.filename, source: draft.source });
}

function renderSource() {
  const uploadKind = byId("upload-kind").value;
  const upload = selectedDraftSource();
  const template = state.templates[uploadKind];
  const showUpload = state.sourceView === "upload" && typeof upload?.source === "string";
  byId("show-source").setAttribute("aria-pressed", String(showUpload));
  byId("show-template").setAttribute("aria-pressed", String(!showUpload));
  byId("source-caption").textContent = showUpload ? upload.filename : (template?.filename || "请选择模块类型。");
  const constructors = byId("template-constructors");
  constructors.hidden = showUpload || !template?.constructors?.length;
  constructors.textContent = template?.constructors?.length ? `可用构造器 ${template.constructors.join("、")}` : "";
  const hasDefaults = !showUpload && Object.keys(template?.params ?? {}).length > 0;
  byId("template-defaults").hidden = !hasDefaults;
  byId("template-param-values").textContent = hasDefaults ? JSON.stringify(template.params) : "";
  byId("preview-code").textContent = showUpload ? upload.source : (
    template?.source ?? (state.busy ? "正在读取模板…" : "未载入当前模块类型的模板。")
  );
}

function hasCurrentValidation() {
  const draft = currentDraft();
  if (draft?.status !== "validated" || !draft.validation_id) return false;
  try {
    return JSON.stringify(readParams(byId("draft-params"))) === JSON.stringify(draft.params ?? {});
  } catch {
    return false;
  }
}

function updateControls() {
  const blocked = !state.ready || state.busy;
  const draft = currentDraft();
  const templateAvailable = Boolean(state.templates[byId("upload-kind").value]?.source);
  byId("upload-fields").disabled = blocked;
  byId("review-fields").disabled = blocked || !state.drafts.length;
  byId("run-fields").disabled = blocked || !state.tasks.length;
  byId("save-draft").disabled = blocked || !state.pendingFile;
  byId("show-template").disabled = blocked || !templateAvailable;
  byId("show-source").disabled = blocked || !selectedDraftSource()?.source;
  byId("download-template").disabled = blocked || !templateAvailable;
  byId("draft-params").disabled = !draft;
  byId("validate-draft").disabled = blocked || !draft;
  byId("confirm-draft").disabled = blocked || !hasCurrentValidation();
  byId("run-params").disabled = !currentModule();
  byId("start-run").disabled = blocked || !currentTask() || !currentModule();
}

async function perform(messageId, waitingText, action) {
  if (state.busy) return;
  state.busy = true;
  updateControls();
  message(messageId, waitingText);
  try {
    await action();
  } catch (error) {
    message(messageId, error.message, "error");
  } finally {
    state.busy = false;
    updateControls();
  }
}

function renderChecks() {
  const draft = currentDraft();
  const confirmed = draft ? null : (
    state.modules.find((module) => module.id === state.confirmedId && module.checks?.length)
      ?? state.modules.find((module) => module.checks?.length)
  );
  const checks = (draft ?? confirmed)?.checks ?? [];
  const list = byId("checks-list");
  list.replaceChildren();
  for (const check of checks) {
    const entry = document.createElement("li");
    const status = document.createElement("span");
    status.className = "tag check-state";
    status.dataset.state = check.status;
    status.textContent = { pass: "通过", fail: "有问题", skipped: "未运行" }[check.status] ?? "待检查";
    const name = document.createElement("strong");
    name.textContent = check.label;
    entry.append(status, name);
    if (check.detail) {
      const detail = document.createElement("p");
      detail.className = "muted check-detail";
      detail.textContent = check.detail;
      entry.append(detail);
    }
    list.append(entry);
  }
  list.hidden = !checks.length;
  const smokeDescription = draft?.task_type === "preprocessing"
    ? "独立小样本会检查拟合与变换，并核对输出。"
    : "独立小样本会检查拟合与预测，并核对输出。";
  if (confirmed) {
    byId("checks-note").textContent = `已收录模块「${confirmed.name}」的校验记录。`;
  } else if (!draft) {
    byId("checks-note").textContent = "保存草稿后可检查模板，并使用独立小样本试跑。";
  } else if (draft.status === "validated" && !hasCurrentValidation()) {
    byId("checks-note").textContent = "当前参数与校验记录不同，请用新参数重新校验。";
  } else {
    byId("checks-note").textContent = smokeDescription;
  }
}

function renderDrafts(preferred = state.draftId) {
  const picker = byId("draft-select");
  fillOptions(picker, state.drafts.map((draft) => [draft.id, draft.name]), "暂无待收录草稿", preferred);
  selectDraft(picker.value);
}

function selectDraft(id) {
  state.draftId = id;
  const draft = currentDraft();
  writeParams(byId("draft-params"), draft?.params);
  if (draft?.source && !state.pendingFile) {
    byId("upload-kind").value = draft.task_type;
    state.sourceView = "upload";
  }
  renderChecks();
  renderSource();
  updateControls();
}

function renderRunSetup() {
  const task = currentTask();
  const module = currentModule();
  const preprocess = currentPreprocessing();
  factList(byId("run-setup"), [
    ["任务", task?.title],
    ["登记样本", typeof task?.rows === "number" ? displayNumber.format(task.rows) : null],
    ["分类标签", task?.labels?.join("、")],
    ["冻结协议", task?.protocol_id, true],
    ["算法", module?.name],
    ["算法 Git 提交", module?.git_commit, true],
    ["算法源码路径", module?.module_path, true],
    ["算法源码校验值", module?.source_sha256, true],
    ["预处理", preprocess?.name ?? "默认预处理"],
    ["预处理 Git 提交", preprocess?.git_commit, true],
    ["预处理源码路径", preprocess?.module_path, true],
  ]);
  byId("registered-source").hidden = !module?.source;
  byId("registered-code").textContent = module?.source ?? "";
  byId("preprocessing-source").hidden = !preprocess?.source;
  byId("preprocessing-code").textContent = preprocess?.source ?? "";
  byId("preprocessing-params-field").hidden = !preprocess;
  updateControls();
}

function taskModuleType(task) {
  return task.task_type === "regression" ? "regression" : "classification";
}

function renderRunPickers(preferred = byId("module-select").value, preferredPreprocess = byId("preprocessing-select").value) {
  const task = currentTask();
  const options = task ? state.modules.filter((module) => module.task_type === taskModuleType(task)) : [];
  const preprocesses = state.modules.filter((module) => module.task_type === "preprocessing");
  fillOptions(byId("module-select"), options.map((module) => [module.id, module.name]), "暂无适用的已收录算法", preferred);
  fillOptions(byId("preprocessing-select"), preprocesses.map((module) => [module.id, module.name]), "默认预处理", preferredPreprocess, true);
  writeParams(byId("run-params"), currentModule()?.params);
  writeParams(byId("preprocessing-params"), currentPreprocessing()?.params);
  renderRunSetup();
}

const metricNames = {
  rmse: "RMSE",
  mae: "MAE",
  r2: "R²",
  accuracy: "准确率",
  balanced_acc: "平衡准确率",
  balanced_accuracy: "平衡准确率",
  f1_macro: "宏平均 F1",
  macro_f1: "宏平均 F1",
  precision_macro: "宏平均精确率",
  macro_precision: "宏平均精确率",
  recall_macro: "宏平均召回率",
  macro_recall: "宏平均召回率",
  log_loss: "对数损失",
};

function metricPanel(title, scores) {
  const metrics = document.createElement("dl");
  metrics.className = "metric-grid";
  for (const [key, metric] of Object.entries(scores ?? {})) {
    const value = typeof metric === "object" && metric !== null ? metric.value : metric;
    if (!Number.isFinite(value) && !(value === null && key in metricNames)) continue;
    const box = document.createElement("div");
    const label = document.createElement("dt");
    const result = document.createElement("dd");
    label.textContent = metricNames[key] ?? key;
    result.textContent = value === null ? "—" : displayNumber.format(value);
    box.append(label, result);
    metrics.append(box);
  }
  if (!metrics.childElementCount) return null;
  const section = document.createElement("section");
  const heading = document.createElement("h3");
  heading.textContent = title;
  section.append(heading, metrics);
  return section;
}

function renderResult() {
  const run = state.runs.find(({ id }) => id === byId("run-select").value);
  const container = byId("result-metrics");
  const facts = byId("result-facts");
  const branch = byId("open-rounds");
  container.replaceChildren();
  facts.hidden = !run;
  branch.hidden = !run || !roundsPath;
  if (!run) {
    byId("results-note").textContent = "暂无运行记录。";
    container.hidden = true;
    return;
  }
  const task = state.tasks.find(({ id }) => id === run.task_id);
  const module = state.modules.find(({ id }) => id === run.module_id);
  const preprocess = state.modules.find(({ id }) => id === run.preprocessing_id);
  if (roundsPath) branch.href = `${roundsPath}?parent=${encodeURIComponent(run.id)}#new-branch`;
  byId("results-note").textContent = "折外和开发验证结果。";
  factList(facts, [
    ["运行编号", run.id, true],
    ["父轮次", run.parent_id, true],
    ["任务", task?.title ?? run.task_id],
    ["算法", module?.name ?? run.module_id],
    ["预处理", preprocess?.name ?? (run.preprocessing_id ? run.preprocessing_id : "默认预处理")],
    ["冻结协议", run.protocol_id, true],
    ["划分校验值", run.assignments_sha256, true],
    ["类别顺序", run.class_order?.join("、")],
    ["算法 Git 提交", run.git_commit, true],
    ["算法源码校验值", run.source_sha256, true],
    ["预处理 Git 提交", run.preprocessing_git_commit, true],
    ["预处理源码校验值", run.preprocessing_source_sha256, true],
    ["折外样本数", run.counts?.oof ?? run.counts?.train],
    ["开发验证样本数", run.counts?.dev],
  ]);
  const panels = [
    metricPanel("交叉验证折外", run.metrics?.oof),
    metricPanel("开发验证", run.metrics?.dev),
  ].filter(Boolean);
  container.append(...panels);
  container.hidden = !panels.length;
}

function renderRuns(preferred) {
  const options = state.runs.map((run) => {
    const task = state.tasks.find(({ id }) => id === run.task_id);
    const module = state.modules.find(({ id }) => id === run.module_id);
    return [run.id, [task?.title, module?.name, run.id].filter(Boolean).join(" · ")];
  });
  byId("run-history").hidden = !options.length;
  fillOptions(byId("run-select"), options, "", preferred);
  renderResult();
}

async function loadWorkspace() {
  state.busy = true;
  updateControls();
  byId("stage2-load").hidden = false;
  byId("retry-load").hidden = true;
  byId("workspace-note").textContent = "正在读取模板、草稿和冻结任务…";
  try {
    const catalog = await request();
    if (!catalog.ready) throw new Error(catalog.message || "当前服务未接入冻结预检和模块工作区。");
    const synthetic = catalog.data_kind === "synthetic";
    byId("data-kind-badge").hidden = !synthetic;
    byId("workspace-description").textContent = synthetic
      ? "在网页验证并收录算法和预处理模块，再按冻结划分运行 PU 拉伸强度示例。"
      : "在网页验证并收录算法和预处理模块，再按冻结划分运行公开 PU 任务。";
    document.title = synthetic ? "模拟任务模块接入与运行 · 机器学习建模工作台" : "模块接入与运行 · 机器学习建模工作台";
    state.tasks = catalog.tasks ?? [];
    state.templates = catalog.templates ?? {};
    state.drafts = catalog.drafts ?? [];
    state.modules = catalog.modules ?? [];
    state.runs = catalog.runs ?? [];
    state.ready = true;
    byId("stage2-load").hidden = true;
    const taskPicker = byId("task-select");
    const requestedTask = new URLSearchParams(location.search).get("task");
    fillOptions(taskPicker, state.tasks.map((task) => [task.id, task.title]), "暂无冻结任务", taskPicker.value || requestedTask);
    renderDrafts();
    renderRunPickers();
    renderRuns(byId("run-select").value);
  } catch (error) {
    state.ready = false;
    byId("workspace-note").textContent = error.message;
    byId("retry-load").hidden = false;
  } finally {
    state.busy = false;
    updateControls();
    renderSource();
  }
}

byId("module-file").addEventListener("change", async (event) => {
  const input = event.currentTarget;
  const file = input.files[0];
  state.pendingFile = null;
  updateControls();
  message("upload-message");
  if (!file) {
    renderSource();
    return;
  }
  try {
    if (!file.name.toLowerCase().endsWith(".py")) throw new Error("请选择 .py 文件。");
    if (file.size > maxSourceSize) throw new Error("文件超过 64 KiB。");
    const buffer = await file.arrayBuffer();
    if (input.files[0] !== file) return;
    let source;
    try {
      source = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(buffer);
    } catch {
      throw new Error("文件须使用 UTF-8 编码。");
    }
    if (!source.trim()) throw new Error("Python 文件为空。");
    if (!byId("module-name").value.trim()) byId("module-name").value = file.name.slice(0, -3).slice(0, 80);
    state.pendingFile = { filename: file.name, source };
    state.sourceView = "upload";
  } catch (error) {
    if (input.files[0] !== file) return;
    input.value = "";
    message("upload-message", error.message, "error");
  }
  renderSource();
  updateControls();
});

byId("upload-kind").addEventListener("change", () => {
  state.sourceView = "template";
  renderSource();
  updateControls();
});
for (const id of ["show-source", "show-template"]) {
  byId(id).addEventListener("click", () => {
    state.sourceView = id === "show-source" ? "upload" : "template";
    renderSource();
  });
}
byId("download-template").addEventListener("click", () => {
  const template = state.templates[byId("upload-kind").value];
  if (!template?.source) return;
  const link = document.createElement("a");
  const url = URL.createObjectURL(new Blob([template.source], { type: "text/x-python;charset=utf-8" }));
  link.href = url;
  link.download = template.filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
byId("upload-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!state.pendingFile) return;
  perform("upload-message", "正在保存草稿…", async () => {
    const name = byId("module-name").value.trim();
    if (!name) throw new Error("请填写模块名称。");
    const type = byId("upload-kind").value;
    const { filename, source } = state.pendingFile;
    const { draft } = await request("/drafts", {
      name,
      filename,
      source,
      task_type: type,
    });
    state.drafts = upsert(state.drafts, draft);
    state.pendingFile = null;
    byId("module-file").value = "";
    byId("module-name").value = "";
    renderDrafts(draft.id);
    message("upload-message", "草稿已保存，请在校验区检查模板并试跑。", "success");
  });
});

byId("draft-select").addEventListener("change", (event) => {
  message("review-message");
  selectDraft(event.currentTarget.value);
});
byId("draft-params").addEventListener("input", () => {
  message("review-message");
  renderChecks();
  updateControls();
});
byId("review-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!currentDraft()) return;
  perform("review-message", "正在检查模板并试跑…", async () => {
    const { draft } = await request("/validate", {
      draft_id: state.draftId,
      params: readParams(byId("draft-params")),
    });
    state.drafts = upsert(state.drafts, draft);
    renderDrafts(draft.id);
    if (draft.status === "validated") {
      message("review-message", "校验与试跑已通过，可以确认收录。", "success");
    } else {
      message("review-message", "校验未通过，请按记录调整草稿。", "error");
    }
  });
});
byId("confirm-draft").addEventListener("click", () => {
  if (!hasCurrentValidation()) return;
  const draft = currentDraft();
  perform("review-message", "正在确认收录并提交本地 Git…", async () => {
    const { module } = await request("/confirm", { draft_id: draft.id, validation_id: draft.validation_id });
    state.confirmedId = module.id;
    state.modules = upsert(state.modules, { ...module, checks: module.checks ?? draft.checks });
    state.drafts = state.drafts.filter(({ id }) => id !== draft.id);
    renderDrafts();
    if (module.task_type === "preprocessing") {
      renderRunPickers(byId("module-select").value, module.id);
    } else {
      const task = currentTask();
      if (!task || taskModuleType(task) !== module.task_type) {
        const matchingTask = state.tasks.find((entry) => taskModuleType(entry) === module.task_type);
        if (matchingTask) byId("task-select").value = matchingTask.id;
      }
      renderRunPickers(module.id);
    }
    message("review-message", `${module.name} 已提交到本地 Git，可以在运行区选用。`, "success");
  });
});

byId("task-select").addEventListener("change", () => {
  message("run-message");
  renderRunPickers();
});
byId("module-select").addEventListener("change", () => {
  message("run-message");
  writeParams(byId("run-params"), currentModule()?.params);
  renderRunSetup();
});
byId("preprocessing-select").addEventListener("change", () => {
  message("run-message");
  writeParams(byId("preprocessing-params"), currentPreprocessing()?.params);
  renderRunSetup();
});
byId("run-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!currentTask() || !currentModule()) return;
  perform("run-message", "正在按冻结划分运行任务…", async () => {
    const payload = {
      task_id: currentTask().id,
      module_id: currentModule().id,
      params: readParams(byId("run-params")),
    };
    if (currentPreprocessing()) {
      payload.preprocessing_id = currentPreprocessing().id;
      payload.preprocessing_params = readParams(byId("preprocessing-params"));
    }
    const { run } = await request("/run", payload);
    state.runs = upsert(state.runs, run);
    renderRuns(run.id);
    message("run-message", "运行已完成，结果已保存。", "success");
  });
});
byId("run-select").addEventListener("change", renderResult);
byId("retry-load").addEventListener("click", loadWorkspace);
loadWorkspace();
