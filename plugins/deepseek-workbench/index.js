/** Host half: read-only, curated replay over the existing Harness HTTP carrier. */
import { readFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { loadPublicPreflight, stage2Paths } from './preflight_data.js'
import { renderStage2 } from './stage2_view.js'

export const inject = ['webServer', 'subprocess']

const BASE = '/_dsh/ml-workbench'
const ROUTE = BASE + '/cases'
const ROUTE_PROJECTS = BASE + '/projects'
const ROUTE_STAGE2 = BASE + '/stage2'
const ROUTE_PREFLIGHT_REPORT = BASE + '/api/preflight'
const ROUTE_MODULES = BASE + '/modules'
const MODULE_API = '/api/ml-workbench/stage2'
const MODULE_BODY_LIMIT = 512 * 1024
const WORKBENCH_ASSETS = new Map([
  [BASE + '/preflight', ['preflight.html', 'text/html']],
  [BASE + '/preflight.js', ['preflight.js', 'text/javascript']],
  [BASE + '/preflight.css', ['preflight.css', 'text/css']],
  [BASE + '/workbench-shell.css', ['workbench-shell.css', 'text/css']],
  [ROUTE_MODULES, ['stage2.html', 'text/html']],
  [BASE + '/stage2.js', ['stage2.js', 'text/javascript']],
  [BASE + '/stage2.css', ['stage2.css', 'text/css']],
])
const PREFLIGHT_LINKS = new Map([
  ['/preflight.js', BASE + '/preflight.js'],
  ['/preflight.css', BASE + '/preflight.css'],
  ['/workbench-shell.css', BASE + '/workbench-shell.css'],
  ['/api/workbench/preflight', ROUTE_PREFLIGHT_REPORT],
  ['/stage2', ROUTE_STAGE2],
])
const PREFLIGHT_MODULE_LINKS = new Map([...PREFLIGHT_LINKS, ['/stage2', ROUTE_MODULES]])
const MODULE_LINKS = new Map([
  ['/workbench-shell.css', BASE + '/workbench-shell.css'],
  ['/stage2.css', BASE + '/stage2.css'],
  ['/stage2.js', BASE + '/stage2.js'],
  ['/preflight', BASE + '/preflight'],
  ['/stage3', ''],
  ['/api/workbench/stage2', MODULE_API],
])
const MAX_OUTPUT = 4 * 1024 * 1024
const MAX_ERROR = 32 * 1024
const TIMEOUT_MS = 15000
const moduleDirectory = dirname(fileURLToPath(import.meta.url))
const replayScript = resolve(moduleDirectory, 'replay.py')
const projectsScript = resolve(moduleDirectory, 'm1_projects.py')
const stage2Script = resolve(moduleDirectory, 'stage2_actions.py')
const defaultRoot = resolve(moduleDirectory, '..', '..')

function configuration(config) {
  config ??= {}
  if (typeof config !== 'object' || Array.isArray(config)) {
    throw new TypeError('ML workbench config must be an object.')
  }
  for (const key of ['workbenchRoot', 'pythonPath', 'projectsRoot', 'preflightReport', 'stage2State']) {
    if (config[key] !== undefined && typeof config[key] !== 'string') {
      throw new TypeError(`ML workbench ${key} must be a string (empty selects automatic detection).`)
    }
  }
  if (config.enableModuleActions !== undefined && typeof config.enableModuleActions !== 'boolean') {
    throw new TypeError('ML workbench enableModuleActions must be a boolean.')
  }
  return {
    root: (config.workbenchRoot ?? '').trim() ? resolve(config.workbenchRoot.trim()) : defaultRoot,
    python: (config.pythonPath ?? '').trim() || (process.platform === 'win32' ? 'python' : 'python3'),
    projectsRoot: (config.projectsRoot ?? '').trim(),
    preflightReport: config.preflightReport?.trim() ? resolve(config.preflightReport.trim()) : '',
    stage2State: config.stage2State?.trim() ? resolve(config.stage2State.trim()) : '',
    enableModuleActions: config.enableModuleActions === true,
  }
}

function localHostname(hostname) {
  const lower = hostname.toLowerCase()
  if (lower === 'localhost' || lower === '::1' || lower === '[::1]') return true
  const parts = lower.split('.')
  return parts.length === 4 && parts[0] === '127' && parts.every((part) => /^\d+$/.test(part) && Number(part) <= 255)
}

/** webServer resources carry no authenticated Peer over plain HTTP (package contract).
 * Therefore allow no unauthenticated network reads; in-process Desktop reads must
 * identify the owner Peer. Same-origin Fetch metadata is checked when supplied.
 */
function admit(request, peer) {
  if (peer !== undefined) return peer.principal?.kind === 'owner'
  const host = request.headers.get('host')
  const fetchSite = request.headers.get('sec-fetch-site')
  if (!host || (fetchSite !== null && fetchSite !== 'same-origin' && fetchSite !== 'none')) return false
  try {
    if (!localHostname(new URL(`http://${host}`).hostname)) return false
    const origin = request.headers.get('origin')
    return origin === null || new URL(origin).host.toLowerCase() === host.toLowerCase()
  } catch {
    return false
  }
}

function webResponse(status, body, type, policy) {
  return new Response(body, {
    status,
    headers: {
      'content-type': type + '; charset=utf-8',
      'cache-control': 'no-store',
      'content-security-policy': policy,
      'cross-origin-resource-policy': 'same-origin',
      'referrer-policy': 'no-referrer',
      'x-content-type-options': 'nosniff',
    },
  })
}

function response(status, body) {
  return webResponse(status, JSON.stringify(body), 'application/json', "default-src 'none'; frame-ancestors 'none'; sandbox")
}

function stage2Response(projection, options) {
  return webResponse(200, renderStage2(projection, options), 'text/html',
    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
}

function hostedHtml(source, links) {
  return source.replace(/(href|src|content)="([^"]+)"/g, (attribute, name, path) =>
    links.has(path) ? `${name}="${links.get(path)}"` : attribute)
}

