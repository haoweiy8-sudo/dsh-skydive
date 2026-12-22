import { test } from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate as next } from 'node:timers/promises'

// Only collect the actual Client module. No browser, DOM or React substitutes.
let plugin
globalThis.__ModuleLoader__ = { load(entry) { plugin = entry.factory() } }
try { await import('../client.js') } finally { delete globalThis.__ModuleLoader__ }
const {view, createStore} = plugin

test('only a confirmed paused bar allows starting the microphone', () => {
  for (const state of ['closed','opening','stopping','unknown','offline']) {
    assert.equal(view(state).micDisabled, true)
    assert.equal(view(state).micOp, null)
  }
  assert.equal(view('closed').mainOp, 'open')
  assert.equal(view('paused').micOp, 'listen')
  for (const state of ['starting', 'listening', 'working']) {
    assert.equal(view(state).micOp, 'pause')
    assert.equal(view(state).closeEnabled, true)
    assert.equal(view(state).mainOp, 'close')
  }
  assert.equal(view('opening').mainOp, 'close')
  assert.equal(view('offline').mainOp, 'status')
})

test('unknown transport and stopping do not claim the mic is off; offline shows stop guidance', () => {
  for (const state of ['offline', 'unknown', 'stopping']) {
    const v = view(state)
    assert.equal(v.micPressed, undefined)
    assert.equal(v.micIcon, 'unknown')
    assert.equal(v.micDisabled, true)
  }
  assert.equal(view('offline').notice, 'stopOnBar')
  assert.equal(view('offline').switchChecked, undefined)
  for (const state of ['paused', 'closed']) {
    assert.equal(view(state).micPressed, false)
    assert.equal(view(state).micIcon, 'muted')
  }
  assert.equal(view('listening').micPressed, true)
  assert.equal(view('working').micIcon, 'active')
})

function fixture(clock) {
  const calls = []
  const store = createStore((channel, endpoint, payload, signal) => {
    const {promise, resolve, reject} = Promise.withResolvers()
    calls.push({channel, endpoint, payload, signal, reject, send(state, revision) {
      resolve({ok:true, value:{state, revision, error:null}})
    }})
    return promise
  }, clock)
  return {calls, store}
}

test('sessions share one status request; unmount cancels polling, never starts the mic', async t => {
  const {store, calls} = fixture()
  t.after(store.dispose)
  const a = store.subscribe(() => {}), b = store.subscribe(() => {})
  assert.equal(calls.length, 1)
  assert.equal(calls[0].channel, '/api')
  assert.equal(calls[0].endpoint, 'skydive-controls')
  assert.deepEqual(calls[0].payload, {op:'status'})
  a()
  assert.equal(calls[0].signal.aborted, false)
  b()
  assert.equal(calls[0].signal.aborted, true)
  store.subscribe(() => {})
  calls[1].send('closed', 'b')
  await next()
  calls[0].send('listening', 'old')
  await next()
  assert.equal(store.getSnapshot().state, 'closed')
  assert.equal(calls.length, 2)
})

test('stale status cannot overwrite a close, double clicks do not replay, starts use the displayed revision', async t => {
  const {calls, store} = fixture()
  t.after(store.dispose)
  store.subscribe(() => {})
  calls[0].send('paused', 'a')
  await next()
  store.request('listen', 'old')
  store.request('listen', 'a')
  store.request('listen', 'a')
  assert.equal(calls.length, 2)
  assert.deepEqual(calls[1].payload, {op:'listen',revision:'a'})
  calls[1].send('starting', 'b')
  await next()
  store.request('status')
  store.request('close', 'b')
  assert.equal(calls[3].payload.op, 'close')
  calls[3].send('closed', 'd')
  await next()
  calls[2].send('listening', 'c')
  await next()
  assert.equal(store.getSnapshot().state, 'closed')
  store.request('listen', 'd')
  assert.equal(calls.length, 4)
})

test('a second click after pause and rerender cannot rearm the microphone', async t => {
  let now = 0
  const {calls, store} = fixture(() => now)
  t.after(store.dispose)
  store.subscribe(() => {})
  calls[0].send('listening', 'a')
  await next()
  store.request('pause', 'a')
  calls[1].send('paused', 'b')
  await next()
  now = 210
  store.request('listen', 'b')
  assert.deepEqual(calls.map(c => c.payload.op), ['status', 'pause'])
  now = 950
  store.request('listen', 'b')
  calls[2].send('starting', 'c')
  await next()
  store.request('pause', 'c')
  assert.deepEqual(calls.map(c => c.payload.op), ['status', 'pause', 'listen', 'pause'])
})

test('main switch double activation cannot undo open or close across new revisions', async t => {
  let now = 10
  const {calls, store} = fixture(() => now)
  t.after(store.dispose)
  store.subscribe(() => {})
  calls[0].send('closed', 'a')
  await next()
  store.request('open', 'a')
  calls[1].send('paused', 'b')
  await next()
  now = 200
  store.request('close', 'b')
  assert.equal(calls.length, 2)
  now = 900
  store.request('close', 'b')
  calls[2].send('closed', 'c')
  await next()
  now = 1100
  store.request('open', 'c')
  assert.deepEqual(calls.map(c => c.payload.op), ['status', 'open', 'close'])
})

test('an immediate deliberate mic start and emergency close use different controls', async t => {
  const {calls, store} = fixture(() => 100)
  t.after(store.dispose)
  store.subscribe(() => {})
  calls[0].send('closed', 'a')
  await next()
  store.request('open', 'a')
  calls[1].send('paused', 'b')
  await next()
  store.request('listen', 'b')
  calls[2].send('starting', 'c')
  await next()
  store.request('close', 'c')
  assert.deepEqual(calls.map(c => c.payload.op), ['status', 'open', 'listen', 'close'])
})

test('on transport loss the last state is not presented as known and actions cannot be retried silently', async t => {
  const {calls, store} = fixture()
  t.after(store.dispose)
  store.subscribe(() => {})
  calls[0].send('paused', 'a')
  await next()
  store.request('listen', 'a')
  calls[1].reject(Error('not public'))
  await next()
  assert.equal(store.getSnapshot().state, 'offline')
  assert.doesNotMatch(JSON.stringify(store.getSnapshot()), /not public/)
  store.request('listen', 'a')
  store.request('status')
  assert.deepEqual(calls[2].payload, {op:'status'})
  store.dispose()
  assert.equal(calls[2].signal.aborted, true)
  store.request('open', 'a')
  assert.equal(calls.length, 3)
})
