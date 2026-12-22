import { randomUUID } from 'node:crypto'
import { createInterface } from 'node:readline'

const barStates = new Set(['paused', 'starting', 'listening', 'working', 'stopping', 'closed'])
const errors = new Set(['mic', 'model', 'bridge', 'failed', 'timeout', 'locked', 'release_failed', 'route'])
const cleanText = (value, limit) => {
  if (typeof value !== 'string') return ''
  return value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '').trim().slice(0, limit)
}
function normalizeNotice(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const id = cleanText(value.id, 64), text = cleanText(value.text, 1400)
  if (!/^[a-f0-9]{16,64}$/i.test(id) || !text) return null
  return Object.freeze({id, text, goal: cleanText(value.goal, 220), status: cleanText(value.status, 32)})
}

/** One process per Host, not per chat. A stale start must not undo a newer stop. */
export function createController({spawnBar, startMs = 15000, stopMs = 3500, now = Date.now}) {
  let current, disposed = false
  let snapshot = {state: 'closed', error: null, revision: randomUUID()}
  function set(state, error = null, notice, mic) {
    let next = notice
    if (notice === undefined && snapshot.notice) next = snapshot.notice
    if (snapshot.state === state && snapshot.error === error && snapshot.notice?.id === next?.id &&
        snapshot.notice?.text === next?.text && snapshot.mic === mic) return
    snapshot = {state, error, revision: randomUUID()}
    if (next) snapshot.notice = next
    if (mic !== undefined) snapshot.mic = mic
  }

  function arm(record, delay) {
    clearTimeout(record.timer)
    record.timer = setTimeout(() => {
      if (current !== record) return
      record.closing = true
      set('stopping', 'timeout')
      record.child.stdin.destroy()
      record.child.kill()
    }, delay)
  }

  function stop(record, closing) {
    if (record.closing || (!closing && record.pausing)) return
    record.pending = null
    record.closing = closing
    record.pausing = !closing
    set('stopping')
    arm(record, stopMs)
    if (closing) record.child.stdin.end('close\n')
    else record.child.stdin.write('pause\n')
  }

  // The body lives on the owned pipe record, never on the shared snapshot.
  function bind(context) {
    return context.pageId && context.sessionId ? {pageId:context.pageId, sessionId:context.sessionId, seen:now()} : null
  }

  function enqueue(record, request) {
    const {id,mode,text} = request
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id) || record.seen.has(id)) return
    record.seen.add(id)
    if (!record.binding || now() - record.binding.seen > 2000 || record.pending ||
        !['draft','send'].includes(mode) || typeof text !== 'string' || !text.trim() || [...text].length > 2000 ||
        /^\s*[/／]|[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(text)) {
      record.child.stdin.write(`ack ${id} blocked\n`)
      return
    }
    record.pending = {id,mode,text,expires:now()+2500,step:'claim'}
  }

  function exchange(record, op, context) {
    const binding = record?.binding
    if (!binding || record.pausing || record.closing || context.pageId !== binding.pageId) return
    if (binding.sessionId !== context.sessionId || now() - binding.seen > 2000) {
      record.pending = record.binding = null
      return
    }
    binding.seen = now()
    const item = record.pending
    if (!item || snapshot.state !== 'working') return
    if (now() >= item.expires) { record.pending = null; return }
    if (op === 'status' && item.step === 'claim') {
      const {id,mode,text,expires} = item
      item.step = 'write'
      delete item.text
      return {...snapshot,handoff:{id,mode,text,expires}}
    }
    if (context.id !== item.id || item.step === 'claim') return
    if (op === 'check' && item.step === context.stage && ['write','send'].includes(context.stage)) {
      item.step = item.step === 'write' && item.mode === 'send' ? 'send' : 'done'
      return {...snapshot,allowed:true}
    }
    if (op === 'ack') {
      record.pending = null
      record.child.stdin.write(`ack ${item.id} ${context.code}\n`)
    }
  }

  function receive(record, line) {
    if (current !== record || record.closing) return
    let event
    try { event = JSON.parse(line) } catch { return }
    if (!barStates.has(event?.state)) return
    const {state, error} = event
    if (state !== 'working' || error) record.pending = null
    const notice = normalizeNotice(event.notice)
    if (state === 'closed') {
      record.closing = true
      set('stopping') // do not advertise closed before the process actually exits
      arm(record, stopMs)
      return
    }
    if (record.pausing && state !== 'paused') return
    if (state === 'stopping') record.pausing = true
    if (state === 'paused') record.pausing = false
    if (state === 'starting' || state === 'stopping') {
      if (snapshot.state !== state) arm(record, state === 'starting' ? startMs : stopMs)
    } else clearTimeout(record.timer)
    if (state === 'working' && !error && event.handoff && ['listening','working'].includes(snapshot.state)) {
      enqueue(record, event.handoff)
    }
    // Typed tasks run without the microphone; never show it as open when it is not.
    const mic = ['listening', 'working'].includes(state) && typeof event.mic === 'boolean' ? event.mic : undefined
    set(state, error == null ? null : errors.has(error) ? error : 'failed', notice, mic)
  }

  function open(context) {
    let child
    try { child = spawnBar() } catch { set('closed', 'missing'); return }
    const {promise, resolve} = Promise.withResolvers()
    const record = current = {child, done: promise, closing: false, pausing: false, binding:bind(context), seen:new Set()}
    set('opening', null, null)
    arm(record, startMs)
    const lines = createInterface({input: child.stdout})
    const finish = code => {
      if (current !== record) return
      clearTimeout(record.timer)
      lines.close()
      current = undefined
      set('closed', snapshot.error === 'timeout' ? 'timeout' : code === 0 ? null : 'failed')
      resolve()
    }
    const brokenPipe = () => {
      if (current === record && !record.closing) stop(record, true)
    }
    lines.on('line', line => receive(record, line))
    lines.on('error', brokenPipe)
    child.stdin.on('error', brokenPipe)
    child.once('error', () => child.pid ? brokenPipe() : finish(1))
    child.once('exit', finish)
    child.once('close', finish)
  }

  async function dispatch(op, revision, context = {}) {
    if (disposed) return snapshot
    if (['status','check','ack'].includes(op)) {
      return exchange(current, op, context) ?? (op === 'check' ? {...snapshot,allowed:false} : snapshot)
    }
    if ((op === 'open' || op === 'listen') && revision !== snapshot.revision) return snapshot
    if (!current) {
      if (op === 'open') open(context)
    } else if (op === 'close') stop(current, true)
    else if (op === 'pause' && ['starting', 'listening', 'working'].includes(snapshot.state)) stop(current, false)
    else if (op === 'listen' && snapshot.state === 'paused') {
      current.binding = bind(context)
      set('starting')
      arm(current, startMs)
      current.child.stdin.write('listen\n')
    }
    return snapshot
  }

  /** The global shortcut: open with the text box focused, stop what is running, or close when idle. */
  function toggle() {
    if (disposed) return
    if (!current) {
      open({})
      if (current && !current.closing) current.child.stdin.write('focus\n')
    } else if (['starting', 'listening', 'working'].includes(snapshot.state)) stop(current, false)
    else if (snapshot.state === 'paused') stop(current, true)
  }

  return {dispatch, toggle, async dispose() {
    disposed = true
    const owned = current
    if (owned) {
      stop(owned, true)
      await owned.done
    }
  }}
}

