import { test } from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter, once } from 'node:events'
import { PassThrough } from 'node:stream'
import { setTimeout as wait } from 'node:timers/promises'
import { createController, createShortcut } from '../controller.js'
import { routeFor, spawnHotkey } from '../index.js'

let plugin
globalThis.__ModuleLoader__ = { load(entry) { plugin = entry.factory() } }
try { await import('../client.js') } finally { delete globalThis.__ModuleLoader__ }

function fakeProcess() {
  const child = Object.assign(new EventEmitter(), {
    stdin: new PassThrough(), stdout: new PassThrough(), commands: [],
    report(event) { this.stdout.write(JSON.stringify(event) + '\n') },
    kill() { this.emit('exit', null) },
  })
  child.stdin.on('data', chunk => child.commands.push(...chunk.toString().trim().split('\n')))
  return child
}
const tick = () => wait(5)

test('the shortcut opens with the text box focused, stops a task, then closes', async t => {
  const children = []
  const controller = createController({spawnBar() { children.push(fakeProcess()); return children.at(-1) }})
  t.after(async () => { for (const c of children) c.emit('exit', 0); await controller.dispose() })
  controller.toggle()
  controller.toggle() // still opening: a second press must not start another bar
  assert.equal(children.length, 1)
  const [bar] = children
  await tick()
  assert.deepEqual(bar.commands, ['focus'])
  bar.report({state: 'paused', error: null, mic: false})
  bar.report({state: 'working', error: null, mic: false})
  await tick()
  const status = await controller.dispatch('status')
  assert.deepEqual([status.state, status.mic], ['working', false])
  controller.toggle()
  await tick()
  assert.equal(bar.commands.at(-1), 'pause')
  bar.report({state: 'paused', error: null, mic: false})
  await tick()
  controller.toggle()
  await tick()
  assert.equal(bar.commands.at(-1), 'close')
  bar.emit('exit', 0)
  assert.equal((await controller.dispatch('status')).state, 'closed')
})

test('an unavailable model keeps its own error and mic is reported only while it matters', async t => {
  const bar = fakeProcess()
  const controller = createController({spawnBar: () => bar})
  t.after(async () => { bar.emit('exit', 0); await controller.dispose() })
  controller.toggle()
  bar.report({state: 'listening', error: null, mic: true})
  await tick()
  const listening = await controller.dispatch('status')
  assert.equal(listening.mic, true)
  bar.report({state: 'working', error: null, mic: true})
  bar.report({state: 'working', error: null, mic: false})
  await tick()
  const muted = await controller.dispatch('status')
  assert.equal(muted.mic, false)
  assert.notEqual(muted.revision, listening.revision)
  bar.report({state: 'paused', error: 'route', mic: false})
  await tick()
  const paused = await controller.dispatch('status')
  assert.equal(paused.error, 'route')
  assert.equal('mic' in paused, false)
})

test('the shortcut helper reports its state, restarts a limited number of times and stops with the Host', async () => {
  const children = []
  let toggles = 0
  const shortcut = createShortcut({
    spawnHotkey() { children.push(fakeProcess()); return children.at(-1) },
    onToggle: () => toggles++, retryMs: 1, retries: 2,
  })
  shortcut.start()
  children[0].report({event: 'ready', hotkey: 'ctrl+alt+space'})
  children[0].report({event: 'toggle'})
  children[0].stdout.write('not json\n')
  await tick()
  assert.equal(toggles, 1)
  assert.deepEqual(shortcut.snapshot(), {state: 'ready', hotkey: 'ctrl+alt+space'})
  for (let i = 0; i < 4; i++) { children.at(-1).emit('exit', 1); await wait(20) }
  assert.equal(children.length, 3)
  assert.deepEqual(shortcut.snapshot(), {state: 'unavailable'})
  const other = createShortcut({spawnHotkey: () => children[0], onToggle() {}})
  other.start()
  const closed = once(children[0].stdin, 'finish')
  other.dispose()
  await closed
  const missing = createShortcut({spawnHotkey() { throw Error('missing') }, onToggle() {}})
  missing.start()
  assert.deepEqual(missing.snapshot(), {state: 'unavailable'})
})

test('the real helper starts, follows its settings file and exits when the Host goes away',
  {skip: process.platform !== 'win32', timeout: 15000}, async () => {
    const child = spawnHotkey()
    const [line] = await once(child.stdout, 'data')
    assert.ok(['ready', 'busy', 'off'].includes(JSON.parse(line.toString().split('\n')[0]).event))
    const exited = once(child, 'exit')
    child.stdin.end()
    assert.equal((await exited)[0], 0)
  })

test('the page shows the shortcut and never shows an open microphone for a typed task', async () => {
  const {view, cleanShortcut, createStore} = plugin
  assert.deepEqual([view('working', false).micIcon, view('working', false).micPressed], ['muted', false])
  assert.equal(view('working', false).micOp, 'pause')
  assert.equal(view('working', true).micIcon, 'active')
  assert.equal(view('working').micIcon, 'active')
  assert.deepEqual(cleanShortcut({state: 'busy', hotkey: 'ctrl+f9', extra: 1}), {state: 'busy', hotkey: 'ctrl+f9'})
  for (const bad of [null, {state: 'off'}, {state: 'ready', hotkey: '<b>'}, {state: 'x', hotkey: 'a'}])
    assert.equal(cleanShortcut(bad), undefined)
  const value = {state: 'working', revision: 'r1', error: null, mic: false, shortcut: {state: 'ready', hotkey: 'ctrl+f9'}}
  const store = createStore(async () => ({ok: true, value}))
  store.subscribe(() => {})
  await tick()
  assert.equal(store.getSnapshot().mic, false)
  assert.deepEqual(store.getSnapshot().shortcut, {state: 'ready', hotkey: 'ctrl+f9'})
  store.dispose()
})

test('the route adds the shortcut state and accepts no new operations', async () => {
  const route = routeFor({dispatch: async () => ({state: 'closed', revision: 'r'})}, undefined, {snapshot: () => ({state: 'off'})})
  const post = payload => route.fetch(new Request('http://127.0.0.1/api/skydive-controls', {
    method: 'POST', headers: {'content-type': 'application/json', host: '127.0.0.1'},
    body: JSON.stringify({type: 'client-request', method: 'skydive-controls', rpcId: 'a', payload}),
  }))
  assert.deepEqual((await (await post({op: 'status'})).json()).result.value, {state: 'closed', revision: 'r', shortcut: {state: 'off'}})
  for (const op of ['toggle', 'focus', 'text', 'allow']) assert.equal((await post({op})).status, 400)
})
