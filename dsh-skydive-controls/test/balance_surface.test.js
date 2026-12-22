import { test } from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate as next, setTimeout as wait } from 'node:timers/promises'
import { routeFor, apply } from '../index.js'

let plugin
globalThis.__ModuleLoader__ = { load(entry) { plugin = entry.factory() } }
try { await import('../client.js') } finally { delete globalThis.__ModuleLoader__ }
const {createStore, cleanGuard, guardInfo, guardTooltip} = plugin

const goodBalance = {status:'ok', currency:'CNY', totalBalance:3.93, fetchedAt:1000, account:'private', token:'private'}

test('the client keeps only typed guard fields and never renders private payload data', () => {
  const raw = {phase:'watching', thresholdCny:0.6, switchedAt:null, balance:goodBalance, apiKey:'private', nested:{secret:'private'}}
  assert.deepEqual(cleanGuard(raw), {phase:'watching', thresholdCny:0.6, balance:{status:'ok',currency:'CNY',totalBalance:3.93,fetchedAt:1000}})
  for (const value of [null, [], {phase:'unknown-extra'}, {phase:'__proto__'}]) assert.equal(cleanGuard(value), undefined)
  assert.equal(cleanGuard({phase:'watching', reason:'<img src=x>', balance:{status:'OK<script>', currency:'cny', totalBalance:Infinity, fetchedAt:NaN}}).reason, undefined)
  assert.deepEqual(cleanGuard({phase:'watching',reason:'<img src=x>',balance:{status:'OK<script>',currency:'cny',totalBalance:Infinity,fetchedAt:NaN}}), {phase:'watching'})
})

test('guard badges distinguish healthy, warning and failed states; tooltips explain currency and reasons', () => {
  assert.deepEqual(guardInfo({phase:'watching'}), {tone:'ok',labelKey:'guardWatching'})
  assert.equal(guardInfo({phase:'switching'}).tone, 'warn')
  assert.equal(guardInfo({phase:'switched'}).tone, 'ok')
  assert.equal(guardInfo({phase:'failed'}).tone, 'alert')
  assert.equal(guardInfo({phase:'unavailable'}).tone, 'alert')
  assert.equal(guardInfo({phase:'other-model'}).tone, 'warn')
  assert.equal(guardInfo({phase:'starting'}), null)
  assert.equal(guardInfo(undefined), null)
  const t = key => key
  const healthy = guardTooltip({phase:'watching',balance:goodBalance}, t)
  assert.match(healthy, /¥3\.93/)
  assert.match(healthy, /guardWatchingTitle/)
  const failed = guardTooltip({phase:'failed',reason:'switch-failed',balance:goodBalance}, t)
  assert.match(failed, /guardFailedTitle/)
  assert.match(failed, /guardReasonSwitchFailed/)
  const unknown = guardTooltip({phase:'unknown',reason:'balance-stale',balance:goodBalance}, t)
  assert.doesNotMatch(unknown, /¥/)
  assert.match(unknown, /guardUnknownTitle/)
  assert.doesNotMatch(unknown, /private/)
})

function fixture() {
  const calls = []
  const store = createStore((channel, endpoint, payload, signal) => {
    const {promise, resolve, reject} = Promise.withResolvers()
    calls.push({payload, signal, reject, send(state, revision, extra={}) {
      resolve({ok:true, value:{state, revision, error:null, ...extra}})
    }})
    return promise
  })
  return {calls, store}
}

test('only the confirmed visible session is reported, and the guard survives actions but not transport loss', async t => {
  const {store, calls} = fixture()
  t.after(store.dispose)
  store.subscribe(() => {})
  assert.equal(calls.length, 1)
  assert.deepEqual(calls[0].payload, {op:'status'})
  assert.equal(store.observeSession('bad id'), false)
  assert.equal(store.observeSession('session:live-1'), true)
  assert.equal(calls.length, 2)
  assert.deepEqual(calls[1].payload, {op:'status',sessionId:'session:live-1'})
  assert.equal(calls[0].signal.aborted, true)
  assert.equal(store.observeSession('session:live-1'), true)
  assert.equal(calls.length, 2)
  calls[1].send('paused','r2',{guard:{phase:'watching',balance:goodBalance,apiKey:'private'}})
  await next()
  assert.deepEqual(store.getSnapshot().guard, {phase:'watching',balance:{status:'ok',currency:'CNY',totalBalance:3.93,fetchedAt:1000}})
  assert.doesNotMatch(JSON.stringify(store.getSnapshot()), /private/)
  store.observeSession('session:live-2')
  assert.deepEqual(calls[2].payload, {op:'status',sessionId:'session:live-2'})
  calls[2].send('paused','r2',{guard:{phase:'switched',balance:goodBalance}})
  await next()
  store.request('listen','r2')
  assert.deepEqual(calls[3].payload, {op:'listen',revision:'r2',sessionId:'session:live-2'})
  calls[3].reject(Error('private transport detail'))
  await next()
  assert.equal(store.getSnapshot().state, 'offline')
  assert.equal('guard' in store.getSnapshot(), false)
})

