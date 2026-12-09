const taskNames = { regression: '回归', binary: '二分类', multiclass: '多分类' }
const metricNames = { rmse: 'RMSE', mae: 'MAE', r2: 'R²', balanced_accuracy: '平衡准确率', accuracy: '准确率', macro_f1: 'Macro F1' }
const percentMetrics = new Set(['balanced_accuracy', 'accuracy'])
const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 })
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 })

function escape(value) {
  const escaped = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }
  return String(value ?? '—').replace(/[&<>"']/g, (character) => escaped[character])
}

function metricValue(name, value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  return (percentMetrics.has(name) ? percent : number).format(value)
}

function sourceCommit(value) {
  return typeof value === 'string' && value ? '<code title="' + escape(value) + '">' + escape(value.slice(0, 10)) + '</code>' : '—'
}

function renderRow({ task, run }) {
  const labels = Array.isArray(run.class_labels) && run.class_labels.length ? run.class_labels.join('、') : '—'
  const provenance = run.preprocessing_module ? '<small>预处理 ' + sourceCommit(run.preprocessing_module.git_sha) + '</small>' : ''
  return [
    '<tr><th scope="row">' + escape(task) + '<small><code>' + escape(run.id ?? run.run_id) + '</code></small></th>',
    '<td>' + escape(Object.hasOwn(taskNames, run.task_type) ? taskNames[run.task_type] : run.task_type) + '</td>',
    '<td>' + escape(Object.hasOwn(metricNames, run.primary_metric) ? metricNames[run.primary_metric] : run.primary_metric) + '</td>',
    '<td class="metric">' + metricValue(run.primary_metric, run.pooled_oof) + '</td>',
    '<td class="metric">' + metricValue(run.primary_metric, run.dev) + '</td>',
    '<td><span class="' + (run.verified === true ? 'verified' : 'pending') + '">' + (run.verified === true ? '已复核' : '待复核') + '</span></td>',
    '<td><code title="' + escape(run.assignments_sha256) + '">' + escape(run.protocol_id) + '</code><small>' + escape(labels) + '</small></td>',
    '<td>' + sourceCommit(run.algorithm.git_sha) + provenance + '</td></tr>',
  ].join('')
}

function renderTaskPicker(tasks, selectedTask, preflightIndex, enableModuleActions) {
  if (!tasks.length) return ''
  const anchor = preflightIndex < 0 ? '' : '#task-' + (preflightIndex + 1)
  const options = tasks.map((task) => {
    const selected = task.id === selectedTask?.id ? ' selected' : ''
    return '<option value="' + escape(task.id) + '"' + selected + '>' + escape(task.title) + '</option>'
  }).join('')
  const facts = selectedTask ? [
    '<dl class="task-facts"><div><dt>冻结协议</dt><dd><code>' + escape(selectedTask.freeze?.protocol_id) + '</code></dd></div>',
    '<div><dt>任务类型</dt><dd>' + escape(taskNames[selectedTask.task_type]) + '</dd></div>',
    selectedTask.labels?.length
      ? '<div><dt>类别顺序</dt><dd>' + escape(selectedTask.labels.join('、')) + '</dd></div>'
      : '',
    '</dl>',
  ].join('') : ''
  return [
    '<section class="task-picker" aria-label="任务选择">',
    '<form action="/_dsh/ml-workbench/stage2" method="get">',
    '<label for="task-select">冻结任务</label>',
    '<select id="task-select" name="task"><option value="">全部冻结任务</option>' + options + '</select>',
    '<button type="submit">查看结果</button>',
    '</form>',
    facts,
    '<nav class="task-links" aria-label="任务入口">',
    selectedTask && enableModuleActions
      ? '<a class="module-link" href="/_dsh/ml-workbench/modules?task=' + encodeURIComponent(selectedTask.id) + '">进入模块接入与运行</a>'
      : '',
    '<a href="/_dsh/ml-workbench/preflight' + anchor + '">返回冻结预检</a>',
    '</nav>',
    '</section>',
  ].join('')
}

export function renderStage2(projection, { tasks = [], selectedTask = null, preflightIndex = -1, enableModuleActions = false } = {}) {
  const projects = Array.isArray(projection?.projects) ? projection.projects : []
  const protocol = selectedTask?.freeze?.protocol_id
  const rows = projects.flatMap((project) => {
    const runs = Array.isArray(project?.runs) ? project.runs : []
    return runs.filter((run) => run?.evaluation_scope?.test === 'sealed' && run.algorithm
      && (!selectedTask || (protocol && run.protocol_id === protocol)))
      .map((run) => renderRow({ task: project.name ?? project.project_id, run }))
  }).join('')
  const empty = selectedTask ? '当前任务没有已登记的第 2 阶段冻结运行。' : '当前项目目录没有已登记的第 2 阶段冻结运行。'
  const results = rows ? [
    '<div class="table-scroll" role="region" aria-label="冻结任务结果" tabindex="0"><table>',
    '<thead><tr><th scope="col">任务与运行</th><th scope="col">类型</th><th scope="col">主指标</th>',
    '<th scope="col">折外</th><th scope="col">开发验证</th><th scope="col">复核</th>',
    '<th scope="col">冻结协议与类别顺序</th><th scope="col">源码 Git 提交</th></tr></thead>',
    '<tbody>' + rows + '</tbody></table></div>',
  ].join('') : '<p class="empty">' + empty + '</p>'
  return [
    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width, initial-scale=1">',
    '<title>DSH · PU 冻结任务运行</title><style>',
    ':root{color-scheme:light;font:16px/1.5 "Microsoft YaHei UI","Segoe UI",sans-serif;color:#172620;background:#f7f7f2}',
    'body{margin:0}main{width:min(1152px,calc(100% - 48px));margin:0 auto;padding:44px 0}',
    'h1{font-size:clamp(26px,4vw,38px);line-height:1.25;margin:0 0 10px}p{margin:0 0 24px;color:#495d54}',
    '.task-picker{padding:16px 20px;margin-bottom:20px;background:#fffefa;border:1px solid #dce3db;border-radius:10px}',
    'form,.task-facts{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center}form label{font-weight:700}',
    'select,button{font:inherit;min-height:38px;padding:5px 10px;border:1px solid #a6b9ad;border-radius:6px;background:#fffefa;color:inherit}',
    'select{max-width:100%}button{cursor:pointer;background:#235e4c;color:#fff;border-color:#235e4c}',
    'a{display:inline-block;margin-top:12px;color:#235e4c;text-underline-offset:3px}',
    '.task-links{display:flex;flex-wrap:wrap;align-items:center;gap:0 16px}',
    '.module-link{padding:6px 10px;border:1px solid #235e4c;border-radius:6px;font-size:.9rem;font-weight:600;text-decoration:none}',
    '.module-link:hover{background:#eaf0e8}',
    '.task-facts{margin:12px 0 0;font-size:14px}.task-facts div{display:flex;gap:6px}.task-facts dt{color:#495d54}.task-facts dd{margin:0}',
    '.empty,.table-scroll{background:#fffefa;border:1px solid #dce3db;border-radius:10px}',
    '.empty{padding:20px}.table-scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;text-align:left}',
    'th,td{padding:13px 12px;vertical-align:top;border-bottom:1px solid #e4e9e2;font-size:14px}',
    'thead{background:#eaf0e8}thead th{white-space:nowrap}tbody tr:last-child>*{border-bottom:0}',
    'th[scope=row]{min-width:140px}th[scope=row] small{font-weight:400}small{display:block;font-size:12px;margin-top:4px;color:#495d54}',
    'code{font-family:Consolas,monospace;font-size:.94em;white-space:nowrap}.metric{white-space:nowrap;font-variant-numeric:tabular-nums}',
    '.verified,.pending{font-size:12px;padding:3px 7px;border-radius:4px;white-space:nowrap}',
    '.verified{background:#e3efe4;color:#175c32}.pending{background:#f6ecd7;color:#785713}',
    '</style></head><body><main><h1>DSH · PU 冻结任务运行</h1>',
    '<p>第 2 阶段折外与开发验证结果。最终测试集仍封存。</p>',
    renderTaskPicker(tasks, selectedTask, preflightIndex, enableModuleActions),
    results, '</main></body></html>',
  ].join('')
}
