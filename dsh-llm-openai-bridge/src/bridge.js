/**
 * Loopback OpenAI-compatible Chat Completions bridge onto the DSH model runtime.
 *
 * It lets local tools that speak the OpenAI wire format (for example
 * MiniSkydive) use a model route that DSH already holds, such as the
 * DeepSeek account login, without copying any credential out of DSH.
 * Only loopback clients that present the bridge's own random bearer token
 * are served; requests carrying a browser Origin are refused.
 */
import http from 'node:http'
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { resolveRoutes, selectRoute, upstreamBody } from './routes.js'

export const DEFAULTS = Object.freeze({
  host: '127.0.0.1',
  port: 8791,
  provider: 'deepseek-account',
  model: 'deepseek-flash',
  /** Effort used when the client states no thinking preference. */
  defaultEffort: 'off',
  maxBodyBytes: 96 * 1024 * 1024,
  imageCacheSize: 2048,
  maxConcurrent: 3,
  /** Answer `max_tokens: 1` cache-warming requests locally instead of spending a model call. */
  stubPrefill: true,
  /** Directly connected OpenAI-compatible models; see routes.js. */
  routes: Object.freeze([]),
})

const UPSTREAM_TIMEOUT_MS = 180_000

const LOOPBACK_HOSTS = new Set(['127.0.0.1', '::1', 'localhost'])
const IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif'])
const EFFORT_RANK = ['off', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']
const EFFORT_ALIASES = Object.freeze({
  none: 'off', off: 'off', disabled: 'off', minimal: 'low', low: 'low',
  medium: 'high', high: 'high', xhigh: 'max', max: 'max',
})
const JSON_INSTRUCTION = '[Output format] Reply with exactly one valid JSON object and nothing else: no markdown fences, no prose.'
const LOG_ROTATE_BYTES = 5 * 1024 * 1024

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value)

/** Client-visible failure with an HTTP status and an OpenAI error type. */
export class HttpError extends Error {
  constructor(status, message, type = 'invalid_request_error', code = undefined) {
    super(message)
    this.status = status
    this.type = type
    this.code = code
  }
}

/**
 * Merge user configuration over the defaults and validate it.
 * @param {Record<string, unknown>} raw - plugin configuration.
 * @returns {Readonly<typeof DEFAULTS>} validated configuration.
 */
export function resolveConfig(raw = {}) {
  const cfg = { ...DEFAULTS }
  for (const key of Object.keys(DEFAULTS)) {
    const value = raw?.[key]
    if (value === undefined) continue
    if (typeof value !== typeof DEFAULTS[key]) {
      throw new TypeError(`llm-openai-bridge: config.${key} must be a ${typeof DEFAULTS[key]}`)
    }
    cfg[key] = value
  }
  cfg.routes = resolveRoutes(raw?.routes, cfg.model)
  if (!LOOPBACK_HOSTS.has(cfg.host)) throw new TypeError('llm-openai-bridge: host must be a loopback address')
  if (!Number.isInteger(cfg.port) || cfg.port < 1 || cfg.port > 65535) throw new TypeError('llm-openai-bridge: invalid port')
  if (!Number.isInteger(cfg.maxConcurrent) || cfg.maxConcurrent < 1) throw new TypeError('llm-openai-bridge: invalid maxConcurrent')
  return Object.freeze(cfg)
}

/**
 * Read the bridge bearer token, creating a random one on first use.
 * @param {string} file - token file path inside the user's local app data.
 * @returns {string} the token.
 */
export function loadOrCreateToken(file) {
  try {
    const existing = fs.readFileSync(file, 'utf8').trim()
    if (/^[A-Za-z0-9_-]{32,}$/.test(existing)) return existing
  } catch (error) {
    if (error?.code !== 'ENOENT') throw error
  }
  const token = randomBytes(32).toString('base64url')
  fs.mkdirSync(path.dirname(file), { recursive: true })
  fs.writeFileSync(file, `${token}\n`, { encoding: 'utf8', mode: 0o600 })
  return token
}

/**
 * Map the client's thinking controls onto a provider-neutral effort id.
 * Understands OpenAI `reasoning_effort`, vLLM/SGLang `chat_template_kwargs`
 * (`enable_thinking`, `thinking_mode`, `reasoning_effort`) and DeepSeek `thinking`.
 * @param {Record<string, any>} body - chat completion request.
 * @param {string} fallback - effort when the client states nothing.
 * @returns {string} requested effort id.
 */
