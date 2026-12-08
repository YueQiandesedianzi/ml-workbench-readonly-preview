import { createHash } from 'node:crypto'
import { open } from 'node:fs/promises'
import { isAbsolute, resolve } from 'node:path'

const taskTypes = new Set(['regression', 'binary', 'multiclass'])
const taskId = /^[a-z0-9-]{1,90}$/i

function pick(record, keys) {
  return Object.fromEntries(keys.flatMap((key) => {
    const value = record?.[key]
    return ['string', 'number', 'boolean'].includes(typeof value) ? [[key, value]] : []
  }))
}

function list(value) {
  return Array.isArray(value) ? value : []
}

function metrics(entry, labels, includeTargetRange) {
  const summary = pick(entry, ['rows', 'groups'])
  summary.class_counts = Object.fromEntries(labels.flatMap((label) => {
    const count = entry?.class_counts?.[label]
    return Number.isSafeInteger(count) && count >= 0 ? [[label, count]] : []
  }))
  const range = entry?.target_range
  if (includeTargetRange && Array.isArray(range) && range.length === 2 && range.every(Number.isFinite)) {
    summary.target_range = range
  }
  return summary
}

function projectTask(task) {
  const features = list(task.features).filter((name) => typeof name === 'string')
  const labels = list(task.labels).filter((label) => typeof label === 'string')
  const freeze = task.freeze
  return {
    ...pick(task, ['id', 'title', 'task_type', 'target', 'target_unit', 'rows', 'feature_count', 'input_scope', 'project_id', 'dataset_id']),
    features,
    labels,
    feature_types: pick(task.feature_types, features),
    source: pick(task.source, ['filename', 'url', 'git_sha', 'sha256']),
    leakage: {
      excluded: list(task.leakage?.excluded).map((column) => pick(column, ['column', 'reason'])),
      checks: list(task.leakage?.checks).map((check) => pick(check, ['label', 'status', 'detail'])),
    },
    data_quality: list(task.data_quality).filter((item) => item?.code === 'missing_values' && features.includes(item.column))
      .map((item) => pick(item, ['code', 'column', 'count'])),
    duplicates: pick(task.duplicates, ['group_count', 'duplicate_group_count', 'rows_in_duplicate_groups',
      'largest_group', 'conflicting_target_groups', 'note']),
    freeze: {
      ...pick(freeze, ['protocol_id', 'assignments_sha256', 'strategy', 'seed', 'folds', 'crossing_groups', 'status', 'note', 'error']),
      roles: list(freeze?.roles).filter((entry) => ['train', 'dev', 'test'].includes(entry?.role))
        .map((entry) => ({ role: entry.role, ...metrics(entry, labels, entry.role === 'train') })),
      inner_folds: list(freeze?.inner_folds).filter((entry) => Number.isSafeInteger(entry?.fold))
        .map(({ fold, fit, validation }) => ({ fold, fit: metrics(fit, labels, true), validation: metrics(validation, labels, true) })),
    },
    artifacts: pick(task.artifacts, ['dataset_id', 'dataset_sha256']),
  }
}

async function readJson(path, limit) {
  if (!isAbsolute(path)) throw new Error('An absolute configured path is required.')
  const file = await open(path, 'r')
  try {
    const info = await file.stat()
    if (!info.isFile() || info.size > limit) throw new Error('Document exceeds its size limit.')
    const buffer = Buffer.alloc(info.size + 1)
    const { bytesRead } = await file.read(buffer, 0, buffer.length, 0)
    if (bytesRead !== info.size) throw new Error('Document changed during the read.')
    const payload = buffer.subarray(0, bytesRead)
    return { document: JSON.parse(payload.toString('utf8')), payload }
  } finally {
    await file.close()
  }
}

async function readApproval(directory) {
  if (!directory || !isAbsolute(directory)) return null
  try {
    return (await readJson(resolve(directory, 'approved-preflight.json'), 16 * 1024)).document
  } catch {
    return null
  }
}

export function stage2Paths({ preflightReport, projectsRoot, stage2State }) {
  const projects = projectsRoot && isAbsolute(projectsRoot) ? projectsRoot : null
  return {
    reportPath: preflightReport || (projects && resolve(projects, '..', 'preflight.json')),
    approvalDirectory: stage2State || (projects && resolve(projects, '..', '..', 'stage2')),
  }
}

export async function loadPublicPreflight(settings) {
  const { reportPath, approvalDirectory } = stage2Paths(settings)
  if (!reportPath) return { configured: false, ready: false, message: '请在 DSH 插件设置中配置公开 PU 冻结预检报告。' }
  try {
    const [{ document, payload }, approval] = await Promise.all([
      readJson(reportPath, 4 * 1024 * 1024),
      readApproval(approvalDirectory),
    ])
    const tasks = document?.tasks
    if (document?.schema_version !== 1 || ![undefined, 'public'].includes(document.data_kind)
      || !Array.isArray(tasks) || !tasks.length || !tasks.every((task) =>
        typeof task?.id === 'string' && taskId.test(task.id) && taskTypes.has(task.task_type)
        && typeof task.title === 'string' && typeof task.target === 'string')
      || new Set(tasks.map(({ id }) => id)).size !== tasks.length) {
      throw new Error('Invalid public preflight report.')
    }
    const digest = createHash('sha256').update(payload).digest('hex')
    const acceptance = approval?.schema_version === 1 && approval.preflight_sha256 === digest
      && typeof approval.approved_at === 'string' && Number.isFinite(Date.parse(approval.approved_at))
      ? { status: 'accepted', at: approval.approved_at }
      : null
    const report = {
      ...pick(document, ['schema_version', 'stage', 'training_runs']),
      data_kind: 'public',
      status: acceptance ? 'accepted' : 'awaiting_review',
      tasks: tasks.map(projectTask),
      notes: list(document.notes).filter((note) => typeof note === 'string'),
    }
    return { configured: true, ready: true, report, acceptance }
  } catch {
    return { configured: true, ready: false, message: '无法读取配置的公开 PU 冻结预检报告。' }
  }
}
