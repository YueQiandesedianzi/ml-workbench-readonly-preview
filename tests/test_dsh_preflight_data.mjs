import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { apply } from '../plugins/deepseek-workbench/index.js'
import { loadPublicPreflight } from '../plugins/deepseek-workbench/preflight_data.js'

test('DSH projects only public preflight summaries and verifies the approval digest', async (t) => {
  const root = await mkdtemp(join(tmpdir(), 'dsh-preflight-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  const projectsRoot = join(root, 'acceptance', 'projects')
  const reportPath = join(root, 'acceptance', 'preflight.json')
  const state = join(root, 'stage2')
  const approvalPath = join(state, 'approved-preflight.json')
  await Promise.all([mkdir(projectsRoot, { recursive: true }), mkdir(state)])

  const report = {
    schema_version: 1,
    status: 'accepted',
    tasks: [{
      id: 'density-binary',
      title: '密度二分类',
      task_type: 'binary',
      target: 'density',
      labels: ['Low', 'High'],
      features: ['mix'],
      feature_types: { mix: 'numeric', privateFeature: 'categorical' },
      source: { filename: 'observations.csv', path: 'private/source.csv' },
      artifacts: { dataset_id: 'ds-binary', assignments: 'private/assignments.csv' },
      data_quality: [
        { code: 'missing_values', column: 'mix', count: 2 },
        { code: 'missing_values', column: 'ignored_column', count: 70 },
      ],
      freeze: {
        status: 'FROZEN',
        protocol_id: 'proto-binary',
        roles: [{
          role: 'test', rows: 10, groups: 5, target_range: [1, 2], class_counts: { Low: 6, High: 4, unexpected: 5 },
          predictions: ['private-prediction'],
        }],
        inner_folds: [{ fold: 1, fit: { class_counts: { Low: 10, High: 10 } }, validation: { rows: 4 } }],
      },
    }],
  }
  const bytes = JSON.stringify(report)
  await writeFile(reportPath, bytes)
  const config = { projectsRoot }
  const pending = await loadPublicPreflight(config)
  assert.equal(pending.ready, true)
  assert.equal(pending.report.status, 'awaiting_review')
  assert.equal(pending.acceptance, null)

  const approvedAt = '2026-12-08T14:08:54+00:00'
  await writeFile(approvalPath, JSON.stringify({
    schema_version: 1, preflight_sha256: createHash('sha256').update(bytes).digest('hex'), approved_at: approvedAt,
  }))
  const approved = await loadPublicPreflight(config)
  assert.deepEqual(approved.acceptance, { status: 'accepted', at: approvedAt })
  assert.equal(approved.report.status, 'accepted')
  assert.deepEqual(approved.report.tasks[0].feature_types, { mix: 'numeric' })
  assert.deepEqual(approved.report.tasks[0].freeze.roles, [{ role: 'test', rows: 10, groups: 5, class_counts: { Low: 6, High: 4 } }])
  assert.deepEqual(approved.report.tasks[0].data_quality, [{ code: 'missing_values', column: 'mix', count: 2 }])
  assert.doesNotMatch(JSON.stringify(approved), /private/)

  await writeFile(reportPath, bytes + '\n')
  const modified = await loadPublicPreflight(config)
  assert.equal(modified.ready, true)
  assert.equal(modified.report.status, 'awaiting_review')
  assert.equal(modified.acceptance, null)

  await writeFile(reportPath, JSON.stringify({ ...report, data_kind: 'synthetic' }))
  assert.equal((await loadPublicPreflight(config)).ready, false)
})

test('DSH selection uses the frozen task and its position in the full preflight', async (t) => {
  const root = await mkdtemp(join(tmpdir(), 'dsh-preflight-route-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  const preflightReport = join(root, 'preflight.json')
  const tasks = [
    { id: 'blocked', title: '等待冻结', task_type: 'regression', target: 'Tg', freeze: { status: 'DRAFT' } },
    { id: 'density', title: '密度二分类', task_type: 'binary', target: 'Density', freeze: { status: 'FROZEN', protocol_id: 'proto-ab' } },
  ]
  const report = JSON.stringify({ schema_version: 1, tasks })
  await writeFile(preflightReport, report)
  await writeFile(join(root, 'approved-preflight.json'), JSON.stringify({
    schema_version: 1, preflight_sha256: createHash('sha256').update(report).digest('hex'),
    approved_at: '2026-12-08T14:08:54+00:00',
  }))
  const routes = new Map()
  apply({
    effect: (register) => register(),
    webServer: { register: ({ path, resource }) => routes.set(path, resource) },
    subprocess: {
      resolveExecutable: async () => 'python',
      spawn: () => ({ done: Promise.resolve({ exitCode: 0 }), stdout: ['{"ok":true,"projects":[]}'] }),
    },
  }, { preflightReport, stage2State: root })
  const path = '/_dsh/ml-workbench/stage2'
  const view = (query) => routes.get(path)(new Request(`http://localhost${path}${query}`, { headers: { host: 'localhost' } }))

  const selected = await view('?task=density')
  assert.equal(selected.status, 200)
  const html = await selected.text()
  assert.match(html, /<option value="density" selected>/)
  assert.match(html, /href="\/_dsh\/ml-workbench\/preflight#task-2"/)
  assert.doesNotMatch(html, /<option value="blocked"/)
  assert.equal((await view('?task=blocked')).status, 404)
  assert.equal((await view('?task=density&task=density')).status, 400)
})