export function requestedEffort(body, fallback) {
  const kwargs = isObject(body.chat_template_kwargs) ? body.chat_template_kwargs : {}
  const thinking = isObject(body.thinking) ? body.thinking : {}
  let enabled
  if (typeof kwargs.enable_thinking === 'boolean') enabled = kwargs.enable_thinking
  else if (typeof body.enable_thinking === 'boolean') enabled = body.enable_thinking
  else if (thinking.type === 'disabled') enabled = false
  else if (thinking.type === 'enabled') enabled = true
  else if (kwargs.thinking_mode === 'chat') enabled = false
  else if (kwargs.thinking_mode === 'thinking') enabled = true
  if (enabled === false) return 'off'
  const raw = typeof body.reasoning_effort === 'string'
    ? body.reasoning_effort
    : typeof kwargs.reasoning_effort === 'string' ? kwargs.reasoning_effort : undefined
  const mapped = raw === undefined ? undefined : EFFORT_ALIASES[raw.trim().toLowerCase()]
  if (mapped !== undefined) return enabled === true && mapped === 'off' ? 'low' : mapped
  if (enabled === true) return 'high'
  return fallback
}

/**
 * Choose the supported effort closest to the requested one.
 * @param {string} effort - requested effort id.
 * @param {any} info - resolved model info, possibly undefined.
 * @returns {string | undefined} effort to send, or undefined when the model has no effort control.
 */
export function fitEffort(effort, info) {
  const efforts = Array.isArray(info?.reasoning?.efforts) ? info.reasoning.efforts.map(entry => entry?.id).filter(Boolean) : undefined
  if (efforts === undefined) return info === undefined ? effort : undefined
  if (efforts.length === 0) return undefined
  if (efforts.includes(effort)) return effort
  const rank = id => {
    const index = EFFORT_RANK.indexOf(id)
    return index < 0 ? EFFORT_RANK.indexOf('high') : index
  }
  const wanted = rank(effort)
  return [...efforts].sort((a, b) => (Math.abs(rank(a) - wanted) - Math.abs(rank(b) - wanted)) || (rank(a) - rank(b)))[0]
}

/** Concatenate the textual parts of an OpenAI message content value. */
export function textOf(content) {
  if (typeof content === 'string') return content
  if (content === null || content === undefined) return ''
  if (!Array.isArray(content)) throw new HttpError(400, 'message content must be a string or an array of parts')
  return content.map(part => {
    if (typeof part === 'string') return part
    if (isObject(part) && typeof part.text === 'string' && ['text', 'input_text', 'output_text'].includes(part.type)) return part.text
    return ''
  }).filter(Boolean).join('\n')
}

/** Content-addressed cache from data URLs to stored DSH image attachments. */
export class ImageCache {
  /**
   * @param {(input: {data: Uint8Array, mediaType: string, name?: string}) => Promise<any>} saveImage - attachment writer.
   * @param {number} limit - maximum cached references.
   */
  constructor(saveImage, limit) {
    this.saveImage = saveImage
    this.limit = limit
    this.refs = new Map()
    this.pending = new Map()
    this.hits = 0
    this.misses = 0
  }

  /**
   * Resolve one image URL to an attachment reference, storing it on first sight.
   * @param {string} url - `data:image/...;base64,...` URL.
   * @returns {Promise<{ref: any, fresh: boolean}>} the reference and whether it was newly stored.
   */
  async resolve(url) {
    if (typeof url !== 'string' || !url.startsWith('data:')) {
      throw new HttpError(400, 'only base64 data: image URLs are supported by the bridge')
    }
    const comma = url.indexOf(',')
    const header = comma < 0 ? '' : url.slice(5, comma).toLowerCase()
    if (!header.endsWith(';base64')) throw new HttpError(400, 'image data URL must be base64 encoded')
    let mediaType = header.slice(0, -';base64'.length)
    if (mediaType === 'image/jpg') mediaType = 'image/jpeg'
    if (!IMAGE_TYPES.has(mediaType)) throw new HttpError(400, `unsupported image media type ${mediaType || '(none)'}`)
    const key = createHash('sha256').update(url).digest('hex')
    const cached = this.refs.get(key)
    if (cached !== undefined) {
      this.refs.delete(key)
      this.refs.set(key, cached)
      this.hits += 1
      return { ref: cached, fresh: false }
    }
    let pending = this.pending.get(key)
    if (pending === undefined) {
      pending = (async () => {
        const data = Buffer.from(url.slice(comma + 1), 'base64')
        if (data.length === 0) throw new HttpError(400, 'image data URL is empty')
        try {
          return await this.saveImage({
            data: new Uint8Array(data.buffer, data.byteOffset, data.byteLength),
            mediaType,
            name: `bridge-${key.slice(0, 16)}`,
          })
        } catch (error) {
          throw new HttpError(400, `image rejected: ${error?.message ?? String(error)}`)
        }
      })()
      this.pending.set(key, pending)
      pending.then(() => this.pending.delete(key), () => this.pending.delete(key))
    }
    const ref = await pending
    this.refs.set(key, ref)
    while (this.refs.size > this.limit) this.refs.delete(this.refs.keys().next().value)
    this.misses += 1
    return { ref, fresh: true }
  }
}

