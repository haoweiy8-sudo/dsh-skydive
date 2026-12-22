import { test } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { createBridge, resolveConfig } from '../src/bridge.js'
import { selectRoute, upstreamBody } from '../src/routes.js'

const TOKEN = 'test-token-0123456789abcdefghijklmnopqrstuvwxyz'
const KEY = 'sk-test-only-not-a-real-key'
const messages = [{ role: 'user', content: 'go' }]
const json = { Authorization: `Bearer ${TOKEN}`, 'Content-Type': 'application/json' }

/** A stand-in for any OpenAI-compatible service. */
async function upstream(t, reply) {
  const seen = []
  const server = http.createServer((req, res) => {
    let raw = ''
    req.on('data', chunk => { raw += chunk })
    req.on('end', () => {
      seen.push({ url: req.url, auth: req.headers.authorization, body: raw && JSON.parse(raw) })
      reply(res, seen.at(-1))
    })
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => { server.closeAllConnections(); server.close() })
  return { seen, baseURL: `http://127.0.0.1:${server.address().port}/v1` }
}

async function start(t, { routes, env = {}, providers = [], models = {}, calls = [] } = {}) {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'bridge-routes-'))
  const llm = {
    resolveModelInfo: async (provider, model) => ({ provider, id: model, name: model.toUpperCase(), reasoning: { efforts: [{ id: 'low' }, { id: 'high' }] } }),
    listProviders: () => providers.map(id => ({ id })),
    listModels: async provider => { if (models[provider] instanceof Error) throw models[provider]; return models[provider] ?? [] },
    stream(options) {
      calls.push(options)
      return (async function* () { yield { type: 'text-delta', text: 'done "ok"' }; yield { type: 'finish', reason: { kind: 'stop' } } })()
    },
  }
  const config = { ...resolveConfig({ routes }), port: 0 }
  const bridge = createBridge({ config, dataDir, llm, saveImage: async () => ({}), token: TOKEN, env })
  const { port } = await bridge.start()
  t.after(async () => { await bridge.stop(); fs.rmSync(dataDir, { recursive: true, force: true }) })
  const chat = body => fetch(`http://127.0.0.1:${port}/v1/chat/completions`, { method: 'POST', headers: json, body: JSON.stringify(body) })
  const list = async () => (await (await fetch(`http://127.0.0.1:${port}/v1/models`, { headers: json })).json()).data
  const log = () => fs.readFileSync(path.join(dataDir, 'requests.jsonl'), 'utf8')
  return { chat, list, log, calls }
}

test('a DSH catalog model is chosen by provider/model and never replaced silently', async t => {
  const { chat, calls } = await start(t, { providers: ['claude', 'openrouter', 'openrouter/free'] })
  assert.equal((await chat({ model: 'claude/claude-opus-5-6', stream: true, messages })).status, 200)
  assert.deepEqual([calls[0].provider, calls[0].model], ['claude', 'claude-opus-5-6'])
  await (await chat({ model: 'openrouter/free/qwen/vl', messages })).text()
  assert.deepEqual([calls[1].provider, calls[1].model], ['openrouter/free', 'qwen/vl'])
  await (await chat({ messages })).text()
  assert.deepEqual([calls[2].provider, calls[2].model], ['deepseek-account', 'deepseek-flash'])
  const missing = await chat({ model: 'gone/model', messages })
  assert.equal(missing.status, 404)
  assert.equal((await missing.json()).error.code, 'model_not_found')
  assert.equal(calls.length, 3)
})

test('the list offers the default, direct and image-capable DSH models, and survives a broken provider', async t => {
  const { list } = await start(t, {
    routes: [{ id: 'ds', label: 'DeepSeek 直连', baseURL: 'https://api.deepseek.com', model: 'deepseek-flash', apiKeyEnv: 'NOPE', contextWindow: 1000000 }],
    providers: ['deepseek-account', 'claude', 'broken'],
    models: {
      'deepseek-account': [{ id: 'deepseek-flash', name: 'x', inputModalities: ['text', 'image'] }],
      claude: [{ id: 'opus', name: 'Opus', inputModalities: ['text', 'image'] }, { id: 'blind', name: 'Text only', inputModalities: ['text'] }],
      broken: new Error('offline'),
    },
  })
  const models = await list()
  assert.deepEqual(models.map(model => model.id), ['deepseek-flash', 'ds', 'claude/opus'])
  assert.deepEqual(models.map(model => model.ready), [true, false, true])
  assert.equal(models[1].label, 'DeepSeek 直连')
})