/** Owns the small process that waits for one system-wide shortcut. The bar works without it. */
export function createShortcut({spawnHotkey, onToggle, retryMs = 5000, retries = 3}) {
  let child, timer, left = retries, disposed = false
  let state = {state: 'off'}
  function start() {
    timer = undefined
    let owned
    try { owned = child = spawnHotkey() } catch { state = {state: 'unavailable'}; return }
    const lines = createInterface({input: owned.stdout})
    let ended = false
    const finish = () => {
      if (ended) return
      ended = true
      lines.close()
      if (child === owned) child = undefined
      state = {state: 'unavailable'}
      if (disposed || left-- <= 0) return
      timer = setTimeout(start, retryMs)
      timer.unref?.()
    }
    lines.on('line', line => {
      if (disposed || child !== owned) return
      let event
      try { event = JSON.parse(line) } catch { return }
      if (event?.event === 'toggle') onToggle()
      else if (['ready', 'busy', 'off'].includes(event?.event)) {
        const hotkey = cleanText(event.hotkey, 40)
        state = hotkey ? {state: event.event, hotkey} : {state: event.event}
      }
    })
    lines.on('error', () => {})
    owned.stdin.on('error', () => {})
    owned.once('error', finish)
    owned.once('exit', finish)
  }
  return {
    start, snapshot: () => state,
    dispose() {
      disposed = true
      clearTimeout(timer)
      child?.stdin.end() // the helper exits when its input closes
    },
  }
}
