import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createBalanceGuard, TARGET, PRIMARY, DEFAULTS } from '../balance_guard.js'

const NOW = 1_800_000_000_000
const SID = 'session-01234567-89ab-cdef-0123-456789abcdef'
const balance = (totalBalance, extra = {}) => ({
  balance: { status: 'ok', currency: 'CNY', totalBalance, fetchedAt: NOW, ...extra },
})

function fixture(options = {}) {
  const calls = []
  let clock = NOW
  let quote = options.quote ?? balance(3.93)
  let current = options.current ?? { ...PRIMARY, reasoningEffort: 'high' }
  let selected = 0
  const meter = {
    async getState() { calls.push('state'); return quote },
    async refreshBalance() {
      calls.push('refresh')
      if (options.refreshError) throw Error('secret refresh failure')
      if (options.refreshOk === false) return { ok: false, message: 'private upstream detail', state: quote }
      return { ok: true, state: quote }
    },
  }
  const llm = {
    async isModelInCatalog(provider, model) {
      calls.push(`catalog:${provider}/${model}`)
      if (options.catalogError) throw Error('private catalog detail')
      return options.catalog ?? true
    },
    async resolveCallConfig(selection) {
      calls.push(`validate:${selection.provider}/${selection.model}/${selection.reasoningEffort}`)
      if (options.validationError) throw Error('private validation detail')
      return selection
    },
  }
  const agent = { model: {
    current() { calls.push('current'); return current },
    select(selection) {
      calls.push('select'); selected += 1
      if (options.selectError) throw Error('private selection detail')
      if (!options.unconfirmed) current = { ...selection }
    },
  } }
  const sessionController = {
    async resolveAgent(sessionId) {
      calls.push(`resolve:${sessionId}`)
      return options.sessionError ? { error: Error('private session detail') } : { agent }
    },
  }
  const guard = createBalanceGuard({
    getCostMeter: () => options.noMeter ? undefined : meter,
    getLlm: () => options.noLlm ? undefined : llm,
    getSessionController: () => sessionController,
    now: () => clock,
  }, { operationTimeoutMs: 80, ...options.config })
  if (options.session !== null) guard.observeSession(options.session ?? SID)
  return {
    guard, calls,
    setClock(value) { clock = value },
    setQuote(value) { quote = value },
    get current() { return current },
    get selected() { return selected },
  }
}

test('a fresh CNY balance above the limit is only watched', async () => {
  const f = fixture({ quote: balance(0.6001) })
  const snapshot = await f.guard.tick()
  assert.equal(snapshot.phase, 'watching')
  assert.equal(snapshot.reason, null)
  assert.equal(snapshot.thresholdCny, DEFAULTS.thresholdCny)
  assert.equal(snapshot.balance.totalBalance, 0.6001)
  assert.deepEqual(f.calls, ['refresh'])
  assert.equal(f.selected, 0)
  assert.equal(f.current.model, PRIMARY.model)
})

test('the limit is inclusive and switches only the reported live session to Astra Max', async () => {
  const f = fixture({ quote: balance(0.6) })
  const snapshot = await f.guard.tick()
  assert.equal(snapshot.phase, 'switched')
  assert.equal(snapshot.switchedAt, NOW)
  assert.deepEqual(snapshot.fallback, TARGET)
  assert.deepEqual(f.current, TARGET)
  assert.equal(f.selected, 1)
  assert.deepEqual(f.calls, [
    'refresh',
    `resolve:${SID}`,
    'current',
    'catalog:codex/gpt-6.2-astra',
    'validate:codex/gpt-6.2-astra/max',
    'current',
    'select',
    'current',
  ])
  // Repeated polls are idempotent and do not append duplicate model selections.
  await f.guard.tick()
  assert.equal(f.selected, 1)
  assert.equal((await f.guard.snapshot()).phase, 'switched')
})

test('the guard observes the currently visible session; invalid ids are ignored', async () => {
  const f = fixture({ quote: balance(0.2), session: null })
  assert.equal((await f.guard.tick()).phase, 'no-session')
  assert.equal(f.selected, 0)
  assert.equal(f.guard.observeSession('bad id'), false)
  assert.equal(f.guard.observeSession('../other'), false)
  assert.equal(f.guard.observeSession(SID), true)
  await f.guard.tick()
  assert.ok(f.calls.includes(`resolve:${SID}`))
  assert.equal(f.selected, 1)
})

test('already being on Astra Max is success without another selection', async () => {
  const f = fixture({ quote: balance(0.1), current: { ...TARGET } })
  const snapshot = await f.guard.tick()
  assert.equal(snapshot.phase, 'switched')
  assert.equal(f.selected, 0)
  assert.deepEqual(f.calls, ['refresh', `resolve:${SID}`, 'current'])
})

test('a non-DeepSeek model is never overwritten', async () => {
  const other = { provider: 'codex', model: 'gpt-6.3-astra', reasoningEffort: 'max' }
  const f = fixture({ quote: balance(0.1), current: other })
  assert.equal((await f.guard.tick()).phase, 'other-model')
  assert.deepEqual(f.current, other)
  assert.equal(f.selected, 0)
  assert.ok(!f.calls.some(c => c.startsWith('catalog:') || c.startsWith('validate:')))
})

