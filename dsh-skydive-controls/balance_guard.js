/**
 * Session-local safety net for a running account balance.
 *
 * The guard only acts on a fresh, successful CNY quote at or below the limit.
 * It never changes the global default model, never edits another session, and
 * only selects the fallback after the live model runtime confirms that the
 * route and its requested reasoning effort are usable.
 */

export const TARGET = Object.freeze({
  provider: 'codex',
  model: 'gpt-6.2-astra',
  reasoningEffort: 'max',
})
export const PRIMARY = Object.freeze({ provider: 'deepseek-account', model: 'deepseek-flash' })
export const DEFAULT_THRESHOLD_CNY = 0.6

export const DEFAULTS = Object.freeze({
  thresholdCny: DEFAULT_THRESHOLD_CNY,
  pollMs: 5000,
  refreshMs: 30000,
  maxBalanceAgeMs: 180000,
  operationTimeoutMs: 12000,
})

const SESSION_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$/

function positive(value, fallback, min) {
  const number = typeof value === 'number' ? value : Number.NaN
  return Number.isFinite(number) && number >= min ? number : fallback
}

function settingsFrom(config = {}) {
  return {
    thresholdCny: positive(config.thresholdCny, DEFAULTS.thresholdCny, 0),
    pollMs: positive(config.pollMs, DEFAULTS.pollMs, 100),
    refreshMs: positive(config.refreshMs, DEFAULTS.refreshMs, 1000),
    maxBalanceAgeMs: positive(config.maxBalanceAgeMs, DEFAULTS.maxBalanceAgeMs, 1000),
    operationTimeoutMs: positive(config.operationTimeoutMs, DEFAULTS.operationTimeoutMs, 50),
  }
}

function selectionOf(value) {
  if (!value || typeof value !== 'object') return null
  if (typeof value.provider !== 'string' || typeof value.model !== 'string') return null
  return { provider: value.provider, model: value.model, reasoningEffort: value.reasoningEffort }
}

function isTarget(selection) {
  return selection?.provider === TARGET.provider && selection?.model === TARGET.model &&
    selection?.reasoningEffort === TARGET.reasoningEffort
}

function isPrimary(selection) {
  return selection?.provider === PRIMARY.provider && selection?.model === PRIMARY.model
}

function balanceOf(state) {
  const raw = state && typeof state === 'object' && state.balance && typeof state.balance === 'object'
    ? state.balance : null
  if (!raw) return null
  const clean = {}
  if (typeof raw.status === 'string') clean.status = raw.status
  if (typeof raw.currency === 'string') clean.currency = raw.currency
  if (typeof raw.totalBalance === 'number' && Number.isFinite(raw.totalBalance)) clean.totalBalance = raw.totalBalance
  if (typeof raw.fetchedAt === 'number' && Number.isFinite(raw.fetchedAt)) clean.fetchedAt = raw.fetchedAt
  return clean
}

/**
 * @param {{
 *   getCostMeter?: () => any,
 *   getLlm?: () => any,
 *   getSessionController?: () => any,
 *   onPhase?: (snapshot: any) => void,
 * }} dependencies
 * @param {Partial<typeof DEFAULTS>} [config]
 */
