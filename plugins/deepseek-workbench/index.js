/** Host half: read-only, curated replay over the existing Harness HTTP carrier. */
import { readFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { loadPublicPreflight } from './preflight_data.js'
import { renderStage2 } from './stage2_view.js'

export const inject = ['webServer', 'subprocess']

const BASE = '/_dsh/ml-workbench'
const ROUTE = BASE + '/cases'
const ROUTE_PROJECTS = BASE + '/projects'
const ROUTE_STAGE2 = BASE + '/stage2'
const ROUTE_PREFLIGHT_REPORT = BASE + '/api/preflight'
const PREFLIGHT_ASSETS = new Map([
  [BASE + '/preflight', ['preflight.html', 'text/html']],
  [BASE + '/preflight.js', ['preflight.js', 'text/javascript']],
  [BASE + '/preflight.css', ['preflight.css', 'text/css']],
  [BASE + '/workbench-shell.css', ['workbench-shell.css', 'text/css']],
])
const PREFLIGHT_LINKS = new Map([
  ['/preflight.js', BASE + '/preflight.js'],
  ['/preflight.css', BASE + '/preflight.css'],
  ['/workbench-shell.css', BASE + '/workbench-shell.css'],
  ['/api/workbench/preflight', ROUTE_PREFLIGHT_REPORT],
  ['/stage2', ROUTE_STAGE2],
])
const MAX_OUTPUT = 4 * 1024 * 1024
const MAX_ERROR = 32 * 1024
const TIMEOUT_MS = 15000
const moduleDirectory = dirname(fileURLToPath(import.meta.url))
const replayScript = resolve(moduleDirectory, 'replay.py')
const projectsScript = resolve(moduleDirectory, 'm1_projects.py')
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
  return {
    root: (config.workbenchRoot ?? '').trim() ? resolve(config.workbenchRoot.trim()) : defaultRoot,
    python: (config.pythonPath ?? '').trim() || (process.platform === 'win32' ? 'python' : 'python3'),
    projectsRoot: (config.projectsRoot ?? '').trim(),
    preflightReport: config.preflightReport?.trim() ? resolve(config.preflightReport.trim()) : '',
    stage2State: config.stage2State?.trim() ? resolve(config.stage2State.trim()) : '',
  }
}

function localHostname(hostname) {
  const lower = hostname.toLowerCase()
  if (lower === 'localhost' || lower === '::1') return true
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

function preflightHtml(source) {
  return source.replace(/(href|src)="([^"]+)"/g, (attribute, name, path) =>
    PREFLIGHT_LINKS.has(path) ? `${name}="${PREFLIGHT_LINKS.get(path)}"` : attribute)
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

async function runScript(ctx, settings, script, extraArgs, signal) {
  const controller = new AbortController()
  const stop = () => controller.abort()
  signal.addEventListener('abort', stop, { once: true })
  const env = { PYTHONDONTWRITEBYTECODE: '1', PYTHONIOENCODING: 'utf-8', PYTHONUNBUFFERED: '1' }
  const executable = await ctx.subprocess.resolveExecutable(settings.python, env, controller.signal)
  const argv = [executable, script, '--root', settings.root, ...extraArgs]
  const child = ctx.subprocess.spawn({
    argv,
    cwd: settings.root,
    stdio: { stdin: 'ignore', stdout: 'pipe', stderr: 'pipe' },
    graceMs: 500,
    signal: controller.signal,
    env,
  })
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS)
  try {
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
    if (controller.signal.aborted) throw new Error('The replay exceeded its 15 second limit.')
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

export function apply(ctx, config) {
  const settings = configuration(config)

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

  for (const [path, [filename, type]] of PREFLIGHT_ASSETS) {
    ctx.effect(() => ctx.webServer.register({
      kind: 'exact',
      path,
      async resource(request, peer) {
        if (!admit(request, peer)) return response(403, { ok: false, error: 'forbidden' })
        if (request.method !== 'GET') return response(405, { ok: false, error: 'method-not-allowed' })
        if (!exactOnly(new URL(request.url))) return response(400, { ok: false, error: 'unexpected-query' })
        try {
          const source = await readFile(resolve(settings.root, 'frontend', filename), 'utf8')
          const content = type === 'text/html' ? preflightHtml(source) : source
          return webResponse(200, content, type, "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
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
            ? stage2Response(projection, { tasks, selectedTask, preflightIndex })
            : response(200, projection)
        } catch (error) {
          return response(503, { ok: false, error: 'projects-unavailable', message: errorMessage(error) })
        }
      },
    }), `ml-workbench: read-only resource ${path}`)
  }
}