async function readStream(stream, maximum) {
  let size = 0
  const chunks = []
  for await (const chunk of stream ?? []) {
    const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)
    size += bytes.length
    if (size > maximum) throw new Error('Replay output exceeded its size limit.')
    chunks.push(bytes)
  }
  return Buffer.concat(chunks).toString('utf8')
}

async function runScript(ctx, settings, script, extraArgs, signal, { input, timeout = TIMEOUT_MS } = {}) {
  const controller = new AbortController()
  const stop = () => controller.abort()
  signal.addEventListener('abort', stop, { once: true })
  const timer = setTimeout(stop, timeout)
  try {
    if (signal.aborted) stop()
    const env = { PYTHONDONTWRITEBYTECODE: '1', PYTHONIOENCODING: 'utf-8', PYTHONUNBUFFERED: '1' }
    const executable = await ctx.subprocess.resolveExecutable(settings.python, env, controller.signal)
    const argv = [executable, script, '--root', settings.root, ...extraArgs]
    const child = ctx.subprocess.spawn({
      argv,
      cwd: settings.root,
      stdio: { stdin: input === undefined ? 'ignore' : { data: input }, stdout: 'pipe', stderr: 'pipe' },
      graceMs: 500,
      signal: controller.signal,
      env,
    })
    const [outcome, stdout] = await Promise.all([
      child.done,
      readStream(child.stdout, MAX_OUTPUT),
      readStream(child.stderr, MAX_ERROR),
    ])
    if (outcome.exitCode !== 0) throw new Error('The replay process did not complete.')
    const data = JSON.parse(stdout)
    if (data === null || typeof data !== 'object' || Array.isArray(data)) throw new Error('Invalid replay response.')
    if (data.ok === false) throw new Error(typeof data.message === 'string' ? data.message : 'Replay failed.')
    if (data.ok !== true) throw new Error('Incomplete replay response.')
    return data
  } catch (error) {
    if (signal.aborted) throw new Error('The replay request was cancelled.')
    if (controller.signal.aborted) throw new Error(`The operation exceeded its ${timeout / 1000} second limit.`)
    throw error
  } finally {
    clearTimeout(timer)
    signal.removeEventListener('abort', stop)
    if (!controller.signal.aborted) controller.abort()
  }
}

function errorMessage(error) {
  const text = error instanceof Error ? error.message : 'Replay failed.'
  return text.replace(/[\u0000-\u001f\u007f]/g, ' ').slice(0, 800)
}

function exactOnly(url) {
  return [...url.searchParams.keys()].length === 0
}