/**
 * Convert OpenAI chat messages into a DSH system prompt plus request messages.
 * Leading system/developer messages form the system prompt; later ones and tool
 * results become user-side notes; consecutive same-role turns are merged.
 * @param {unknown} messages - OpenAI `messages`.
 * @param {{images: ImageCache, provider: string, model: string}} options - conversion context.
 * @returns {Promise<{system: string, messages: any[], images: number, freshImages: number}>} converted request.
 */
export async function convertMessages(messages, { images, provider, model }) {
  if (!Array.isArray(messages) || messages.length === 0) throw new HttpError(400, 'messages must be a non-empty array')
  const systemParts = []
  const turns = []
  let leading = true
  let imageCount = 0
  let freshImages = 0
  const push = (role, blocks) => {
    if (blocks.length === 0) return
    const last = turns.at(-1)
    if (last?.role === role) last.blocks.push(...blocks)
    else turns.push({ role, blocks: [...blocks] })
  }
  for (const [index, message] of messages.entries()) {
    if (!isObject(message)) throw new HttpError(400, `messages[${index}] must be an object`)
    const { role } = message
    if (role === 'system' || role === 'developer') {
      const text = textOf(message.content).trim()
      if (leading) {
        if (text) systemParts.push(text)
      } else if (text) {
        push('user', [{ type: 'text', text: `[${role} note]\n${text}` }])
      }
      continue
    }
    leading = false
    if (role === 'assistant') {
      const text = textOf(message.content)
      if (text.trim()) push('assistant', [{ type: 'text', text }])
      continue
    }
    if (role === 'tool' || role === 'function') {
      const label = typeof message.tool_call_id === 'string' ? ` ${message.tool_call_id}` : ''
      push('user', [{ type: 'text', text: `[tool result${label}]\n${textOf(message.content)}` }])
      continue
    }
    if (role !== 'user') throw new HttpError(400, `messages[${index}].role ${String(role)} is not supported`)
    const { content } = message
    if (typeof content === 'string' || content === null || content === undefined) {
      if (content) push('user', [{ type: 'text', text: content }])
      continue
    }
    if (!Array.isArray(content)) throw new HttpError(400, `messages[${index}].content must be a string or an array`)
    const blocks = []
    for (const part of content) {
      if (typeof part === 'string') {
        if (part) blocks.push({ type: 'text', text: part })
        continue
      }
      if (!isObject(part)) throw new HttpError(400, `messages[${index}] has an invalid content part`)
      if ((part.type === 'text' || part.type === 'input_text') && typeof part.text === 'string') {
        if (part.text) blocks.push({ type: 'text', text: part.text })
        continue
      }
      if (part.type === 'image_url' || part.type === 'input_image') {
        const url = typeof part.image_url === 'string' ? part.image_url : part.image_url?.url
        const { ref, fresh } = await images.resolve(url)
        imageCount += 1
        if (fresh) freshImages += 1
        blocks.push({ type: 'image', attachment: ref })
        continue
      }
      throw new HttpError(400, `unsupported content part type ${String(part.type)}`)
    }
    push('user', blocks)
  }
  if (turns.length === 0) throw new HttpError(400, 'messages contain no user or assistant content')
  if (turns[0].role !== 'user') turns.unshift({ role: 'user', blocks: [{ type: 'text', text: '(conversation start)' }] })
  if (turns.at(-1).role !== 'user') turns.push({ role: 'user', blocks: [{ type: 'text', text: '(continue)' }] })
  const out = turns.map((turn, index) => {
    if (turn.role === 'user') return { role: 'user', content: turn.blocks }
    const digest = createHash('sha1').update(turn.blocks.map(block => block.text).join('\n')).digest('hex').slice(0, 16)
    return { role: 'assistant', id: `bridge-${index}-${digest}`, content: turn.blocks, source: { kind: 'model', provider, model } }
  })
  return { system: systemParts.join('\n\n'), messages: out, images: imageCount, freshImages }
}

