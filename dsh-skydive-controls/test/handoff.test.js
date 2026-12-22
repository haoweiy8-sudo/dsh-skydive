import test from 'node:test'
import assert from 'node:assert/strict'
import {EventEmitter} from 'node:events'
import {PassThrough} from 'node:stream'
import {setImmediate as tick} from 'node:timers/promises'
import {createController} from '../controller.js'
import {routeFor} from '../index.js'

let client
globalThis.__ModuleLoader__ = {load(entry) {client = entry.factory()}}
try { await import('../client.js') } finally { delete globalThis.__ModuleLoader__ }

const owner = {pageId:'a'.repeat(32),sessionId:'chat:1'}
const message = {id:'1'.repeat(32), mode:'send', text:'检查本地项目'}
function fixture(t) {
  let time = Date.now()
  const commands = []
  const child = Object.assign(new EventEmitter(), {stdout:new PassThrough(), stdin:new PassThrough()})
  child.stdin.on('data', data => commands.push(data.toString().trim()))
  t.after(() => child.emit('exit', 0))
  const controller = createController({spawnBar:() => child, now:() => time})
  const route = routeFor(controller)
  const fetch = payload => route.fetch(new Request('http://localhost/api/skydive-controls', {
    method:'POST', headers:{host:'localhost','content-type':'application/json'},
    body:JSON.stringify({type:'client-request',rpcId:'r',method:'skydive-controls',payload}),
  }))
  const call = async payload => {
    const response = await fetch(payload)
    assert.equal(response.status, 200)
    return (await response.json()).result.value
  }
  const report = (state, handoff) => child.stdout.write(JSON.stringify({state,handoff})+'\n')
  const begin = async () => {
    const {revision} = await call({op:'status'})
    await call({op:'open',revision,...owner})
    report('paused'); report('starting'); report('listening'); report('working',message)
  }
  return {fetch,call,report,begin,commands,advance:ms => { time += ms }}
}

test('single delivery to opening page only; body never appears in public status, notices, or receipts', async t => {
  const f = fixture(t)
  await f.begin()
  const status = {op:'status',...owner}
  for (const p of [{op:'status'}, {...status,pageId:'b'.repeat(32)}]) {
    const other = await f.call(p)
    assert.equal(other.handoff, undefined)
    assert.ok(!JSON.stringify(other).includes(message.text))
  }
  const replies = await Promise.all([f.call(status),f.call(status)])
  assert.deepEqual(replies.map(r => r.handoff?.text), [message.text,undefined])
  const query = {...owner,id:message.id,op:'check'}
  assert.equal((await f.call({...query,stage:'send'})).allowed,false)
  for (const stage of ['write','send']) {
    assert.equal((await f.call({...query,stage})).allowed,true)
    assert.equal((await f.call({...query,stage})).allowed,false)
  }
  const ack = {...owner,id:message.id,op:'ack',code:'requested'}
  await f.call({...ack,pageId:'b'.repeat(32)}); assert.deepEqual(f.commands,[])
  await f.call(ack); await f.call(ack)
  assert.deepEqual(f.commands,[`ack ${message.id} requested`])
  f.report('working', message)
  assert.equal((await f.call(status)).handoff, undefined)
  for (const p of [{...status,text:'not speech'}, {...ack,code:'listen\n'}, {...status,op:'takeover'},
                   {...status,pageId:'bad'}, {...query,stage:'approve'}]) assert.equal((await f.fetch(p)).status,400)
})

test('pause, changed session and timeout permanently invalidate an outstanding claim', async t => {
  for (const cause of ['pause','change','expired','offline','closed']) {
    const f = fixture(t); await f.begin()
    const s = {op:'status',...owner}
    if (cause === 'offline') f.advance(2200)
    else assert.ok((await f.call(s)).handoff)
    if (cause === 'pause') await f.call({op:'pause'})
    if (cause === 'change') await f.call({...s,sessionId:'chat:2'})
    if (cause === 'expired') f.advance(3100)
    if (cause === 'closed') f.report('stopping')
    assert.equal((await f.call(s)).handoff,undefined)
    assert.equal((await f.call({...owner,id:message.id,op:'check',stage:'write'})).allowed,false)
  }
})

