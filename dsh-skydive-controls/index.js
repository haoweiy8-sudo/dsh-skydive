import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createController, createShortcut } from './controller.js'
import { createBalanceGuard } from './balance_guard.js'

export const inject = ['connection']
const endpoint = 'skydive-controls'
const operations = new Set(['status', 'open', 'close', 'listen', 'pause', 'check', 'ack'])
const validId = value => typeof value === 'string' && /^[a-f0-9]{32}$/.test(value)

const run = name => function (launch = spawn) {
  if (process.platform !== 'win32' || !process.env.LOCALAPPDATA || !process.env.APPDATA) throw Error('missing')
  const root = join(process.env.LOCALAPPDATA, 'Programs', 'MiniSkydive')
  // On Windows the venv exe is a forwarder. Start its installed CPython directly
  // with the same prefix so the watchdog owns the actual Tk/audio process.
  const launcher = join(root, '.venv', 'Scripts', 'python.exe')
  const python = join(process.env.APPDATA, 'uv', 'python', 'cpython-3.12-windows-x86_64-none', 'python.exe')
  const entry = fileURLToPath(new URL(name, import.meta.url))
  if (![launcher, python, entry, join(root, 'src', 'skydive_agent', 'agent', 'runtime.py')].every(existsSync))
    throw Error('missing')
  // Do not pass DSH/provider keys, alternate Python paths or proxy settings to the bar.
  const env = {SKYDIVE_INPUT_MODE: 'background', __PYVENV_LAUNCHER__: launcher}
  for (const key of ['SystemRoot','WINDIR','SystemDrive','USERPROFILE','LOCALAPPDATA','APPDATA','TEMP','TMP','PATH','PATHEXT','PROGRAMFILES','PROGRAMFILES(X86)','PROGRAMDATA','COMSPEC','NUMBER_OF_PROCESSORS']) {
    if (process.env[key]) env[key] = process.env[key]
  }
  return launch(python, ['-I', '-B', '-u', entry], {
    cwd: root, env, windowsHide: true, shell: false, stdio: ['pipe', 'pipe', 'ignore'],
  })
}
export const spawnBar = run('./bar.py')
export const spawnHotkey = run('./hotkey.py')

// The exact route is already owner-only in DSH Connection. Restrict Web requests
// to the local desktop as well. Native authenticated carriers can omit Host.
function localRequest(headers) {
  const host = headers.get('host')
  if (host && !/^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$/i.test(host)) return false
  if (headers.get('sec-fetch-site') === 'cross-site') return false
  const origin = headers.get('origin')
  return !origin || (!!host && (origin === `http://${host}` || origin === `https://${host}`))
}

export function routeFor(controller, guard, shortcut) {
  return {
    path: `/api/${endpoint}`, methods: ['POST'], requestBody: 'buffered',
    async fetch(request) {
      if (!localRequest(request.headers)) return new Response(null, {status: 403})
      if (request.method !== 'POST' || request.headers.get('content-type')?.split(';')[0].trim() !== 'application/json')
        return new Response(null, {status: 415})
      const invalid = () => new Response(null, {status: 400})
      if (Number(request.headers.get('content-length')) > 1024) return invalid()
      let msg
      try {
        const text = await request.text()
        if (text.length > 1024) return invalid()
        msg = JSON.parse(text)
      } catch { return invalid() }
      if (msg?.type !== 'client-request' || msg.method !== endpoint || typeof msg.rpcId !== 'string' ||
          !/^[\w-]{1,100}$/.test(msg.rpcId) || !operations.has(msg.payload?.op)) return invalid()
      const {op, revision, sessionId, pageId, id, stage, code} = msg.payload
      const keys = ['op','revision','sessionId','pageId']
      if (op === 'check' || op === 'ack') {
        if (!validId(id) || !validId(pageId)) return invalid()
        keys.push('id', op === 'ack' ? 'code' : 'stage')
        if (op === 'ack' ? !['draft','requested','blocked','uncertain'].includes(code)
                        : !['write','send'].includes(stage)) return invalid()
      }
      if (Object.keys(msg.payload).some(k => !keys.includes(k)) ||
          (pageId !== undefined && (!validId(pageId) || !sessionId))) return invalid()
      if (sessionId !== undefined && (typeof sessionId !== 'string' ||
          !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$/.test(sessionId))) return invalid()
      if (request.signal.aborted) return invalid()
      if (sessionId !== undefined && op !== 'ack' && op !== 'check') guard?.observeSession(sessionId)
      const value = await controller.dispatch(op, revision, {sessionId,pageId,id,stage,code})
      const resultValue = {...value, ...guard && {guard:guard.snapshot()}, ...shortcut && {shortcut:shortcut.snapshot()}}
      return Response.json({type:'server-response', rpcId:msg.rpcId, result:{ok:true, value:resultValue}},
        {headers:{'cache-control':'no-store'}})
    },
  }
}

export function apply(ctx, config = {}) {
  const controller = createController({spawnBar})
  const service = name => typeof ctx.get === 'function' ? ctx.get(name) : undefined
  // Opt-in: it can move the current chat to another provider, which may cost money there.
  const guard = config.balanceGuard !== true ? undefined : createBalanceGuard({
    getCostMeter: () => service('costMeter'),
    getLlm: () => service('llm'),
    getSessionController: () => service('sessionController'),
  }, config)
  guard?.start()
  const shortcut = createShortcut({spawnHotkey, onToggle: () => controller.toggle()})
  shortcut.start()
  ctx.effect(() => () => {
    guard?.dispose()
    shortcut.dispose()
    return controller.dispose()
  })
  ctx.connection.fetch.register(routeFor(controller, guard, shortcut))
}
