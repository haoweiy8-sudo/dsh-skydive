// Starts the real bar and shortcut helper with the same command, flags and environment as DSH. Other tests start Python
// in their own way and would not notice, for example, that a module cannot be found in isolated mode (-I).
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createController } from '../controller.js'
import { spawnBar } from '../index.js'

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))

test('the bar opens and closes when it is started like DSH starts it', {skip: process.platform !== 'win32', timeout: 40000}, async t => {
  let errors = '', code
  const home = await mkdtemp(join(tmpdir(), 'skydive-test-')) // not the user's own settings and memory
  t.after(() => rm(home, {recursive: true, force: true}))
  const launch = (exe, args, options) => {
    const child = spawn(exe, args, {...options, env: {...options.env, DSH_SKYDIVE_HOME: home}, stdio: ['pipe', 'pipe', 'pipe']})
    child.stderr.on('data', data => { errors += data })
    child.on('exit', value => { code = value })
    return child
  }
  const controller = createController({spawnBar: () => spawnBar(launch)})
  await controller.dispatch('open', (await controller.dispatch('status')).revision)
  let now
  do {
    await sleep(50)
    now = await controller.dispatch('status')
  } while (now.state === 'opening')
  assert.equal(now.state, 'paused', errors)
  assert.equal(now.error, null)
  await sleep(1500) // long enough for anything that is loaded after the bar has appeared
  assert.equal((await controller.dispatch('status')).state, 'paused', errors)
  await controller.dispose()
  assert.equal(code, 0, errors)
})
