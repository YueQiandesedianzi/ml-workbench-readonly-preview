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
  const ownerRoutes = new Map()
  const calls = []
  const context = {
    effect: (register) => register(),
    inject(services, setup) {
      assert.deepEqual(services, ['connection'])
      setup(this)
    },
    webServer: { protocol: 'http:', register: ({ path, resource }) => routes.set(path, resource) },
    connection: { fetch: { register: (route) => ownerRoutes.set(route.path, route) } },
    subprocess: {
      resolveExecutable: async () => 'python',
      spawn(options) {
        calls.push(options)
        const payload = options.argv.includes('--operation')
          ? { ok: true, status: 200, body: { accepted: true } }
          : { ok: true, projects: [] }
        return { done: Promise.resolve({ exitCode: 0 }), stdout: [JSON.stringify(payload)] }
      },
    },
  }
  apply(context, { preflightReport, stage2State: root, enableModuleActions: true })
  const path = '/_dsh/ml-workbench/stage2'
  const view = (query) => routes.get(path)(new Request(`http://localhost${path}${query}`, { headers: { host: 'localhost' } }))

  const selected = await view('?task=density')
  assert.equal(selected.status, 200)
  const html = await selected.text()
  assert.match(html, /<option value="density" selected>/)
  assert.match(html, /href="\/_dsh\/ml-workbench\/preflight#task-2"/)
  assert.match(html, /href="\/_dsh\/ml-workbench\/modules\?task=density"/)
  assert.doesNotMatch(html, /<option value="blocked"/)
  assert.equal((await view('?task=blocked')).status, 404)
  assert.equal((await view('?task=density&task=density')).status, 400)

  const validatePath = '/api/ml-workbench/stage2/validate'
  const route = ownerRoutes.get(validatePath)
  assert.deepEqual(route.methods, ['POST'])
  assert.equal(route.requestBody, 'streaming')
  const ownerRequest = (origin, body, search = '') => new Request(`http://dsh.internal${validatePath}${search}`, {
    method: 'POST', headers: {
      host: '127.0.0.1:8781', origin, 'sec-fetch-site': 'same-origin', 'content-type': 'application/json',
    }, body,
  })
  const input = JSON.stringify({ draft_id: 'tested-module' })
  const callCount = calls.length
  assert.equal((await route.fetch(ownerRequest('null', input))).status, 403)
  assert.equal((await route.fetch(ownerRequest('http://127.0.0.1:8780', input))).status, 403)
  assert.equal((await route.fetch(ownerRequest('http://127.0.0.1:8781', '[]'))).status, 400)
  assert.equal((await route.fetch(ownerRequest('http://127.0.0.1:8781', input, '?operation=run'))).status, 405)
  assert.equal((await route.fetch(ownerRequest('http://127.0.0.1:8781', 'x'.repeat(512 * 1024 + 1)))).status, 413)
  assert.equal(calls.length, callCount)
  assert.equal((await route.fetch(ownerRequest('http://127.0.0.1:8781', input))).status, 200)
  assert.deepEqual(calls.at(-1).stdio.stdin, { data: input })
  assert.equal(calls.at(-1).argv.at(-1), 'validate')
})