function routeRequest(route) {
  return payload => route.fetch(new Request('http://dsh.internal/api/skydive-controls', {
    method:'POST', headers:{'content-type':'application/json',host:'127.0.0.1:50800'},
    body:JSON.stringify({type:'client-request',rpcId:'abc',method:'skydive-controls',payload}),
  }))
}

test('the Host route accepts only valid session ids and returns guard telemetry with status', async () => {
  const seen = [], dispatched = []
  const guard = {
    observeSession(value) { seen.push(value); return true },
    snapshot() { return {phase:'watching',balance:{status:'ok',currency:'CNY',totalBalance:3.93}} },
  }
  const controller = {async dispatch(op, revision) { dispatched.push({op,revision}); return {state:'paused',revision:'r2',error:null} }}
  const req = routeRequest(routeFor(controller, guard))
  const response = await req({op:'status',sessionId:'session:live-1'})
  assert.equal(response.status, 200)
  const body = await response.json()
  assert.equal(body.result.ok, true)
  assert.equal(body.result.value.guard.phase, 'watching')
  assert.deepEqual(dispatched, [{op:'status',revision:undefined}])
  assert.deepEqual(seen, ['session:live-1'])
  const plain = routeRequest(routeFor(controller))
  assert.equal('guard' in (await (await plain({op:'status'})).json()).result.value, false)
  for (const sessionId of ['bad id','../other','x'.repeat(201),123,{}]) {
    const invalid = await req({op:'status',sessionId})
    assert.equal(invalid.status, 400)
  }
  assert.equal(seen.length, 1)
  assert.deepEqual(dispatched.map(item => item.op), ['status', 'status'])
})

test('apply reads the Host balance, model and session services, switches only the reported session and disposes its timer', async t => {
  let selected = {provider:'deepseek-account',model:'deepseek-flash',reasoningEffort:'max'}
  let refreshes = 0
  const model = {current: () => ({...selected}), select: choice => { selected = {...choice} }}
  const costMeter = {
    async refreshBalance() { refreshes++; return {ok:true,state:{balance:{status:'ok',currency:'CNY',totalBalance:0.6,fetchedAt:Date.now()}}} },
    async getState() { return {balance:{status:'ok',currency:'CNY',totalBalance:0.6,fetchedAt:Date.now()}} },
  }
  const services = {
    costMeter,
    llm:{isModelInCatalog:(provider, id) => provider === 'codex' && id === 'gpt-6.2-astra',resolveCallConfig:async () => ({})},
    sessionController:{resolveAgent:id => id === 'session:live-1' ? {agent:{model}} : {error:'not-found'}},
  }
  let route, cleanup
  apply({get:name => services[name], connection:{fetch:{register:value => { route = value }}}, effect:fn => { cleanup = fn() }}, {balanceGuard:true,pollMs:100,refreshMs:1000})
  t.after(() => cleanup?.())
  const req = routeRequest(route)
  const status = async () => (await (await req({op:'status',sessionId:'session:live-1'})).json()).result.value
  let value
  for (let i=0;i<30;i++) {
    value = await status()
    if (value.guard?.phase === 'switched') break
    await wait(20)
  }
  assert.equal(value.guard.phase, 'switched')
  assert.equal(value.guard.switchedAt > 0, true)
  assert.deepEqual(selected, {provider:'codex',model:'gpt-6.2-astra',reasoningEffort:'max'})
  assert.equal(refreshes > 0, true)
  await cleanup()
  cleanup = undefined
  const stopped = refreshes
  await wait(260)
  assert.equal(refreshes, stopped)
})

test('the balance guard is off unless asked for', () => {
  const asked = []
  let cleanup
  apply({get:name => { asked.push(name) }, connection:{fetch:{register() {}}}, effect:fn => { cleanup = fn() }}, {})
  cleanup()
  assert.deepEqual(asked, [])
})