async function readModuleBody(request) {
  const length = Number(request.headers.get('content-length'))
  if (length > MODULE_BODY_LIMIT) return { error: response(413, { error: '请求大小超过本地模块工作区的限制。' }) }
  if (request.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== 'application/json') {
    return { error: response(415, { error: '请发送 JSON 请求。' }) }
  }
  if (!request.body) return { error: response(400, { error: '请求必须为 JSON 对象。' }) }
  const reader = request.body.getReader()
  try {
    const chunks = []
    let size = 0
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > MODULE_BODY_LIMIT) {
        void reader.cancel().catch(() => {})
        return { error: response(413, { error: '请求大小超过本地模块工作区的限制。' }) }
      }
      chunks.push(value)
    }
    const input = new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks))
    const body = JSON.parse(input)
    if (body === null || typeof body !== 'object' || Array.isArray(body)) throw new TypeError()
    return { input }
  } catch {
    return { error: response(400, { error: '请求必须为 UTF-8 JSON 对象。' }) }
  } finally {
    reader.releaseLock()
  }
}

function localModuleAuthority(request, protocol) {
  const host = request.headers.get('host')
  if (!host) return null
  try {
    // DSH uses an internal origin in the Fetch URL and retains the browser Host header.
    const authority = new URL(`${protocol}//${host}`)
    if (authority.host === host.toLowerCase() && localHostname(authority.hostname)) return authority
  } catch {
    return null
  }
  return null
}

function registerModuleActions(ctx, settings) {
  const paths = stage2Paths(settings)
  for (const operation of ['catalog', 'drafts', 'validate', 'confirm', 'run']) {
    const writing = operation !== 'catalog'
    const method = writing ? 'POST' : 'GET'
    // The connection service verifies that this fetch route is called by the signed-in DSH owner.
    ctx.connection.fetch.register({
      path: writing ? `${MODULE_API}/${operation}` : MODULE_API,
      methods: [method],
      requestBody: writing ? 'streaming' : 'buffered',
      async fetch(request) {
        const url = new URL(request.url)
        const authority = localModuleAuthority(request, ctx.webServer.protocol ?? 'http:')
        const site = request.headers.get('sec-fetch-site')
        if (!authority || (site !== null && site !== 'same-origin' && !(site === 'none' && !writing))
            || (writing && request.headers.get('origin') !== authority.origin)) {
          return response(403, { error: '本地模块工作区只接受 DSH 同源请求。' })
        }
        if (request.method !== method || !exactOnly(url)) {
          return response(405, { error: '该模块操作不支持此请求。' })
        }
        if (!paths.reportPath || !paths.approvalDirectory) {
          return response(503, { error: 'DSH 尚未配置公开 PU 冻结报告与模块工作区。' })
        }
        try {
          const { acceptance } = await loadPublicPreflight(settings)
          if (acceptance?.status !== 'accepted') {
            return response(409, { error: '公开 PU 冻结报告尚未通过验收，或已偏离验收时的摘要。' })
          }
          const payload = writing ? await readModuleBody(request) : {}
          if (payload.error) return payload.error
          const args = ['--preflight', paths.reportPath, '--state', paths.approvalDirectory, '--operation', operation]
          const result = await runScript(ctx, settings, stage2Script, args, request.signal,
            { input: payload.input, timeout: operation === 'run' ? 170000 : 35000 })
          if (![200, 400, 503].includes(result.status) || !result.body || typeof result.body !== 'object') {
            throw new Error('Invalid module workspace response.')
          }
          return response(result.status, result.body)
        } catch {
          return response(503, { error: '本地模块工作区操作未完成。请检查 DSH、Python 和冻结项目配置。' })
        }
      },
    })
  }
}

