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

export function renderStage2(projection) {
  const projects = Array.isArray(projection?.projects) ? projection.projects : []
  const rows = projects.flatMap((project) => {
    const runs = Array.isArray(project?.runs) ? project.runs : []
    return runs.filter((run) => run?.evaluation_scope?.test === 'sealed' && run.algorithm)
      .map((run) => renderRow({ task: project.name ?? project.project_id, run }))
  }).join('')
  const results = rows ? [
    '<div class="table-scroll" role="region" aria-label="冻结任务结果" tabindex="0"><table>',
    '<thead><tr><th scope="col">任务与运行</th><th scope="col">类型</th><th scope="col">主指标</th>',
    '<th scope="col">折外</th><th scope="col">开发验证</th><th scope="col">复核</th>',
    '<th scope="col">冻结协议与类别顺序</th><th scope="col">源码 Git 提交</th></tr></thead>',
    '<tbody>' + rows + '</tbody></table></div>',
  ].join('') : '<p class="empty">当前项目目录没有已登记的第 2 阶段冻结运行。</p>'
  return [
    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width, initial-scale=1">',
    '<title>DSH · PU 冻结任务运行</title><style>',
    ':root{color-scheme:light;font:16px/1.5 "Microsoft YaHei UI","Segoe UI",sans-serif;color:#172620;background:#f7f7f2}',
    'body{margin:0}main{width:min(1152px,calc(100% - 48px));margin:0 auto;padding:44px 0}',
    'h1{font-size:clamp(26px,4vw,38px);line-height:1.25;margin:0 0 10px}p{margin:0 0 24px;color:#495d54}',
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
    results, '</main></body></html>',
  ].join('')
}