function editor() {
  const state = {phase:'plain',draft:'',draftRev:5,attachmentIds:[],occurrences:[],queue:[]}
  const log = []
  const actions = {
    captureInsertion:() => ({start:0,end:0,draftRev:state.draftRev}),
    insertText(text,span) {
      assert.deepEqual(span,{start:0,end:0,draftRev:5})
      state.draft = text; state.draftRev++; log.push(text); return true
    },
    submit() {log.push('submit')},
  }
  const value = {sessionId:owner.sessionId,input:state,actions,allowed:true}
  return {log,state,value,read:() => value}
}

test('changed editor, permission, stale selection, references, attachments and busy drafts cannot submit', async () => {
  for (const initial of [{draft:' '},{attachmentIds:['a']},{occurrences:[{}]},{phase:'claimed'}, {phase:'sending'}]) {
    const e = editor(); Object.assign(e.state,initial)
    await client.deliverHandoff(message,e.read,async () => true)
    assert.deepEqual(e.log,[])
  }
  for (const change of [e => {e.state.attachmentIds.push('a')},e => {e.state.occurrences.push({})},
                        e => {e.state.draft += '编辑'}, e => e.state.draftRev++, e => {e.value.allowed=false},
                        e => {e.value.sessionId='chat:other'}, e => {e.value.actions={...e.value.actions}}]) {
    const e = editor()
    await client.deliverHandoff(message,e.read,async stage => { if(stage==='send') change(e); return true })
    assert.deepEqual(e.log,[message.text])
  }
  const e = editor()
  e.value.actions.captureInsertion = () => ({draftRev:4,start:0,end:0})
  await client.deliverHandoff(message,e.read,async () => true)
  assert.deepEqual(e.log,[])
})

test('no write after revocation, no submission after a lost check, no slash command or multiline body', async () => {
  for (const text of ['/goal test','／exit','abc\nxyz','', 'x\t']) {
    const e = editor()
    await client.deliverHandoff({...message,text},e.read,async () => true)
    assert.deepEqual(e.log,[])
  }
  const e = editor()
  await client.deliverHandoff(message,e.read,async () => false)
  assert.deepEqual(e.log,[])
  await client.deliverHandoff(message,e.read,async stage => stage === 'write')
  assert.deepEqual(e.log,[message.text])
})

test('real store → authenticated route → child pipe: explicit send once, draft never submits', async t => {
  for (const mode of ['draft','send']) {
    const f = fixture(t), e = editor()
    const store = client.createStore(async (_path,_route,payload) => ({ok:true,value:await f.call(payload)}))
    t.after(store.dispose)
    const unbind = store.bindEditor(owner.sessionId,e.read)
    store.subscribe(() => {}); await tick()
    await store.request('open',store.getSnapshot().revision)
    f.report('paused'); f.report('starting'); f.report('listening'); f.report('working',{...message,mode})
    await store.request('status'); await store.request('status')
    assert.deepEqual(e.log,mode === 'draft' ? [message.text] : [message.text,'submit'])
    assert.deepEqual(f.commands,[`ack ${message.id} ${mode === 'draft'?'draft':'requested'}`])
    assert.ok(!JSON.stringify(store.getSnapshot()).includes(message.text))
    unbind(); store.dispose()
  }
})

test('late poll response after unmount, same chat remount, or offline cannot reach composer', async t => {
  const f = fixture(t), e = editor(), gate = Promise.withResolvers(), reached = Promise.withResolvers()
  const store = client.createStore(async (_path,_route,payload) => {
    const value = await f.call(payload)
    if (value.handoff) {reached.resolve(); await gate.promise}
    return {ok:true,value}
  })
  t.after(store.dispose)
  const unbind = store.bindEditor(owner.sessionId,e.read)
  store.subscribe(() => {}); await tick(); await store.request('open',store.getSnapshot().revision)
  f.report('paused'); f.report('starting'); f.report('listening'); f.report('working',message)
  const poll = store.request('status'); await reached.promise
  unbind(); store.bindEditor(owner.sessionId,e.read); gate.resolve(); await poll; await tick()
  assert.deepEqual(e.log,[])
})