/** Strip markdown fences and surrounding prose from a JSON-object reply. */
export function coerceJsonObject(text) {
  const trimmed = text.trim()
  const unfenced = trimmed.replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '').trim()
  try {
    JSON.parse(unfenced)
    return unfenced
  } catch { /* try the outermost object below */ }
  const start = unfenced.indexOf('{')
  const end = unfenced.lastIndexOf('}')
  if (start >= 0 && end > start) {
    const candidate = unfenced.slice(start, end + 1)
    try {
      JSON.parse(candidate)
      return candidate
    } catch { /* fall through */ }
  }
  return trimmed
}

/** Convert DSH token usage into the OpenAI usage object (plus DeepSeek cache fields). */
export function openAiUsage(usage) {
  if (!isObject(usage)) return undefined
  const cached = usage.cacheReadTokens ?? 0
  const prompt = (usage.inputTokens ?? 0) + cached + (usage.cacheWriteTokens ?? 0)
  const completion = usage.outputTokens ?? 0
  return {
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: usage.totalTokens ?? prompt + completion,
    prompt_tokens_details: { cached_tokens: cached },
    prompt_cache_hit_tokens: cached,
    prompt_cache_miss_tokens: prompt - cached,
    ...usage.reasoningTokens === undefined ? {} : { completion_tokens_details: { reasoning_tokens: usage.reasoningTokens } },
  }
}

/** Map an upstream failure onto an HTTP status the client can act on. */
export function failureStatus(failure) {
  const code = String(failure?.code ?? '')
  if (code === 'ABORTED') return 499
  if (code === 'INVALID_REQUEST' || code === 'UNSUPPORTED_REASONING_EFFORT' || code === 'CONTEXT_LENGTH_EXCEEDED') return 400
  const status = failure?.status
  if (status === 429) return 429
  if (status === 400 || status === 413 || status === 422) return 400
  return 502
}

const FINISH_REASONS = Object.freeze({ 'stop': 'stop', 'max-tokens': 'length', 'tool-calls': 'tool_calls' })

class Semaphore {
  constructor(max) {
    this.max = max
    this.active = 0
    this.queue = []
  }

  acquire(signal) {
    if (this.active < this.max) {
      this.active += 1
      return Promise.resolve()
    }
    return new Promise((resolve, reject) => {
      const waiter = { resolve, reject }
      this.queue.push(waiter)
      signal?.addEventListener('abort', () => {
        const index = this.queue.indexOf(waiter)
        if (index >= 0) {
          this.queue.splice(index, 1)
          reject(new HttpError(499, 'client disconnected while queued', 'aborted'))
        }
      }, { once: true })
    })
  }

  release() {
    const next = this.queue.shift()
    if (next) next.resolve()
    else this.active -= 1
  }
}

function sendJson(res, status, body) {
  const data = JSON.stringify(body)
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': Buffer.byteLength(data), 'Cache-Control': 'no-store' })
  res.end(data)
}

function errorBody(error) {
  return { error: { message: error.message, type: error.type ?? 'server_error', code: error.code ?? null } }
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let size = 0
    req.on('data', chunk => {
      size += chunk.length
      if (size > limit) {
        reject(new HttpError(413, `request body exceeds ${limit} bytes`))
        req.destroy()
        return
      }
      chunks.push(chunk)
    })
    req.on('end', () => resolve(Buffer.concat(chunks)))
    req.on('error', reject)
  })
}

/**
 * Build the bridge server.
 * @param {object} deps - injected dependencies.
 * @param {Readonly<typeof DEFAULTS>} deps.config - validated configuration (port 0 allowed for tests).
 * @param {string} deps.dataDir - directory for the token, status and request log.
 * @param {{stream: Function, resolveModelInfo: Function, listProviders?: Function}} deps.llm - model runtime facade.
 * @param {Function} deps.saveImage - attachment writer.
 * @param {string} [deps.token] - fixed token (tests); otherwise read from or created in dataDir.
 * @param {Record<string, string | undefined>} [deps.env] - environment holding the keys of direct routes.
 * @param {typeof fetch} [deps.fetch] - HTTP client for direct routes.
 * @returns {{start: () => Promise<{host: string, port: number}>, stop: () => Promise<void>, stats: () => object}} bridge handle.
 */