test('a missing, unsupported or rejected fallback leaves the session untouched', async () => {
  for (const [options, reason] of [
    [{ catalog: false }, 'target-missing'],
    [{ catalogError: true }, 'target-check-failed'],
    [{ validationError: true }, 'target-rejected'],
  ]) {
    const f = fixture({ quote: balance(0.4), ...options })
    const snapshot = await f.guard.tick()
    assert.equal(snapshot.phase, 'unavailable', reason)
    assert.equal(snapshot.reason, reason)
    assert.equal(f.selected, 0)
    assert.equal(f.current.model, PRIMARY.model)
    assert.doesNotMatch(JSON.stringify(snapshot), /private|detail/)
  }
})

test('missing model services are reported instead of guessing', async () => {
  const f = fixture({ quote: balance(0.4), noLlm: true })
  const snapshot = await f.guard.tick()
  assert.equal(snapshot.phase, 'failed')
  assert.equal(snapshot.reason, 'model-service-missing')
  assert.equal(f.selected, 0)
})

test('failed, unavailable or unconfirmed selections never claim success', async () => {
  for (const [options, reason] of [
    [{ sessionError: true }, 'session-unavailable'],
    [{ selectError: true }, 'switch-failed'],
    [{ unconfirmed: true }, 'switch-unconfirmed'],
  ]) {
    const f = fixture({ quote: balance(0.4), ...options })
    const snapshot = await f.guard.tick()
    assert.equal(snapshot.phase, 'failed', reason)
    assert.equal(snapshot.reason, reason)
    assert.equal(snapshot.switchedAt, null)
    assert.doesNotMatch(JSON.stringify(snapshot), /private/)
  }
})

test('no switch is attempted from stale, failed, missing, invalid or non-CNY balance data', async () => {
  const cases = [
    [balance(0.1, { fetchedAt: NOW - 180001 }), {}, 'balance-stale'],
    [balance(0.1, { status: 'error' }), {}, 'balance-status'],
    [balance(0.1, { currency: 'USD' }), {}, 'balance-currency'],
    [balance(0.1, { totalBalance: null }), {}, 'balance-invalid'],
    [balance(0.1), { refreshOk: false, quoteSet: true }, 'balance-stale'],
    [balance(0.1), { refreshError: true }, 'balance-stale'],
  ]
  for (const [quote, extra, reason] of cases) {
    const f = fixture({ quote, ...extra })
    if (extra.refreshOk === false || extra.refreshError) f.setQuote(balance(0.1, { fetchedAt: NOW - 180001 }))
    const snapshot = await f.guard.tick()
    assert.equal(snapshot.phase, 'unknown', reason)
    assert.equal(f.selected, 0)
    assert.ok(!f.calls.some(c => c.startsWith('select')))
    assert.doesNotMatch(JSON.stringify(snapshot), /private|secret/)
  }
  const missing = fixture({ noMeter: true })
  const snapshot = await missing.guard.tick()
  assert.equal(snapshot.phase, 'unknown')
  assert.equal(snapshot.reason, 'service-missing')
})

test('forced balance refresh is rate limited and the timer is disposed cleanly', async () => {
  const intervals = []
  const f = fixture({ config: { refreshMs: 1000, pollMs: 500 } })
  // Use the real timers for bounded(), but record the polling interval separately.
  const actual = createBalanceGuard({
    getCostMeter: () => ({
      async refreshBalance() { f.calls.push('timed-refresh'); return { ok: true, state: balance(2) } },
      async getState() { f.calls.push('timed-state'); return balance(2) },
    }),
    now: () => fClock,
    timers: {
      setTimeout, clearTimeout,
      setInterval(fn, ms) { const handle = { fn, ms, cleared: false, unref() {} }; intervals.push(handle); return handle },
      clearInterval(handle) { handle.cleared = true },
    },
  }, { pollMs: 500, refreshMs: 1000 })
  let fClock = NOW
  actual.start()
  assert.equal(intervals.length, 1)
  assert.equal(intervals[0].ms, 500)
  await actual.tick()
  assert.deepEqual(f.calls, ['timed-refresh'])
  fClock += 500
  intervals[0].fn()
  await actual.tick()
  assert.deepEqual(f.calls, ['timed-refresh', 'timed-state'])
  fClock += 600
  intervals[0].fn()
  await actual.tick()
  assert.deepEqual(f.calls, ['timed-refresh', 'timed-state', 'timed-refresh'])
  actual.dispose()
  assert.equal(intervals[0].cleared, true)
  await actual.tick()
  assert.equal(f.calls.length, 3)
})

test('a hung model check times out and remains safe', async () => {
  const hanging = fixture({ quote: balance(0.1), config: { operationTimeoutMs: 50 } })
  // Replace only the validation call with a never-settling promise.
  const original = hanging.guard
  const guard = createBalanceGuard({
    getCostMeter: () => ({
      async refreshBalance() { return { ok: true, state: balance(0.1) } },
      async getState() { return balance(0.1) },
    }),
    getLlm: () => ({ isModelInCatalog: async () => true, resolveCallConfig: () => new Promise(() => {}) }),
    getSessionController: () => ({ async resolveAgent() {
      return { agent: { model: { current: () => ({ ...PRIMARY }), select() { assert.fail('must not select after a timeout') } } } }
    } }),
    now: () => NOW,
  }, { operationTimeoutMs: 50 })
  guard.observeSession(SID)
  const snapshot = await guard.tick()
  assert.equal(snapshot.phase, 'unavailable')
  assert.equal(snapshot.reason, 'timeout')
  assert.equal(original.snapshot().phase, 'starting')
  hanging.guard.dispose()
})