test('a direct DeepSeek route streams through with DeepSeek thinking controls and its key', async t => {
  const sse = 'data: {"choices":[{"delta":{"content":"click 1 2"}}]}\n\ndata: [DONE]\n\n'
  const { seen, baseURL } = await upstream(t, res => { res.writeHead(200, { 'content-type': 'text/event-stream' }); res.end(sse) })
  const { chat, log } = await start(t, { routes: [{ id: 'ds', baseURL, model: 'deepseek-flash', apiKeyEnv: 'DS_KEY', dialect: 'deepseek' }], env: { DS_KEY: KEY } })
  const res = await chat({ model: 'ds', stream: true, max_tokens: 768, messages, chat_template_kwargs: { enable_thinking: false } })
  assert.equal(await res.text(), sse)
  assert.equal(seen[0].url, '/v1/chat/completions')
  assert.equal(seen[0].auth, `Bearer ${KEY}`)
  assert.equal(seen[0].body.model, 'deepseek-flash')
  assert.deepEqual(seen[0].body.thinking, { type: 'disabled' })
  assert.equal('chat_template_kwargs' in seen[0].body, false)
  assert.equal(log().includes(KEY), false)
})

test('dialects translate effort and output limits', () => {
  const body = { model: 'x', max_tokens: 9, temperature: 0.1, chat_template_kwargs: { enable_thinking: true } }
  assert.deepEqual(upstreamBody(body, { model: 'm', dialect: 'deepseek' }, 'low'), { model: 'm', max_tokens: 9, temperature: 0.1, thinking: { type: 'enabled' }, reasoning_effort: 'low' })
  assert.deepEqual(upstreamBody(body, { model: 'm', dialect: 'openai', reasoning: false }, 'low'), { model: 'm', max_tokens: 9, temperature: 0.1 })
  assert.deepEqual(upstreamBody(body, { model: 'm', dialect: 'openai', reasoning: true }, 'off'), { model: 'm', reasoning_effort: 'none', max_completion_tokens: 9 })
})

test('a non-stream JSON verdict is cleaned; failures and a missing key are explicit and never show the key', async t => {
  let status = 200
  const { seen, baseURL } = await upstream(t, res => {
    res.writeHead(status, { 'content-type': 'application/json' })
    res.end(status === 200 ? JSON.stringify({ choices: [{ message: { content: '```json\n{"task_completed":true}\n```' } }] }) : `bad key ${KEY}`)
  })
  const routes = [{ id: 'a', baseURL, model: 'm', apiKeyEnv: 'K' }, { id: 'b', baseURL, model: 'm', apiKeyEnv: 'UNSET' }]
  const { chat, log } = await start(t, { routes, env: { K: KEY } })
  const good = await (await chat({ model: 'a', messages, response_format: { type: 'json_object' } })).json()
  assert.equal(good.choices[0].message.content, '{"task_completed":true}')
  for (const [code, mapped] of [[401, 502], [429, 429], [400, 400]]) {
    status = code
    const res = await chat({ model: 'a', messages })
    assert.equal(res.status, mapped)
    assert.equal((await res.text()).includes(KEY), false)
  }
  const before = seen.length
  const res = await chat({ model: 'b', messages })
  assert.equal(res.status, 503)
  assert.match((await res.json()).error.message, /UNSET/)
  assert.equal(seen.length, before)
  assert.equal(log().includes(KEY), false)
})

test('a redirect is refused, and an unreachable server is reported', async t => {
  const { seen, baseURL } = await upstream(t, res => { res.writeHead(302, { location: '/elsewhere' }); res.end() })
  const { chat } = await start(t, { routes: [{ id: 'r', baseURL, model: 'm' }, { id: 'dead', baseURL: 'http://127.0.0.1:9/v1', model: 'm' }] })
  assert.equal((await chat({ model: 'r', messages })).status, 502)
  assert.equal(seen.length, 1)
  assert.equal((await chat({ model: 'dead', messages })).status, 502)
})

test('unsafe or ambiguous route settings are rejected at load', () => {
  const base = { id: 'x', baseURL: 'https://api.example.com/v1', model: 'm' }
  const bad = (change, pattern) => assert.throws(() => resolveConfig({ routes: [{ ...base, ...change }] }), pattern)
  bad({ baseURL: 'http://api.example.com/v1' }, /https/)
  bad({ baseURL: 'https://user:pw@api.example.com' }, /credentials/)
  bad({ apiKey: KEY }, /environment variable/)
  bad({ apiKeyEnv: 'sk-abc' }, /variable name/)
  bad({ id: 'deepseek-flash' }, /duplicate/)
  bad({ dialect: 'other' }, /dialect/)
  assert.throws(() => resolveConfig({ routes: [base, base] }), /duplicate/)
  const [route] = resolveConfig({ routes: [{ ...base, baseURL: 'https://api.deepseek.com/' }] }).routes
  assert.deepEqual([route.dialect, route.baseURL], ['deepseek', 'https://api.deepseek.com'])
  assert.equal(selectRoute('x', resolveConfig({ routes: [base] }), []).kind, 'openai')
})
