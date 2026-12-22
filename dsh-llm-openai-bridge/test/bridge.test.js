import { test } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import {
  DEFAULTS, ImageCache, coerceJsonObject, convertMessages, createBridge, fitEffort, openAiUsage, requestedEffort,
} from '../src/bridge.js'

const TOKEN = 'test-token-0123456789abcdefghijklmnopqrstuvwxyz'
const PIXEL = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII='
const INFO = { provider: 'deepseek-account', id: 'deepseek-flash', name: 'DeepSeek Flash', context: { contextWindow: 1_000_000 }, reasoning: { efforts: [{ id: 'off' }, { id: 'low' }, { id: 'high' }, { id: 'max' }], defaultEffort: 'high' } }

function fakeSaver() {
  const saved = []
  const saveImage = async input => {
    saved.push(input)
    return { attachmentId: `sha256:${saved.length}`, mediaType: input.mediaType, bytes: input.data.byteLength, width: 1, height: 1 }
  }
  return { saved, saveImage }
}

async function startBridge(script) {
  const calls = []
  const { saved, saveImage } = fakeSaver()
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'bridge-test-'))
  const llm = {
    resolveModelInfo: async () => INFO,
    listProviders: () => [{ id: 'deepseek-account' }],
    stream(options) {
      calls.push(options)
      const chunks = typeof script === 'function' ? script(options) : script
      return (async function* () {
        for (const chunk of chunks) yield chunk
      })()
    },
  }
  const bridge = createBridge({ config: { ...DEFAULTS, port: 0 }, dataDir, llm, saveImage, token: TOKEN })
  const { port } = await bridge.start()
  return { bridge, port, calls, saved, dataDir }
}

const auth = { Authorization: `Bearer ${TOKEN}`, 'Content-Type': 'application/json' }

function rawRequest(port, { method = 'GET', pathname = '/v1/models', headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, method, path: pathname, headers }, res => {
      const chunks = []
      res.on('data', chunk => chunks.push(chunk))
      res.on('end', () => resolve({ status: res.statusCode, body: Buffer.concat(chunks).toString('utf8') }))
    })
    req.on('error', reject)
    if (body !== undefined) req.write(body)
    req.end()
  })
}

const OK_STREAM = [
  { type: 'block-start', index: 0, blockType: 'text' },
  { type: 'text-delta', index: 0, text: 'click(' },
  { type: 'text-delta', index: 0, text: '10, 20)' },
  { type: 'block-end', index: 0, block: { type: 'text', text: 'click(10, 20)' } },
  { type: 'usage', usage: { inputTokens: 100, cacheReadTokens: 900, outputTokens: 7 } },
  { type: 'finish', reason: { kind: 'stop' } },
]

test('effort mapping understands MiniSkydive fast and reflect payloads', () => {
  assert.equal(requestedEffort({ chat_template_kwargs: { enable_thinking: false, thinking_mode: 'chat' } }, 'high'), 'off')
  assert.equal(requestedEffort({ chat_template_kwargs: { enable_thinking: true, reasoning_effort: 'low', thinking_mode: 'thinking' } }, 'off'), 'low')
  assert.equal(requestedEffort({ reasoning_effort: 'medium' }, 'off'), 'high')
  assert.equal(requestedEffort({ thinking: { type: 'enabled' } }, 'off'), 'high')
  assert.equal(requestedEffort({}, 'off'), 'off')
  assert.equal(fitEffort('low', INFO), 'low')
  assert.equal(fitEffort('medium', { reasoning: { efforts: [{ id: 'off' }, { id: 'high' }] } }), 'high')
  // A client that asked for some thinking keeps thinking: 'high' is closer to 'low' than 'off' on the rank scale.
  assert.equal(fitEffort('low', { reasoning: { efforts: [{ id: 'off' }, { id: 'high' }] } }), 'high')
  assert.equal(fitEffort('none', { reasoning: { efforts: [{ id: 'off' }, { id: 'high' }] } }), 'off')
  assert.equal(fitEffort('off', { name: 'no-reasoning-model' }), undefined)
  assert.equal(fitEffort('low', undefined), 'low')
})

