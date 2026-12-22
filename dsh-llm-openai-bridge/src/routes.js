/**
 * Model routes for the bridge.
 *
 * `dsh` routes call a model that DSH already serves. `openai` routes call an
 * OpenAI-compatible endpoint directly. Models are configuration, never code.
 */
const LOOPBACK = new Set(['127.0.0.1', '[::1]', 'localhost'])
const ROUTE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$/
const ENV_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,99}$/
const DIALECTS = new Set(['deepseek', 'openai'])
const FIELDS = new Set(['id', 'label', 'baseURL', 'model', 'apiKeyEnv', 'dialect', 'contextWindow', 'reasoning'])

const fail = message => { throw new TypeError(`llm-openai-bridge: ${message}`) }

/** Validate one directly connected OpenAI-compatible model. */
function resolveRoute(raw, index) {
  const where = `config.routes[${index}]`
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) fail(`${where} must be an object`)
  // A key pasted into configuration would end up in backups; only its variable name belongs here.
  for (const key of Object.keys(raw)) if (!FIELDS.has(key)) fail(`${where}.${key} is not supported (API keys belong in the environment variable named by apiKeyEnv)`)
  if (typeof raw.id !== 'string' || !ROUTE_ID.test(raw.id)) fail(`${where}.id is invalid`)
  if (typeof raw.model !== 'string' || !raw.model.trim()) fail(`${where}.model is required`)
  let url
  try { url = new URL(raw.baseURL) } catch { fail(`${where}.baseURL is not a URL`) }
  if (url.username || url.password || url.search || url.hash) fail(`${where}.baseURL must not carry credentials or a query`)
  if (url.protocol !== 'https:' && !(url.protocol === 'http:' && LOOPBACK.has(url.hostname))) fail(`${where}.baseURL must use https unless it is a local server`)
  if (raw.apiKeyEnv !== undefined && (typeof raw.apiKeyEnv !== 'string' || !ENV_NAME.test(raw.apiKeyEnv))) fail(`${where}.apiKeyEnv must be an environment variable name`)
  const dialect = raw.dialect ?? (url.hostname === 'api.deepseek.com' ? 'deepseek' : 'openai')
  if (!DIALECTS.has(dialect)) fail(`${where}.dialect must be deepseek or openai`)
  if (raw.contextWindow !== undefined && (!Number.isInteger(raw.contextWindow) || raw.contextWindow < 1)) fail(`${where}.contextWindow must be a positive integer`)
  if (raw.reasoning !== undefined && typeof raw.reasoning !== 'boolean') fail(`${where}.reasoning must be a boolean`)
  return Object.freeze({
    kind: 'openai', id: raw.id, label: typeof raw.label === 'string' && raw.label.trim() ? raw.label.trim() : raw.id,
    baseURL: url.href.replace(/\/+$/, ''), model: raw.model, apiKeyEnv: raw.apiKeyEnv, dialect,
    contextWindow: raw.contextWindow, reasoning: raw.reasoning ?? dialect === 'deepseek',
  })
}

/** Validate the configured direct routes and reject ambiguous ids. */
export function resolveRoutes(raw, defaultId) {
  if (raw === undefined) return Object.freeze([])
  if (!Array.isArray(raw)) fail('config.routes must be a list')
  const routes = raw.map(resolveRoute)
  const seen = new Set([defaultId])
  for (const { id } of routes) {
    if (seen.has(id)) fail(`duplicate model id ${id}`)
    seen.add(id)
  }
  return Object.freeze(routes)
}

/** Find the route for a requested model id; undefined when nothing serves it. */
export function selectRoute(requested, config, providers) {
  const fallback = { kind: 'dsh', id: config.model, provider: config.provider, model: config.model }
  if (requested === undefined || requested === null || requested === '' || requested === config.model) return fallback
  if (typeof requested !== 'string') return undefined
  const direct = config.routes.find(route => route.id === requested)
  if (direct) return direct
  // Model ids may contain slashes themselves, so match the longest registered provider prefix.
  const provider = providers.filter(id => requested.startsWith(`${id}/`) && requested.length > id.length + 1).sort((a, b) => b.length - a.length)[0]
  return provider === undefined ? undefined : { kind: 'dsh', id: requested, provider, model: requested.slice(provider.length + 1) }
}

/** Translate the client's request into what the upstream dialect understands. */
export function upstreamBody(body, route, effort) {
  const { chat_template_kwargs: _kwargs, enable_thinking: _enable, thinking: _thinking, reasoning_effort: _effort, model: _model, ...rest } = body
  const out = { ...rest, model: route.model }
  if (route.dialect === 'deepseek') {
    out.thinking = { type: effort === 'off' ? 'disabled' : 'enabled' }
    if (effort !== 'off') out.reasoning_effort = effort
    return out
  }
  if (route.reasoning) {
    // Reasoning models take max_completion_tokens and refuse a custom temperature.
    out.reasoning_effort = effort === 'off' ? 'none' : effort === 'max' ? 'high' : effort
    delete out.temperature
    if (out.max_tokens !== undefined) {
      out.max_completion_tokens ??= out.max_tokens
      delete out.max_tokens
    }
  }
  return out
}