export function createBalanceGuard(dependencies = {}, config = {}) {
  const getCostMeter = dependencies.getCostMeter ?? (() => undefined)
  const getLlm = dependencies.getLlm ?? (() => undefined)
  const getSessionController = dependencies.getSessionController ?? (() => undefined)
  const onPhase = typeof dependencies.onPhase === 'function' ? dependencies.onPhase : null
  const settings = settingsFrom(config)
  const now = typeof dependencies.now === 'function' ? dependencies.now : () => Date.now()
  const timers = dependencies.timers ?? { setTimeout, clearTimeout, setInterval, clearInterval }

  let phase = 'starting', reason = null, balance = null, checkedAt = null, switchedAt = null
  let sessionId = null, disposed = false, started = false, timer = null, running = null
  let lastRefreshAt = -Infinity

  const state = () => ({
    version: 1, phase, reason,
    thresholdCny: settings.thresholdCny, currency: 'CNY', balance,
    fallback: { ...TARGET }, checkedAt, switchedAt,
  })

  function update(next, why = null) {
    if (disposed) return
    if (phase === next && reason === why) return
    phase = next
    reason = why
    if (next !== 'switched') switchedAt = null
    if (onPhase) {
      try { onPhase(state()) } catch { /* presentation failures cannot override the safety decision */ }
    }
  }

  function markSwitched() {
    if (disposed || (phase === 'switched' && switchedAt !== null)) return
    phase = 'switched'
    reason = null
    switchedAt = now()
    if (onPhase) {
      try { onPhase(state()) } catch { /* presentation failures cannot override the safety decision */ }
    }
  }

  async function bounded(label, operation) {
    let id
    try {
      return await Promise.race([
        Promise.resolve().then(operation),
        new Promise((_, reject) => {
          id = timers.setTimeout(() => reject(Object.assign(Error('timed out'), { guardReason: 'timeout' })), settings.operationTimeoutMs)
          id?.unref?.()
        }),
      ])
    } catch (error) {
      const safeReason = error?.guardReason === 'timeout' ? 'timeout' : label
      throw Object.assign(Error(safeReason), { guardReason: safeReason })
    } finally {
      timers.clearTimeout(id)
    }
  }

  function fail(label) {
    return Object.assign(Error(label), { guardReason: label })
  }

  async function readBalance() {
    const meter = getCostMeter()
    if (!meter || typeof meter.getState !== 'function') return { error: 'service-missing' }
    let raw
    if (now() - lastRefreshAt >= settings.refreshMs) {
      lastRefreshAt = now()
      if (typeof meter.refreshBalance === 'function') {
        try {
          const refreshed = await bounded('balance-error', () => meter.refreshBalance())
          if (refreshed?.ok === true && refreshed.state) raw = refreshed.state
          else if (refreshed?.ok === true && refreshed.balance) raw = refreshed
        } catch { /* read the cached value below, but never call a stale quote fresh */ }
      }
    }
    if (!raw) {
      try { raw = await bounded('balance-error', () => meter.getState()) }
      catch (error) { return { error: error?.guardReason === 'timeout' ? 'timeout' : 'balance-error' } }
    }
    const value = balanceOf(raw)
    if (!value) return { error: 'balance-missing' }
    if (value.status !== 'ok') return { value, error: 'balance-status' }
    if (value.currency !== 'CNY') return { value, error: 'balance-currency' }
    if (!Number.isFinite(value.totalBalance)) return { value, error: 'balance-invalid' }
    const age = now() - value.fetchedAt
    if (!Number.isFinite(age) || age < -5000 || age > settings.maxBalanceAgeMs) return { value, error: 'balance-stale' }
    return { value }
  }

  async function evaluate() {
    if (disposed) return
    const quote = await readBalance()
    if (disposed) return
    balance = quote.value ?? null
    checkedAt = now()
    if (quote.error) { update(quote.error === 'timeout' ? 'failed' : 'unknown', quote.error); return }
    if (quote.value.totalBalance > settings.thresholdCny) { update('watching'); return }
    if (!sessionId) { update('no-session'); return }

    const sessions = getSessionController()
    if (!sessions || typeof sessions.resolveAgent !== 'function') { update('failed', 'session-service-missing'); return }
    let resolved
    try {
      resolved = await bounded('session-unavailable', () => sessions.resolveAgent(sessionId))
    } catch (error) {
      update('failed', error?.guardReason ?? 'session-unavailable')
      return
    }
    if (disposed) return
    if (!resolved || 'error' in resolved || !resolved.agent?.model) { update('failed', 'session-unavailable'); return }
    const agent = resolved.agent
    let current
    try { current = selectionOf(await bounded('model-read-failed', () => agent.model.current())) }
    catch (error) { update('failed', error?.guardReason ?? 'model-read-failed'); return }
    if (isTarget(current)) { markSwitched(); return }
    if (!isPrimary(current)) { update('other-model'); return }

    update('switching')
    const llm = getLlm()
    if (!llm || typeof llm.resolveCallConfig !== 'function' || typeof llm.isModelInCatalog !== 'function') {
      update('failed', 'model-service-missing'); return
    }
    let present
    try { present = await bounded('target-check-failed', () => llm.isModelInCatalog(TARGET.provider, TARGET.model)) }
    catch (error) { update('unavailable', error?.guardReason ?? 'target-check-failed'); return }
    if (disposed) return
    if (!present) { update('unavailable', 'target-missing'); return }
    try { await bounded('target-rejected', () => llm.resolveCallConfig({ ...TARGET })) }
    catch (error) { update('unavailable', error?.guardReason ?? 'target-rejected'); return }
    if (disposed) return

    // The user may have changed the model while catalog checks were running.
    let latest
    try { latest = selectionOf(await bounded('model-read-failed', () => agent.model.current())) }
    catch (error) { update('failed', error?.guardReason ?? 'model-read-failed'); return }
    if (isTarget(latest)) { markSwitched(); return }
    if (!isPrimary(latest)) { update('other-model'); return }
    try { await bounded('switch-failed', () => agent.model.select({ ...TARGET })) }
    catch (error) { update('failed', error?.guardReason === 'timeout' ? 'timeout' : 'switch-failed'); return }
    if (disposed) return
    let confirmed
    try { confirmed = selectionOf(await bounded('model-read-failed', () => agent.model.current())) }
    catch (error) { update('failed', error?.guardReason ?? 'model-read-failed'); return }
    if (isTarget(confirmed)) { markSwitched(); return }
    update('failed', 'switch-unconfirmed')
  }

  function tick() {
    if (disposed) return Promise.resolve(state())
    if (running) return running
    running = evaluate().catch(() => { if (!disposed) update('failed', 'unexpected-error') })
      .finally(() => { running = null })
    return running.then(state)
  }

  return {
    tick,
    snapshot: state,
    observeSession(value) {
      if (disposed || typeof value !== 'string' || !SESSION_ID.test(value)) return false
      if (sessionId === value) return true
      sessionId = value
      if (started) void tick()
      return true
    },
    start() {
      if (disposed || started) return
      started = true
      void tick()
      timer = timers.setInterval(() => { void tick() }, settings.pollMs)
      timer?.unref?.()
    },
    dispose() {
      if (disposed) return
      disposed = true
      if (timer !== null) timers.clearInterval(timer)
      timer = null
    },
  }
}
