import { test } from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter, once } from 'node:events'
import { PassThrough } from 'node:stream'
import { setTimeout as wait } from 'node:timers/promises'
import { createController } from '../controller.js'
import { routeFor, apply, spawnBar } from '../index.js'
import { spawn, spawnSync } from 'node:child_process'
import { join } from 'node:path'

test('the Host owns the actual Python process, not a venv forwarding launcher', {skip:process.platform !== 'win32'}, () => {
  // Probe only the interpreter; don't start Tk, a microphone or anything on the desktop.
  const result = spawnBar((executable, args, options) => {
    const probe = `import importlib.util as u,os,sys,json;print(json.dumps([os.getpid(),sys.prefix,all(u.find_spec(m) is not None for m in ('skydive_agent','sounddevice','sherpa_onnx','tkinter','onnxruntime'))]))`
    return spawnSync(executable,[...args.slice(0,-1),'-c',probe],{...options,timeout:5000,encoding:'utf8'})
  })
  assert.equal(result.status,0)
  const [pid,prefix,deps] = JSON.parse(result.stdout)
  assert.equal(pid,result.pid)
  assert.equal(prefix.toLowerCase(),join(process.env.LOCALAPPDATA,'Programs','MiniSkydive','.venv').toLowerCase())
  assert.ok(deps)
})

test('idle Host pipe allows native speech imports, split commands and EOF without a microphone',
  {skip:process.platform !== 'win32', timeout:18000}, async () => {
    // Reproduce the real parent/child pipe. A blocking read on Windows can stall the
    // native extension loader until a second command arrives. Never run Tk or voice.
    const probe = `
import os, sys, threading
from pathlib import Path
from queue import SimpleQueue
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parent))
from bar import read_commands
commands = SimpleQueue()
reader = os.fdopen(os.dup(0), 'rb', buffering=0)
threading.Thread(target=read_commands, args=(reader, commands), daemon=True).start()
assert commands.get(timeout=2) == 'listen'
def prepare():
    import numpy, sherpa_onnx, onnxruntime
    print('ready', flush=True)
worker = threading.Thread(target=prepare, daemon=True)
worker.start()
worker.join(8)
if worker.is_alive(): print('blocked', flush=True)
assert commands.get(timeout=2) == 'pause'
assert commands.get(timeout=2) == 'close'
print('closed', flush=True)`
    const proc = spawnBar((exe,args,opts) => spawn(exe,
      [...args.slice(0,-1), '-c', probe, args.at(-1)], {...opts,timeout:14000}))
    let output = ''
    proc.stdout.on('data', chunk => {
      output += chunk.toString()
      if (/ready|blocked/.test(output) && !proc.stdin.writableEnded) proc.stdin.end('pause\n')
    })
    const exit = once(proc, 'close')
    proc.stdin.write('lis')
    await wait(100)
    proc.stdin.write('ten\n')
    const [code] = await exit
    assert.deepEqual(output.trim().split(/\s+/), ['ready','closed'])
    assert.equal(code, 0)
  })

function fixture(options = {}) {
  const children = []
  function spawnBar() {
    const child = Object.assign(new EventEmitter(), {
      stdin: new PassThrough(), stdout: new PassThrough(), commands: [],
      report(state, error = null) { this.stdout.write(JSON.stringify({state, error}) + '\n') },
      exit(code = 0) { this.emit('exit', code); this.emit('close', code) },
      kill() { this.killed = true; this.exit(null) },
    })
    child.stdin.on('data', chunk => child.commands.push(chunk.toString().trim()))
    children.push(child)
    return child
  }
  const controller = createController({spawnBar, ...options})
  const status = () => controller.dispatch('status')
  const send = async op => controller.dispatch(op, (await status()).revision)
  return {children, ...controller, status, send}
}

test('closed mic is inert; concurrent opens cannot launch twice or record', async () => {
  const f = fixture()
  const initial = await f.send('listen')
  assert.equal(f.children.length, 0)
  await Promise.all([f.dispatch('open', initial.revision), f.dispatch('open', initial.revision)])
  assert.equal(f.children.length, 1)
  const [bar] = f.children
  assert.equal((await f.send('listen')).state, 'opening')
  bar.report('paused')
  assert.equal((await f.status()).state, 'paused')
  assert.deepEqual(bar.commands, [])
  bar.exit()
  assert.equal((await f.status()).state, 'closed')
})