export function apply(ctx, config) {
  const settings = configuration(config)
  if (settings.enableModuleActions) ctx.inject(['connection'], (scope) => registerModuleActions(scope, settings))

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: ROUTE,
    async resource(request, peer) {
      if (!admit(request, peer)) return response(403, { ok: false, error: 'forbidden' })
      try {
        const url = new URL(request.url)
        const keys = [...url.searchParams.keys()]
        if (keys.some((key) => key !== 'case') || url.searchParams.getAll('case').length > 1) {
          return response(400, { ok: false, error: 'Only an optional case parameter is supported.' })
        }
        const selected = url.searchParams.has('case') ? url.searchParams.get('case') : null
        const args = selected === null ? [] : ['--case', selected]
        return response(200, await runScript(ctx, settings, replayScript, args, request.signal))
      } catch (error) {
        return response(503, { ok: false, error: 'replay-unavailable', message: errorMessage(error) })
      }
    },
  }), 'ml-workbench: read-only replay resource')

  for (const [path, [filename, type]] of WORKBENCH_ASSETS) {
    ctx.effect(() => ctx.webServer.register({
      kind: 'exact',
      path,
      async resource(request, peer) {
        if (!admit(request, peer)) return response(403, { ok: false, error: 'forbidden' })
        if (request.method !== 'GET') return response(405, { ok: false, error: 'method-not-allowed' })
        const url = new URL(request.url)
        if (!exactOnly(url) && (path !== ROUTE_MODULES || [...url.searchParams.keys()].length !== 1
            || !url.searchParams.has('task') || !/^[a-z0-9-]{1,90}$/i.test(url.searchParams.get('task')))) {
          return response(400, { ok: false, error: 'unexpected-query' })
        }
        if (path === ROUTE_MODULES && !settings.enableModuleActions) {
          return response(404, { error: '此 DSH 配置未启用本地模块工作区。' })
        }
        try {
          const source = await readFile(resolve(settings.root, 'frontend', filename), 'utf8')
          const links = path === ROUTE_MODULES ? MODULE_LINKS
            : settings.enableModuleActions ? PREFLIGHT_MODULE_LINKS : PREFLIGHT_LINKS
          const content = type === 'text/html' ? hostedHtml(source, links) : source
          return webResponse(200, content, type, "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        } catch {
          return response(503, { ok: false, error: 'preflight-assets-unavailable' })
        }
      },
    }), `ml-workbench: frozen preflight asset ${path}`)
  }

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: ROUTE_PREFLIGHT_REPORT,
    async resource(request, peer) {
      if (!admit(request, peer)) return response(403, { ok: false, error: 'forbidden' })
      if (request.method !== 'GET') return response(405, { ok: false, error: 'method-not-allowed' })
      if (!exactOnly(new URL(request.url))) return response(400, { ok: false, error: 'unexpected-query' })
      return response(200, await loadPublicPreflight(settings))
    },
  }), 'ml-workbench: public PU preflight report')

  for (const path of [ROUTE_PROJECTS, ROUTE_STAGE2]) {
    ctx.effect(() => ctx.webServer.register({
      kind: 'exact',
      path,
      async resource(request, peer) {
        if (!admit(request, peer)) return response(403, { ok: false, error: 'forbidden' })
        if (request.method !== 'GET') return response(405, { ok: false, error: 'method-not-allowed' })
        try {
          const url = new URL(request.url)
          const keys = [...url.searchParams.keys()]
          if (keys.length && (path !== ROUTE_STAGE2 || keys.length !== 1 || keys[0] !== 'task')) {
            return response(400, { ok: false, error: 'unexpected-query' })
          }
          let tasks = []
          let selectedTask = null
          let preflightIndex = -1
          if (path === ROUTE_STAGE2) {
            const taskId = url.searchParams.get('task')
            const preflight = await loadPublicPreflight(settings)
            if (preflight.acceptance?.status === 'accepted') {
              tasks = preflight.report.tasks.filter((task) => task.freeze?.status === 'FROZEN' &&
                !task.freeze.error && !(task.freeze.crossing_groups > 0) &&
                !task.leakage?.checks?.some((check) => check.status === 'blocked'))
            }
            if (taskId) {
              if (preflight.acceptance?.status !== 'accepted') {
                return response(409, { error: '公开 PU 预检尚未通过验收。' })
              }
              selectedTask = tasks.find((task) => task.id === taskId) ?? null
              if (!selectedTask) return response(404, { error: '未找到可用的冻结任务。' })
              preflightIndex = preflight.report.tasks.indexOf(selectedTask)
            }
          }
          const args = settings.projectsRoot ? ['--projects-root', settings.projectsRoot] : []
          const projection = await runScript(ctx, settings, projectsScript, args, request.signal)
          return path === ROUTE_STAGE2
            ? stage2Response(projection, { tasks, selectedTask, preflightIndex, enableModuleActions: settings.enableModuleActions })
            : response(200, projection)
        } catch (error) {
          return response(503, { ok: false, error: 'projects-unavailable', message: errorMessage(error) })
        }
      },
    }), `ml-workbench: read-only resource ${path}`)
  }
}