test('message conversion extracts system, merges turns and caches images', async () => {
  const { saved, saveImage } = fakeSaver()
  const images = new ImageCache(saveImage, 8)
  const messages = [
    { role: 'system', content: 'You are Skydive.' },
    { role: 'user', content: [{ type: 'text', text: 'goal' }, { type: 'image_url', image_url: { url: PIXEL } }] },
    { role: 'user', content: 'more' },
    { role: 'assistant', content: 'click(1,2)' },
    { role: 'system', content: 'late note' },
    { role: 'user', content: [{ type: 'image_url', image_url: { url: PIXEL } }] },
  ]
  const out = await convertMessages(messages, { images, provider: 'p', model: 'm' })
  assert.equal(out.system, 'You are Skydive.')
  assert.deepEqual(out.messages.map(message => message.role), ['user', 'assistant', 'user'])
  assert.equal(out.messages[0].content.length, 3)
  assert.equal(out.messages[1].source.kind, 'model')
  assert.match(out.messages[1].id, /^bridge-1-[0-9a-f]{16}$/)
  assert.equal(out.messages[2].content[0].text, '[system note]\nlate note')
  assert.equal(out.images, 2)
  assert.equal(out.freshImages, 1)
  assert.equal(saved.length, 1)
  assert.equal(saved[0].mediaType, 'image/png')
  const leadingAssistant = await convertMessages([{ role: 'assistant', content: 'hi' }], { images, provider: 'p', model: 'm' })
  assert.deepEqual(leadingAssistant.messages.map(message => message.role), ['user', 'assistant', 'user'])
  await assert.rejects(images.resolve('https://example.com/a.png'), /data: image URLs/)
})

test('json coercion strips fences and prose; usage maps cache fields', () => {
  assert.equal(coerceJsonObject('```json\n{"a":1}\n```'), '{"a":1}')
  assert.equal(coerceJsonObject('Sure: {"a": {"b": 2}} done'), '{"a": {"b": 2}}')
  assert.equal(coerceJsonObject('not json'), 'not json')
  const usage = openAiUsage({ inputTokens: 100, cacheReadTokens: 900, outputTokens: 7, reasoningTokens: 3 })
  assert.equal(usage.prompt_tokens, 1000)
  assert.equal(usage.prompt_tokens_details.cached_tokens, 900)
  assert.equal(usage.total_tokens, 1007)
  assert.equal(usage.completion_tokens_details.reasoning_tokens, 3)
})

test('security: token, origin and host header are enforced', async () => {
  const { bridge, port } = await startBridge(OK_STREAM)
  try {
    assert.equal((await rawRequest(port)).status, 401)
    assert.equal((await rawRequest(port, { headers: { ...auth, Origin: 'http://evil.example' } })).status, 403)
    assert.equal((await rawRequest(port, { headers: { ...auth, Host: 'evil.example:80' } })).status, 403)
    assert.equal((await rawRequest(port, { headers: { Authorization: 'Bearer wrong' } })).status, 401)
    const models = await rawRequest(port, { headers: auth })
    assert.equal(models.status, 200)
    assert.equal(JSON.parse(models.body).data[0].max_model_len, 1_000_000)
    const health = await rawRequest(port, { pathname: '/health' })
    assert.equal(health.status, 200)
    assert.equal((await rawRequest(port, { pathname: '/_dedup_health', headers: auth })).status, 404)
  } finally {
    await bridge.stop()
  }
})