export function createBridge({ config, dataDir, llm, saveImage, token: fixedToken, env = process.env, fetch: request = fetch }) {
  fs.mkdirSync(dataDir, { recursive: true })
  const token = fixedToken ?? loadOrCreateToken(path.join(dataDir, 'token'))
  const tokenBytes = Buffer.from(token)
  const statusFile = path.join(dataDir, 'status.json')
  const logFile = path.join(dataDir, 'requests.jsonl')
  const images = new ImageCache(saveImage, config.imageCacheSize)
  const semaphore = new Semaphore(config.maxConcurrent)
  const counters = { requests: 0, completed: 0, failed: 0, stubbed: 0 }
  let boundPort = config.port
  let allowedHosts = new Set()
  const infoPromises = new Map()

  const writeStatus = extra => {
    try {
      fs.writeFileSync(statusFile, JSON.stringify({
        pid: process.pid, host: config.host, port: boundPort, provider: config.provider, model: config.model,
        updatedAt: new Date().toISOString(), counters, imageCache: { size: images.refs.size, hits: images.hits, misses: images.misses }, ...extra,
      }, null, 2))
    } catch { /* status is best-effort diagnostics */ }
  }

  const log = entry => {
    try {
      try {
        if (fs.statSync(logFile).size > LOG_ROTATE_BYTES) fs.renameSync(logFile, `${logFile}.1`)
      } catch { /* no log yet */ }
      fs.appendFileSync(logFile, `${JSON.stringify({ ts: new Date().toISOString(), ...entry })}\n`)
    } catch { /* logging is best-effort */ }
  }

  const modelInfo = (provider = config.provider, model = config.model) => {
    const key = `${provider}/${model}`
    let promise = infoPromises.get(key)
    if (promise === undefined) {
      promise = Promise.resolve(llm.resolveModelInfo(provider, model)).catch(error => {
        infoPromises.delete(key)
        throw error
      })
      infoPromises.set(key, promise)
    }
    return promise
  }

  const providerIds = async () => typeof llm.listProviders !== 'function' ? []
    : (await llm.listProviders()).map(entry => entry?.id).filter(id => typeof id === 'string' && id)

  /** Image-capable models in the DSH catalog. One broken provider must not hide the others. */
  const catalog = async () => {
    if (typeof llm.listModels !== 'function') return []
    const lists = await Promise.all((await providerIds()).map(async provider => {
      try {
        return (await llm.listModels(provider)).filter(model => model.inputModalities?.includes('image'))
          .map(model => ({ provider, model: model.id, name: model.name }))
      } catch { return [] }
    }))
    return lists.flat()
  }

  const keyOf = route => route.apiKeyEnv === undefined ? undefined : env[route.apiKeyEnv]?.trim()
  const hasKey = route => route.apiKeyEnv === undefined || !!keyOf(route)

  const authorized = header => {
    if (typeof header !== 'string' || !header.startsWith('Bearer ')) return false
    const given = Buffer.from(header.slice(7).trim())
    return given.length === tokenBytes.length && timingSafeEqual(given, tokenBytes)
  }

  async function handleModels(res) {
    let info
    try {
      info = await modelInfo()
    } catch { /* models listing stays available without metadata */ }
    const contextWindow = info?.context?.contextWindow
    let models = []
    try {
      models = await catalog()
    } catch { /* the default and direct routes stay selectable */ }
    sendJson(res, 200, {
      object: 'list',
      data: [{
        id: config.model,
        object: 'model',
        created: 0,
        owned_by: `dsh:${config.provider}`,
        label: info?.name ?? config.model,
        ready: true,
        ...typeof contextWindow === 'number' ? { max_model_len: contextWindow } : {},
      }, ...config.routes.map(route => ({
        id: route.id, object: 'model', created: 0, owned_by: 'direct', label: route.label, ready: hasKey(route),
        ...route.contextWindow === undefined ? {} : { max_model_len: route.contextWindow },
      })), ...models.filter(entry => entry.provider !== config.provider || entry.model !== config.model).map(entry => ({
        id: `${entry.provider}/${entry.model}`, object: 'model', created: 0, owned_by: `dsh:${entry.provider}`, label: entry.name, ready: true,
      }))],
    })
  }

  /** Forward one request to a directly connected OpenAI-compatible model. */
  async function handleDirect(res, body, route, entry, started) {
    const key = keyOf(route)
    if (!hasKey(route)) throw new HttpError(503, `model ${route.id} needs the environment variable ${route.apiKeyEnv}`, 'missing_credential')
    const effort = requestedEffort(body, config.defaultEffort)
    Object.assign(entry, { effort, route: 'openai' })
    const safe = text => (key ? text.split(key).join('<key>') : text).slice(0, 300)
    const controller = new AbortController()
    const onClose = () => { if (!res.writableEnded) controller.abort(new Error('client disconnected')) }
    res.on('close', onClose)
    let acquired = false
    let ttftMs
    try {
      await semaphore.acquire(controller.signal)
      acquired = true
      // Never follow a redirect: it could carry the key and the screenshots to another host.
      const upstream = await request(`${route.baseURL}/chat/completions`, {
        method: 'POST', redirect: 'error', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(UPSTREAM_TIMEOUT_MS)]),
        headers: { 'Content-Type': 'application/json', ...key ? { Authorization: `Bearer ${key}` } : {} },
        body: JSON.stringify(upstreamBody(body, route, effort)),
      })
      if (!upstream.ok) {
        const detail = safe(await upstream.text())
        const status = failureStatus({ status: upstream.status })
        throw new HttpError(status, `upstream HTTP ${upstream.status}: ${detail}`, status === 429 ? 'rate_limit_error' : 'upstream_error')
      }
      if (body.stream === true) {
        res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8', 'Cache-Control': 'no-cache', 'Connection': 'keep-alive', 'X-Accel-Buffering': 'no' })
        for await (const chunk of upstream.body) {
          ttftMs ??= Math.round(performance.now() - started)
          if (!res.write(chunk)) await new Promise(resolve => { res.once('drain', resolve); res.once('close', resolve) })
        }
        res.end()
      } else {
        const data = await upstream.json()
        const message = data?.choices?.[0]?.message
        if (body.response_format && typeof message?.content === 'string') message.content = coerceJsonObject(message.content)
        sendJson(res, 200, data)
      }
      counters.completed += 1
      log({ ...entry, status: 200, ttftMs, totalMs: Math.round(performance.now() - started) })
    } catch (error) {
      counters.failed += 1
      if (controller.signal.aborted) {
        if (!res.writableEnded) res.end()
        return
      }
      throw error instanceof HttpError ? error : new HttpError(502, `model ${route.id} is unreachable: ${safe(String(error?.cause?.code ?? error?.message ?? error))}`, 'upstream_error')
    } finally {
      if (acquired) semaphore.release()
      res.off('close', onClose)
    }
  }

  async function handleChat(req, res, body) {
    const started = performance.now()
    const stream = body.stream === true
    const includeUsage = stream && body.stream_options?.include_usage === true
    const rawMax = body.max_completion_tokens ?? body.max_tokens
    const maxTokens = Number.isInteger(rawMax) && rawMax > 0 ? rawMax : undefined
    const id = `chatcmpl-${randomBytes(12).toString('hex')}`
    const created = Math.floor(Date.now() / 1000)
    const route = selectRoute(body.model, config, await providerIds())
    // Answering with a different model than the one asked for would hide a wrong setting.
    if (route === undefined) throw new HttpError(404, `model ${String(body.model).slice(0, 200)} is not configured`, 'invalid_request_error', 'model_not_found')
    const modelName = route.id
    const entry = { id, stream, requestedModel: typeof body.model === 'string' ? body.model.slice(0, 80) : undefined, maxTokens }
    counters.requests += 1

    if (config.stubPrefill && maxTokens === 1) {
      counters.stubbed += 1
      log({ ...entry, kind: 'prefill-stub', status: 200, totalMs: Math.round(performance.now() - started) })
      if (stream) {
        res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8', 'Cache-Control': 'no-cache' })
        res.write(`data: ${JSON.stringify({ id, object: 'chat.completion.chunk', created, model: modelName, choices: [{ index: 0, delta: { role: 'assistant', content: '' }, finish_reason: 'length' }] })}\n\n`)
        res.end('data: [DONE]\n\n')
      } else {
        sendJson(res, 200, { id, object: 'chat.completion', created, model: modelName, choices: [{ index: 0, message: { role: 'assistant', content: '' }, finish_reason: 'length' }], usage: openAiUsage({ inputTokens: 0, outputTokens: 0 }) })
      }
      return
    }

    if (route.kind === 'openai') {
      await handleDirect(res, body, route, entry, started)
      return
    }

    let info
    try {
      info = await modelInfo(route.provider, route.model)
    } catch (error) {
      throw new HttpError(502, `model route ${route.provider}/${route.model} is unavailable: ${error?.message ?? error}`, 'upstream_error')
    }
    const effort = fitEffort(requestedEffort(body, config.defaultEffort), info)
    const converted = await convertMessages(body.messages, { images, provider: route.provider, model: route.model })
    const wantsJson = body.response_format?.type === 'json_object' || body.response_format?.type === 'json_schema'
    if (wantsJson) converted.messages.at(-1).content.push({ type: 'text', text: JSON_INSTRUCTION })
    const stop = typeof body.stop === 'string' ? [body.stop] : Array.isArray(body.stop) ? body.stop.filter(item => typeof item === 'string' && item) : undefined
    Object.assign(entry, { effort, messages: converted.messages.length, images: converted.images, freshImages: converted.freshImages, json: wantsJson || undefined })

    const controller = new AbortController()
    const onClose = () => {
      if (!res.writableEnded) controller.abort(new Error('client disconnected'))
    }
    res.on('close', onClose)
    const options = {
      provider: route.provider,
      model: route.model,
      messages: converted.messages,
      ...converted.system ? { system: converted.system } : {},
      ...effort === undefined ? {} : { reasoningEffort: effort },
      ...maxTokens === undefined ? {} : { maxTokens },
      ...typeof body.temperature === 'number' ? { temperature: body.temperature } : {},
      ...stop && stop.length > 0 ? { stop } : {},
      signal: controller.signal,
    }

    let content = ''
    let reasoning = ''
    let usage
    let finish
    let ttftMs
    let sseOpen = false
    const sse = payload => res.write(`data: ${JSON.stringify(payload)}\n\n`)
    const chunk = (delta, finishReason = null) => ({ id, object: 'chat.completion.chunk', created, model: modelName, choices: [{ index: 0, delta, finish_reason: finishReason }] })
    const openSse = () => {
      if (sseOpen) return
      sseOpen = true
      res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8', 'Cache-Control': 'no-cache', 'Connection': 'keep-alive', 'X-Accel-Buffering': 'no' })
      sse(chunk({ role: 'assistant', content: '' }))
    }

    await semaphore.acquire(controller.signal)
    try {
      for await (const part of llm.stream(options)) {
        if (part.type === 'text-delta' || part.type === 'reasoning-delta') {
          ttftMs ??= Math.round(performance.now() - started)
          if (part.type === 'text-delta') content += part.text
          else reasoning += part.text
          if (stream) {
            openSse()
            sse(chunk(part.type === 'text-delta' ? { content: part.text } : { reasoning_content: part.text }))
          }
        } else if (part.type === 'usage') {
          usage = part.usage
        } else if (part.type === 'finish') {
          finish = part.reason
        }
      }
    } finally {
      semaphore.release()
      res.off('close', onClose)
    }

    const totalMs = Math.round(performance.now() - started)
    const kind = finish?.kind ?? 'error'
    const mappedUsage = openAiUsage(usage)
    const usageLog = usage === undefined ? undefined : { in: usage.inputTokens, cached: usage.cacheReadTokens, out: usage.outputTokens, reasoning: usage.reasoningTokens }
    if (kind === 'error' || kind === 'aborted') {
      const failure = finish?.failure ?? { message: 'model stream ended without a finish', code: 'NO_FINISH' }
      const status = failureStatus(failure)
      counters.failed += 1
      log({ ...entry, status, ttftMs, totalMs, finish: kind, error: { code: failure.code, status: failure.status, message: String(failure.message).slice(0, 300) }, usage: usageLog })
      if (status === 499 || res.destroyed) {
        if (!res.writableEnded) res.end()
        return
      }
      const error = new HttpError(status, `upstream ${failure.code}: ${failure.message}`, status === 429 ? 'rate_limit_error' : 'upstream_error', failure.code)
      if (sseOpen) {
        sse(errorBody(error))
        res.end('data: [DONE]\n\n')
      } else {
        sendJson(res, status, errorBody(error))
      }
      return
    }

    const finishReason = FINISH_REASONS[kind] ?? 'stop'
    counters.completed += 1
    log({ ...entry, status: 200, ttftMs, totalMs, finish: finishReason, contentChars: content.length, reasoningChars: reasoning.length, usage: usageLog })
    if (stream) {
      openSse()
      sse(chunk({}, finishReason))
      if (includeUsage && mappedUsage) sse({ id, object: 'chat.completion.chunk', created, model: modelName, choices: [], usage: mappedUsage })
      res.end('data: [DONE]\n\n')
      return
    }
    const message = { role: 'assistant', content: wantsJson ? coerceJsonObject(content) : content }
    if (reasoning) message.reasoning_content = reasoning
    sendJson(res, 200, {
      id, object: 'chat.completion', created, model: modelName,
      choices: [{ index: 0, message, finish_reason: finishReason }],
      ...mappedUsage ? { usage: mappedUsage } : {},
    })
  }

  async function handle(req, res) {
    try {
      req.socket.setNoDelay(true)
      const host = String(req.headers.host ?? '').toLowerCase()
      if (!allowedHosts.has(host)) throw new HttpError(403, 'host header is not an allowed loopback address', 'forbidden')
      if (req.headers.origin !== undefined) throw new HttpError(403, 'browser origins are not allowed', 'forbidden')
      const url = new URL(req.url ?? '/', 'http://bridge.local')
      if (req.method === 'GET' && url.pathname === '/health') {
        sendJson(res, 200, { ok: true, provider: config.provider, model: config.model })
        return
      }
      if (!authorized(req.headers.authorization)) throw new HttpError(401, 'missing or invalid bearer token', 'authentication_error')
      if (req.method === 'GET' && (url.pathname === '/v1/models' || url.pathname === '/models')) {
        await handleModels(res)
        return
      }
      if (req.method === 'POST' && (url.pathname === '/v1/chat/completions' || url.pathname === '/chat/completions')) {
        const raw = await readBody(req, config.maxBodyBytes)
        let body
        try {
          body = JSON.parse(raw.toString('utf8'))
        } catch {
          throw new HttpError(400, 'request body is not valid JSON')
        }
        if (!isObject(body)) throw new HttpError(400, 'request body must be a JSON object')
        if (Array.isArray(body.tools) && body.tools.length > 0) throw new HttpError(400, 'tool calling is not supported by this bridge')
        if (Number.isInteger(body.n) && body.n !== 1) throw new HttpError(400, 'only n=1 is supported')
        await handleChat(req, res, body)
        return
      }
      throw new HttpError(404, `no route for ${req.method} ${url.pathname}`, 'not_found')
    } catch (error) {
      const failure = error instanceof HttpError ? error : new HttpError(500, error?.message ?? String(error), 'server_error')
      if (failure.status >= 500 || failure.status === 400) log({ kind: 'error', status: failure.status, error: { message: failure.message.slice(0, 300) } })
      if (res.headersSent) {
        if (!res.writableEnded) {
          res.write(`data: ${JSON.stringify(errorBody(failure))}\n\n`)
          res.end('data: [DONE]\n\n')
        }
      } else if (!res.destroyed) {
        sendJson(res, failure.status, errorBody(failure))
      }
    }
  }

  const server = http.createServer((req, res) => { void handle(req, res) })
  server.requestTimeout = 0
  server.headersTimeout = 60_000
  server.keepAliveTimeout = 30_000

  return {
    async start() {
      await new Promise((resolve, reject) => {
        const onError = error => {
          writeStatus({ listening: false, error: `${error.code ?? ''} ${error.message}`.trim() })
          reject(error)
        }
        server.once('error', onError)
        server.listen(config.port, config.host, () => {
          server.off('error', onError)
          resolve()
        })
      })
      boundPort = server.address().port
      const hostLabel = config.host === '::1' ? '[::1]' : config.host
      allowedHosts = new Set([`${hostLabel}:${boundPort}`, `localhost:${boundPort}`, `127.0.0.1:${boundPort}`, `[::1]:${boundPort}`])
      writeStatus({ listening: true, startedAt: new Date().toISOString() })
      void (async () => {
        try {
          const info = await modelInfo()
          const providers = typeof llm.listProviders === 'function' ? (await llm.listProviders()).map(entry => entry?.id ?? entry?.name ?? entry?.provider).filter(Boolean) : undefined
          writeStatus({
            listening: true,
            model: config.model,
            modelInfo: { name: info?.name, contextWindow: info?.context?.contextWindow, efforts: info?.reasoning?.efforts?.map(entry => entry?.id), defaultEffort: info?.reasoning?.defaultEffort, modalities: info?.modalities, defaultMaxTokens: info?.defaultMaxTokens },
            providers,
          })
        } catch (error) {
          writeStatus({ listening: true, modelInfoError: String(error?.message ?? error).slice(0, 300) })
        }
      })()
      return { host: config.host, port: boundPort }
    },
    async stop() {
      if (!server.listening) return
      await new Promise(resolve => {
        server.close(() => resolve())
        server.closeAllConnections?.()
      })
      writeStatus({ listening: false, stoppedAt: new Date().toISOString() })
    },
    stats: () => ({ ...counters, imageCache: { size: images.refs.size, hits: images.hits, misses: images.misses } }),
  }
}
