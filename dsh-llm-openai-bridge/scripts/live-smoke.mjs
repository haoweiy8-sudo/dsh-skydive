// Live smoke test against the running bridge. Never prints the token.
// Usage: node scripts/live-smoke.mjs [baseUrl]
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const base = process.argv[2] || 'http://127.0.0.1:8791/v1'
const dataDir = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), '.local', 'share'), 'dsh-llm-openai-bridge')
const token = fs.readFileSync(path.join(dataDir, 'token'), 'utf8').trim()
const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', 'X-SkyDive-Session-Id': 'smoke' }

async function streamFast() {
  const started = Date.now()
  const res = await fetch(`${base}/chat/completions`, {
    method: 'POST', headers,
    body: JSON.stringify({
      model: 'deepseek-flash', stream: true, stream_options: { include_usage: true }, max_tokens: 64, temperature: 0.1,
      chat_template_kwargs: { enable_thinking: false, thinking_mode: 'chat' },
      messages: [{ role: 'system', content: 'You output one action per line.' }, { role: 'user', content: 'Output exactly: click(100, 200)' }],
    }),
  })
  let firstDelta = 0
  let text = ''
  let usage
  const decoder = new TextDecoder()
  let buffer = ''
  for await (const chunk of res.body) {
    buffer += decoder.decode(chunk, { stream: true })
    let cut
    while ((cut = buffer.indexOf('\n\n')) >= 0) {
      const event = buffer.slice(0, cut).replace(/^data: /, '')
      buffer = buffer.slice(cut + 2)
      if (event === '[DONE]') continue
      const data = JSON.parse(event)
      const delta = data.choices?.[0]?.delta?.content
      if (delta) {
        if (!firstDelta) firstDelta = Date.now() - started
        text += delta
      }
      if (data.usage) usage = data.usage
      if (data.error) throw new Error(`stream error: ${data.error.message}`)
    }
  }
  return { status: res.status, firstDeltaMs: firstDelta, totalMs: Date.now() - started, text, usage }
}

async function reflect() {
  const started = Date.now()
  const res = await fetch(`${base}/chat/completions`, {
    method: 'POST', headers,
    body: JSON.stringify({
      model: 'deepseek-flash', stream: false, max_tokens: 1024, temperature: 0.2, response_format: { type: 'json_object' },
      chat_template_kwargs: { enable_thinking: true, reasoning_effort: 'low', thinking_mode: 'thinking' },
      messages: [{ role: 'system', content: 'Judge task status.' }, { role: 'user', content: 'Goal: open Notepad. Observation: Notepad window is open and focused. Return keys task_completed, should_continue, next_action_plan.' }],
    }),
  })
  const data = await res.json()
  return { status: res.status, totalMs: Date.now() - started, content: data.choices?.[0]?.message?.content, reasoningChars: (data.choices?.[0]?.message?.reasoning_content || '').length, usage: data.usage }
}

async function prefill() {
  const started = Date.now()
  const res = await fetch(`${base}/chat/completions`, {
    method: 'POST', headers,
    body: JSON.stringify({ model: 'deepseek-flash', max_tokens: 1, messages: [{ role: 'user', content: '[PREFILL]' }] }),
  })
  return { status: res.status, totalMs: Date.now() - started }
}

const out = { stream: await streamFast(), reflect: await reflect(), prefill: await prefill() }
console.log(JSON.stringify(out, null, 2))