test('listen is idempotent and a delayed listen cannot undo a pause', async () => {
  const f = fixture()
  await f.send('open')
  const [bar] = f.children
  bar.report('paused')
  const {revision} = await f.status()
  assert.equal((await f.dispatch('listen', revision)).state, 'starting')
  await f.send('listen')
  bar.report('listening')
  bar.report('working')
  assert.equal((await f.status()).state, 'working')
  await f.send('pause')
  bar.report('listening')
  assert.equal((await f.status()).state, 'stopping')
  bar.report('paused')
  await f.dispatch('listen', revision)
  assert.deepEqual(bar.commands, ['listen', 'pause'])
  bar.exit()
})

test('close during start wins over late reports; dispose waits for exit', async () => {
  const f = fixture()
  await f.send('open')
  const [bar] = f.children
  const closed = await f.send('close')
  assert.equal(closed.state, 'stopping')
  bar.report('paused')
  await f.send('close')
  assert.equal((await f.status()).state, 'stopping')
  const cleanup = f.dispose()
  assert.deepEqual(bar.commands, ['close'])
  bar.exit()
  await cleanup
  await f.send('open')
  assert.equal(f.children.length, 1)
  assert.equal((await f.status()).state, 'closed')
})

test('startup and stop watchdogs terminate only the owned process', async () => {
  const f = fixture({startMs:10, stopMs:15})
  await f.send('open')
  await wait(60)
  assert.equal(f.children[0].killed, true)
  assert.equal((await f.status()).state, 'closed')
  assert.equal((await f.status()).error, 'timeout')
  await f.send('open')
  f.children[1].report('paused')
  await f.dispose()
  assert.equal(f.children[1].killed, true)
})

test('a child-initiated stop receives the same bounded cleanup as an RPC pause', async () => {
  const f = fixture({stopMs:15})
  await f.send('open')
  const [bar] = f.children
  bar.report('paused')
  bar.report('starting')
  bar.report('listening')
  bar.report('stopping')
  bar.report('working')
  await wait(60)
  assert.equal(bar.killed, true)
  assert.equal((await f.status()).error, 'timeout')
})

test('crash or startup error clears state; errors and stale pipes never leak text', async () => {
  const f = fixture()
  await f.send('open')
  const [old] = f.children
  old.emit('error', new Error('untrusted'))
  old.exit(1)
  assert.equal((await f.status()).state, 'closed')
  await f.send('open')
  const bar = f.children[1]
  bar.report('paused', 'untrusted')
  old.report('working')
  const state = await f.status()
  assert.equal(state.state, 'paused')
  assert.equal(state.error, 'failed')
  bar.exit(1)
  assert.equal((await f.status()).error, 'failed')
})

test('missing installation never starts another application', async () => {
  const f = fixture({spawnBar() {throw Error('private path')}})
  const result = await f.send('open')
  assert.equal(result.error, 'missing')
  assert.equal(result.state, 'closed')
})

test('only authenticated connection route is registered; invalid requests cannot spawn', async () => {
  let registered, cleanup
  apply({connection:{fetch:{register(route) {registered=route}}}, effect(fn) {cleanup=fn()}})
  assert.equal(registered.path, '/api/skydive-controls')
  assert.deepEqual(registered.methods, ['POST'])
  await cleanup()
  const f = fixture()
  const route = routeFor(f)
  const req = (payload, headers={}, method='skydive-controls') => route.fetch(new Request('http://dsh.internal/api/skydive-controls', {
    method:'POST', headers:{'content-type':'application/json', host:'127.0.0.1:50800', ...headers},
    body:JSON.stringify({type:'client-request',rpcId:'abc',method,payload}),
  }))
  const response = await req({op:'status'})
  const body = await response.json()
  assert.equal(body.rpcId,'abc')
  assert.equal(body.type,'server-response')
  assert.equal(body.result.value.state,'closed')
  const open = {op:'open',revision:body.result.value.revision}
  for (const r of [await req({op:'run'}), await req({...open,command:'foo'}), await req(open,{},'bad'),
                   await req(open,{'content-type':'text/plain'}),await req(open,{host:'example.org'}),
                   await req(open,{'sec-fetch-site':'cross-site'}),await req(open,{origin:'https://evil.example'})]) assert.equal(r.ok,false)
  assert.equal(f.children.length,0)
  assert.equal((await req(open)).ok,true)
  assert.equal(f.children.length,1)
  f.children[0].exit()
})