test('streaming chat completion produces OpenAI SSE with usage', async () => {
  const { bridge, port, calls } = await startBridge(OK_STREAM)
  try {
    const body = JSON.stringify({
      model: 'deepseek-flash', stream: true, stream_options: { include_usage: true }, max_tokens: 768, temperature: 0.1,
      chat_template_kwargs: { enable_thinking: false, thinking_mode: 'chat' },
      messages: [{ role: 'system', content: 'sys' }, { role: 'user', content: [{ type: 'text', text: 'go' }, { type: 'image_url', image_url: { url: PIXEL } }] }],
    })
    const res = await rawRequest(port, { method: 'POST', pathname: '/v1/chat/completions', headers: auth, body })
    assert.equal(res.status, 200)
    const events = res.body.split('\n\n').filter(Boolean).map(line => line.replace(/^data: /, ''))
    assert.equal(events.at(-1), '[DONE]')
    const parsed = events.slice(0, -1).map(event => JSON.parse(event))
    assert.equal(parsed[0].choices[0].delta.role, 'assistant')
    assert.equal(parsed.map(event => event.choices[0]?.delta?.content ?? '').join(''), 'click(10, 20)')
    assert.equal(parsed.at(-2).choices[0].finish_reason, 'stop')
    assert.equal(parsed.at(-1).usage.prompt_tokens, 1000)
    assert.equal(calls.length, 1)
    assert.equal(calls[0].provider, 'deepseek-account')
    assert.equal(calls[0].model, 'deepseek-flash')
    assert.equal(calls[0].reasoningEffort, 'off')
    assert.equal(calls[0].maxTokens, 768)
    assert.equal(calls[0].temperature, 0.1)
    assert.equal(calls[0].system, 'sys')
    assert.equal(calls[0].messages[0].content[1].type, 'image')
  } finally {
    await bridge.stop()
  }
})

test('non-stream json_object reply is coerced and carries reasoning', async () => {
  const script = [
    { type: 'reasoning-delta', index: 0, text: 'thinking...' },
    { type: 'text-delta', index: 1, text: '```json\n{"task_completed": true}\n```' },
    { type: 'finish', reason: { kind: 'stop' } },
  ]
  const { bridge, port, calls } = await startBridge(script)
  try {
    const body = JSON.stringify({
      model: 'deepseek-flash', stream: false, max_tokens: 6144, response_format: { type: 'json_object' },
      chat_template_kwargs: { enable_thinking: true, reasoning_effort: 'low', thinking_mode: 'thinking' },
      messages: [{ role: 'user', content: 'reflect' }],
    })
    const res = await rawRequest(port, { method: 'POST', pathname: '/v1/chat/completions', headers: auth, body })
    assert.equal(res.status, 200)
    const data = JSON.parse(res.body)
    assert.equal(data.choices[0].message.content, '{"task_completed": true}')
    assert.equal(data.choices[0].message.reasoning_content, 'thinking...')
    assert.equal(calls[0].reasoningEffort, 'low')
    assert.match(calls[0].messages.at(-1).content.at(-1).text, /valid JSON object/)
  } finally {
    await bridge.stop()
  }
})

test('prefill requests are answered locally and upstream failures map to HTTP errors', async () => {
  const failing = [{ type: 'finish', reason: { kind: 'error', failure: { code: 'RATE_LIMITED', status: 429, message: 'slow down' } } }]
  const { bridge, port, calls } = await startBridge(failing)
  try {
    const prefill = await rawRequest(port, { method: 'POST', pathname: '/v1/chat/completions', headers: auth, body: JSON.stringify({ model: 'deepseek-flash', max_tokens: 1, messages: [{ role: 'user', content: '[PREFILL]' }] }) })
    assert.equal(prefill.status, 200)
    assert.equal(calls.length, 0)
    const res = await rawRequest(port, { method: 'POST', pathname: '/v1/chat/completions', headers: auth, body: JSON.stringify({ model: 'deepseek-flash', stream: true, messages: [{ role: 'user', content: 'x' }] }) })
    assert.equal(res.status, 429)
    assert.match(JSON.parse(res.body).error.message, /slow down/)
    const bad = await rawRequest(port, { method: 'POST', pathname: '/v1/chat/completions', headers: auth, body: '{not json' })
    assert.equal(bad.status, 400)
  } finally {
    await bridge.stop()
  }
})

test('mid-stream failure is reported as an SSE error event', async () => {
  const script = [
    { type: 'text-delta', index: 0, text: 'partial' },
    { type: 'finish', reason: { kind: 'error', failure: { code: 'NETWORK', message: 'reset' } } },
  ]
  const { bridge, port } = await startBridge(script)
  try {
    const res = await rawRequest(port, { method: 'POST', pathname: '/v1/chat/completions', headers: auth, body: JSON.stringify({ model: 'deepseek-flash', stream: true, messages: [{ role: 'user', content: 'x' }] }) })
    assert.equal(res.status, 200)
    assert.match(res.body, /"error":\{"message":"upstream NETWORK: reset"/)
    assert.match(res.body, /data: \[DONE\]\n\n$/)
  } finally {
    await bridge.stop()
  }
})
