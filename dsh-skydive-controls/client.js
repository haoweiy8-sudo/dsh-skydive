globalThis.__ModuleLoader__.load({
  id: '@local/dsh-skydive-controls',
  factory(require) {
    const id = 'dsh-skydive-controls'
    const slot = 'conversation.input.right'
    const states = new Set(['closed', 'opening', 'paused', 'starting', 'listening', 'working', 'stopping'])
    const guardPhases = new Set(['starting', 'watching', 'switching', 'switched', 'unavailable', 'failed', 'other-model', 'no-session', 'unknown'])
    const guardReasons = {
      'service-missing':'guardReasonServiceMissing', 'balance-missing':'guardReasonBalanceMissing',
      'balance-status':'guardReasonBalanceStatus', 'balance-currency':'guardReasonBalanceCurrency',
      'balance-invalid':'guardReasonBalanceInvalid', 'balance-stale':'guardReasonBalanceStale',
      'balance-error':'guardReasonBalanceError', 'target-missing':'guardReasonTargetMissing',
      'target-check-failed':'guardReasonTargetCheck', 'target-rejected':'guardReasonTargetRejected',
      'session-service-missing':'guardReasonSessionService', 'session-unavailable':'guardReasonSessionUnavailable',
      'model-service-missing':'guardReasonModelService', 'model-read-failed':'guardReasonModelRead',
      'switch-failed':'guardReasonSwitchFailed', 'switch-unconfirmed':'guardReasonSwitchUnconfirmed',
      'timeout':'guardReasonTimeout', 'unexpected-error':'guardReasonUnexpected',
    }
    const guardBadges = {
      watching:['ok', 'guardWatching'], switching:['warn', 'guardSwitching'], switched:['ok', 'guardSwitched'],
      unavailable:['alert', 'guardUnavailable'], failed:['alert', 'guardFailed'],
      unknown:['warn', 'guardUnknown'], 'no-session':['warn', 'guardNoSession'],
      'other-model':['warn', 'guardOtherModel'],
    }

    /** Keep only the small, typed subset of Host guard telemetry used by the UI. */
    function cleanGuard(value) {
      if (!value || typeof value !== 'object' || Array.isArray(value) || !guardPhases.has(value.phase)) return undefined
      const guard = {phase:value.phase}
      if (typeof value.reason === 'string' && guardReasons[value.reason]) guard.reason = value.reason
      if (typeof value.thresholdCny === 'number' && Number.isFinite(value.thresholdCny) && value.thresholdCny >= 0) guard.thresholdCny = value.thresholdCny
      if (typeof value.switchedAt === 'number' && Number.isFinite(value.switchedAt)) guard.switchedAt = value.switchedAt
      const raw = value.balance
      if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
        const balance = {}
        if (typeof raw.status === 'string' && /^[a-z-]{1,20}$/.test(raw.status)) balance.status = raw.status
        if (typeof raw.currency === 'string' && /^[A-Z]{3}$/.test(raw.currency)) balance.currency = raw.currency
        if (typeof raw.totalBalance === 'number' && Number.isFinite(raw.totalBalance)) balance.totalBalance = raw.totalBalance
        if (typeof raw.fetchedAt === 'number' && Number.isFinite(raw.fetchedAt)) balance.fetchedAt = raw.fetchedAt
        if (Object.keys(balance).length) guard.balance = balance
      }
      return guard
    }

    function guardInfo(guard) {
      const badge = guard && guardBadges[guard.phase]
      return badge ? {tone:badge[0], labelKey:badge[1]} : null
    }

    function guardTooltip(guard, t) {
      if (!guard || !guardPhases.has(guard.phase)) return ''
      const titles = {
        watching:'guardWatchingTitle', switching:'guardSwitchingTitle', switched:'guardSwitchedTitle',
        unavailable:'guardUnavailableTitle', failed:'guardFailedTitle', unknown:'guardUnknownTitle',
        'no-session':'guardNoSessionTitle', 'other-model':'guardOtherModelTitle',
      }
      if (!titles[guard.phase]) return ''
      const shown = guard.phase !== 'unknown' && guard.balance?.status === 'ok' &&
        guard.balance?.currency === 'CNY' && typeof guard.balance?.totalBalance === 'number'
      const amount = shown ? '¥' + guard.balance.totalBalance.toFixed(2) + ' — ' : ''
      const reason = guard.reason && ['unavailable', 'failed'].includes(guard.phase)
        ? ' · ' + t(guardReasons[guard.reason] || 'guardReasonUnexpected') : ''
      return amount + t(titles[guard.phase]) + reason
    }

    /** Append an incomplete-task explanation without sending it or discarding an existing draft. */
    function appendNotice(draft, text) {
      const existing = typeof draft === 'string' ? draft : ''
      if (existing.includes(text)) return existing
      return existing.replace(/\s+$/, '') + (existing.trim() ? '\n\n' : '') + text
    }

    function cleanShortcut(value) {
      if (!value || !['ready', 'busy'].includes(value.state) || typeof value.hotkey !== 'string' ||
          !/^[a-z0-9+` ]{1,40}$/i.test(value.hotkey)) return undefined
      return {state:value.state, hotkey:value.hotkey}
    }

    function view(state, mic) {
      const active = ['starting', 'listening', 'working'].includes(state)
      const closeEnabled = active || state === 'paused' || state === 'opening'
      const mainOp = closeEnabled ? 'close' : state === 'closed' ? 'open' : state === 'offline' ? 'status' : null
      const micOp = active ? 'pause' : state === 'paused' ? 'listen' : null
      const disconnected = state === 'unknown' || state === 'offline'
      const micPressed = disconnected || state === 'stopping' ? undefined : active && mic !== false
      const micIcon = micPressed === undefined ? 'unknown' : micPressed ? 'active' : 'muted'
      const switchChecked = disconnected ? undefined : state !== 'closed' && state !== 'opening'
      const notice = state === 'offline' ? 'stopOnBar' : null
      return {active, closeEnabled, mainOp, micOp, micDisabled: !micOp, micPressed, micIcon, switchChecked, notice}
    }

    // Never press Send on the basis of a stale render or a successful insert alone.
    async function deliverHandoff(request, read, check) {
      const {text,mode} = request
      if (!['draft','send'].includes(mode) || typeof text !== 'string' || !text.trim() || [...text].length > 2000 ||
          /^\s*[/／]|[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(text)) return 'blocked'
      const {sessionId,actions,input} = read() ?? {}
      const rev = input?.draftRev
      if (!sessionId || !actions || !Number.isSafeInteger(rev)) return 'blocked'
      function safe(draft, draftRev) {
        const view = read(), s = view?.input
        return view?.sessionId === sessionId && view.actions === actions && view.allowed === true &&
          s?.phase === 'plain' && s.draft === draft && s.draftRev === draftRev && !s.claim &&
          s.attachmentIds?.length === 0 && s.occurrences?.length === 0 && !s.quotes?.length
      }
      let started = false
      try {
        if (!safe('',rev) || !await check('write') || !safe('',rev)) return 'blocked'
        const span = actions.captureInsertion()
        if (span?.draftRev !== rev || span.start !== 0 || span.end !== 0) return 'blocked'
        started = true
        if (actions.insertText(text,span) !== true) return 'blocked'
        // Let useInput publish the committed editor state, not a guessed optimistic draft.
        for (let i=0; i<12 && read()?.input?.draftRev === rev; i++) await new Promise(r => setTimeout(r,16))
        if (!safe(text,rev+1)) return 'uncertain'
        if (mode === 'draft') return 'draft'
        if (!await check('send') || !safe(text,rev+1) || actions.captureInsertion()?.draftRev !== rev+1) return 'blocked'
        actions.submit()
        return 'requested'
      } catch { return started ? 'uncertain' : 'blocked' }
    }

    // One store per page. Never toggle optimistically or replay a failed command.
    function createStore(call, now = () => performance.now()) {
      const listeners = new Set()
      const unknown = {state:'unknown'}
      let snapshot = unknown, current, timer, disposed = false
      let observedSession
      let editor
      const freshId = () => crypto.randomUUID().replaceAll('-','')
      function bindEditor(sessionId, read) {
        const mount = {sessionId,read,pageId:freshId()}
        editor = mount
        observeSession(sessionId)
        return () => {
          if (editor !== mount) return
          editor = undefined
          if (!snapshot.busy) { cancel(); request('status') }
        }
      }
      let mainUntil = 0, micUntil = 0
      function publish(value) {
        if (value.state === snapshot.state && value.revision === snapshot.revision &&
            value.error === snapshot.error && value.busy === snapshot.busy && value.mic === snapshot.mic &&
            value.shortcut?.state === snapshot.shortcut?.state && value.shortcut?.hotkey === snapshot.shortcut?.hotkey &&
            value.notice?.id === snapshot.notice?.id && value.notice?.text === snapshot.notice?.text &&
            JSON.stringify(value.guard ?? null) === JSON.stringify(snapshot.guard ?? null)) return
        snapshot = value
        for (const fn of listeners) fn()
      }
      function cancel() {
        clearTimeout(timer)
        const previous = current
        current = undefined
        previous?.abort()
      }
      async function request(op, revision) {
        if (disposed || !listeners.size || snapshot.busy || !op) return
        const {mainOp, micOp, active} = view(snapshot.state)
        if (op !== 'status' && (revision !== snapshot.revision || (op !== mainOp && op !== micOp))) return
        if (op === 'status' && current) return
        // RPC can finish between clicks. Never delay a stop while voice is active.
        if (op !== 'status') {
          const time = now()
          if (op === micOp) {
            if (op === 'listen' && time < micUntil) return
            micUntil = time + 600
          } else {
            if (!active && time < mainUntil) return
            mainUntil = time + 600
          }
        }
        cancel()
        const task = current = new AbortController()
        if (op !== 'status') publish({...snapshot, busy:true})
        const deadline = setTimeout(() => task.abort(), 3000)
        let next
        try {
          const payload = op === 'status' ? {op} : {op, revision}
          if (observedSession) payload.sessionId = observedSession
          const mount = editor?.sessionId === observedSession ? editor : undefined
          if (mount) payload.pageId = mount.pageId
          const result = await call('/api', 'skydive-controls', payload, task.signal)
          const value = result?.value
          if (!result?.ok || !states.has(value?.state) || typeof value.revision !== 'string') throw Error()
          next = {state:value.state, revision:value.revision, error:value.error}
          if (value.notice && typeof value.notice === 'object' && typeof value.notice.id === 'string' &&
              typeof value.notice.text === 'string' && value.notice.text.trim()) {
            next.notice = {id:value.notice.id, text:value.notice.text.trim().slice(0, 1400)}
          }
          if (typeof value.mic === 'boolean') next.mic = value.mic
          const shortcut = cleanShortcut(value.shortcut)
          if (shortcut) next.shortcut = shortcut
          const guard = cleanGuard(value.guard)
          if (guard) next.guard = guard
          const item = value.handoff
          if (op === 'status' && mount && next.state === 'working' && item && /^[a-f0-9]{32}$/.test(item.id)) {
            const live = () => current === task && !task.signal.aborted && editor === mount &&
              mount.pageId === payload.pageId && observedSession === mount.sessionId && Date.now() < item.expires
            const rpc = fields => call('/api', 'skydive-controls', {...payload,id:item.id,...fields}, task.signal)
            const check = async stage => {
              if (!live()) return false
              const reply = await rpc({op:'check',stage})
              return live() && reply?.ok && reply.value?.allowed === true
            }
            const code = await deliverHandoff(item, () => live() ? mount.read() : null, check)
            if (live()) await rpc({op:'ack',code})
          }
        } catch {
          if (current === task && editor) editor.pageId = freshId()
          next = {state:'offline'}
        } finally {
          clearTimeout(deadline)
        }
        if (current !== task) return
        current = undefined
        const delay = ['opening', 'starting', 'stopping'].includes(next.state) ? 180 :
          next.state === 'listening' || next.state === 'working' ? 300 :
          next.state === 'closed' || next.state === 'offline' ? 3000 : 650
        timer = setTimeout(() => request('status'), delay)
        publish(next)
      }
      function subscribe(fn) {
        if (disposed) return () => {}
        listeners.add(fn)
        if (listeners.size === 1) request('status')
        return () => {
          listeners.delete(fn)
          if (!listeners.size) { cancel(); snapshot = unknown }
        }
      }
      function dispose() { disposed = true; listeners.clear(); cancel() }
      function observeSession(value) {
        if (disposed || typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$/.test(value)) return false
        if (observedSession === value) return true
        observedSession = value
        if (listeners.size && !snapshot.busy) { cancel(); request('status') }
        return true
      }
      return {subscribe, getSnapshot:() => snapshot, request, observeSession, bindEditor, dispose}
    }

    const dictionaries = {
      zh: {
        name:'DSH Skydive', open:'显示浮条（可打字，不开麦）', close:'关闭浮条并停止语音控制',
        status:'重新连接', listen:'开启语音控制', pause:'停止任务和语音', disabled:'请先打开浮条，再点麦克风',
        stopOnBar:'断线 · 请在浮条停麦',
        privacy:'听取时持续读取屏幕，普通任务会把指令和截图发送给浮条设置里选的模型。发送、删除、付款等操作会先问你。「在 DSH 输入」只填草稿，「发给」可提交一次。真实键鼠须手动选择「接管一次」。连按两次 Esc 全部停止。',
        route:'所选模型不可用，请在浮条设置中检查', shortcutReady:'快捷键', shortcutBusy:'快捷键已被其他程序占用，可在浮条设置中更换',
        unknown:'正在同步', offline:'状态未知，请在浮条上停止语音', closed:'已关闭', opening:'正在打开',
        paused:'语音已关', starting:'准备中', listening:'听取中', working:'执行中', stopping:'正在停止',
        failed:'启动或执行失败', missing:'找不到 MiniSkydive 或 Python 环境', mic:'麦克风不可用',
        bridge:'本机模型桥不可用', model:'语音模型不可用', locked:'桌面已锁定', timeout:'浮条响应超时',
        release_failed:'语音控制已停 · 请手动松开键鼠，核对聊天后再继续',
        guardWatching:'余额保障中', guardSwitching:'正在切换模型…', guardSwitched:'已切至 Astra Max', guardUnavailable:'备用不可用 · 未切换',
        guardFailed:'切换失败 · 保持原模型', guardUnknown:'余额未核实 · 未切换', guardNoSession:'缺少会话 · 未切换',
        guardOtherModel:'余额偏低 · 未改模型',
        guardWatchingTitle:'余额正常；低于阈值时会把当前会话切至 GPT-6.2-Astra Max（Max 推理），不改全局默认模型。',
        guardSwitchingTitle:'余额已到阈值，正在核实 GPT-6.2-Astra Max 的可用性并切换当前会话。',
        guardSwitchedTitle:'余额已到阈值；当前会话已使用 GPT-6.2-Astra Max（Max 推理），不会重复切换，也不会自动改全局默认模型。',
        guardUnavailableTitle:'余额已到阈值，但备用模型不可用；当前会话保持原模型。',
        guardFailedTitle:'余额已到阈值，但自动切换没有完成；当前会话保持原模型，请检查。',
        guardUnknownTitle:'无法核实 DeepSeek 的可用余额，因此没有自动切换模型。',
        guardNoSessionTitle:'余额偏低，但还没有确认当前会话，因此没有切换模型。',
        guardOtherModelTitle:'余额偏低，但当前会话不是 DeepSeek-V4.1-Flash；没有改动你选择的模型。',
        guardReasonServiceMissing:'没有加载余额服务', guardReasonBalanceMissing:'余额服务没有返回数值',
        guardReasonBalanceStatus:'余额状态不是可用', guardReasonBalanceCurrency:'余额币种不是人民币',
        guardReasonBalanceInvalid:'余额数值无效', guardReasonBalanceStale:'余额数据过旧', guardReasonBalanceError:'读取余额失败',
        guardReasonTargetMissing:'备用模型未出现在模型列表中', guardReasonTargetCheck:'无法检查备用模型',
        guardReasonTargetRejected:'备用模型配置未通过检查', guardReasonSessionService:'没有加载会话服务',
        guardReasonSessionUnavailable:'无法定位当前会话', guardReasonModelService:'没有加载模型服务',
        guardReasonModelRead:'无法读取当前模型', guardReasonSwitchFailed:'切换请求失败',
        guardReasonSwitchUnconfirmed:'切换后无法确认当前模型', guardReasonTimeout:'检查超时',
        guardReasonUnexpected:'发生意外错误',
      },
      en: {
        name:'DSH Skydive', open:'Show the bar (type, mic off)', close:'Close the bar and stop voice control',
        status:'Reconnect', listen:'Start voice control', pause:'Stop the task and voice', disabled:'Open the bar first, then click the mic',
        stopOnBar:'Offline · Stop on bar',
        privacy:'While listening, the screen is captured. Ordinary commands and screenshots go to the model chosen in the bar settings. Sending, deleting or paying asks first. “Type in DSH” drafts; “send to” may submit once. Real input requires manual one-shot selection. Press Esc twice to stop everything.',
        route:'The chosen model is unavailable. Check the bar settings', shortcutReady:'Shortcut', shortcutBusy:'Shortcut is used by another program. Change it in the bar settings',
        unknown:'Syncing', offline:'State unknown. Stop voice control on the bar', closed:'Closed', opening:'Opening',
        paused:'Mic off', starting:'Preparing', listening:'Listening', working:'Working', stopping:'Stopping',
        failed:'Could not start or run task', missing:'MiniSkydive or Python not found', mic:'Microphone unavailable',
        bridge:'Local model bridge unavailable', model:'Speech model unavailable', locked:'Desktop locked', timeout:'Bar timed out',
        release_failed:'Voice control stopped. Release the key or mouse button and check the chat before continuing.',
        guardWatching:'Balance guard on', guardSwitching:'Switching model…', guardSwitched:'Astra Max active', guardUnavailable:'Backup unavailable · unchanged',
        guardFailed:'Switch failed · original kept', guardUnknown:'Balance unverified · unchanged', guardNoSession:'No session · unchanged',
        guardOtherModel:'Low balance · model unchanged',
        guardWatchingTitle:'Balance is OK. Below the threshold, this chat switches to GPT-6.2-Astra Max (Max reasoning); global defaults stay unchanged.',
        guardSwitchingTitle:'Balance reached the threshold. Checking GPT-6.2-Astra Max availability and switching this chat.',
        guardSwitchedTitle:'Balance reached the threshold. This chat now uses GPT-6.2-Astra Max (Max reasoning); it will not switch again or change global defaults.',
        guardUnavailableTitle:'Balance reached the threshold, but the backup model is unavailable. This chat keeps its original model.',
        guardFailedTitle:'Balance reached the threshold, but the automatic switch did not complete. This chat keeps its original model; please check.',
        guardUnknownTitle:'DeepSeek available balance could not be verified, so the model was not switched.',
        guardNoSessionTitle:'Balance is low, but the current chat is not confirmed yet; the model was not switched.',
        guardOtherModelTitle:'Balance is low, but this chat is not using DeepSeek-V4.1-Flash; your chosen model was not changed.',
        guardReasonServiceMissing:'balance service unavailable', guardReasonBalanceMissing:'balance service returned no value',
        guardReasonBalanceStatus:'balance status is not OK', guardReasonBalanceCurrency:'balance is not in CNY',
        guardReasonBalanceInvalid:'balance value is invalid', guardReasonBalanceStale:'balance data is stale', guardReasonBalanceError:'balance refresh failed',
        guardReasonTargetMissing:'backup model is not in the catalog', guardReasonTargetCheck:'could not check the backup model',
        guardReasonTargetRejected:'backup model settings were rejected', guardReasonSessionService:'session service unavailable',
        guardReasonSessionUnavailable:'could not locate this chat', guardReasonModelService:'model service unavailable',
        guardReasonModelRead:'could not read the current model', guardReasonSwitchFailed:'switch request failed',
        guardReasonSwitchUnconfirmed:'could not confirm the model after switching', guardReasonTimeout:'check timed out',
        guardReasonUnexpected:'unexpected error',
      },
    }

    function apply(ctx) {
      if (!ctx.connection.isLoopback) return
      const React = require('react'), h = React.createElement
      for (const [lang, dict] of Object.entries(dictionaries)) ctx.effect(() => ctx.locale.register(id, lang, dict))
      const t = ctx.locale.bind(id)
      const localeSubscribe = fn => ctx.locale.subscribe(fn), localeRead = () => ctx.locale.getSnapshot()
      const store = createStore((...args) => ctx.connection.rpc.call(...args))
      ctx.effect(() => store.dispose)
      const css = `
        .dsh-sky-pair{display:inline-flex;align-items:center;flex:0 0 auto;height:28px;box-sizing:border-box;
          border:1px solid var(--dsw-alias-border-l1);border-radius:9px;color:var(--dsw-alias-label-secondary);
          background:var(--dsw-alias-bg-layer-1);white-space:nowrap;vertical-align:middle}
        .dsh-sky-pair>button{display:inline-flex;align-items:center;justify-content:center;gap:6px;height:26px;
          padding:0 7px;margin:0;border:0;border-radius:8px;background:transparent;color:inherit;cursor:pointer;
          font:inherit;font-size:12px;line-height:1;font-weight:500;box-sizing:border-box}
        .dsh-sky-pair>button:hover:not(:disabled){background:var(--dsw-alias-bg-layer-2)}
        .dsh-sky-pair>button:focus-visible{outline:2px solid var(--dsw-alias-brand-primary);outline-offset:1px}
        .dsh-sky-pair>button:disabled{cursor:default;opacity:.55}
        .dsh-sky-pair>button[aria-checked=true]{color:var(--dsw-alias-brand-primary)}
        .dsh-sky-pair>button[aria-pressed=true]{color:var(--dsw-alias-state-error-primary)}
        .dsh-sky-pair[data-alert=true]{color:var(--dsw-alias-state-error-primary);border-color:currentColor}
        .dsh-sky-pair .dsh-sky-split{height:14px;width:1px;background:var(--dsw-alias-border-l1)}
        .dsh-sky-pair .dsh-sky-live{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
        .dsh-sky-guard{display:inline-flex;align-items:center;gap:4px;padding:2px 6px;border-radius:999px;
          background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-secondary);font-size:11px;line-height:14px;font-weight:600}
        .dsh-sky-guard::before{content:'';width:6px;height:6px;border-radius:50%;background:currentColor}
        .dsh-sky-guard[data-tone=ok]{color:var(--dsw-alias-state-success-primary,var(--dsw-alias-brand-primary))}
        .dsh-sky-guard[data-tone=warn]{color:var(--dsw-alias-label-primary)}
        .dsh-sky-pair .dsh-sky-guard[data-tone=alert]{color:var(--dsw-alias-state-error-primary)}
        .dsh-sky-pair progress{position:absolute;bottom:0;left:12%;height:2px;width:76%;accent-color:currentColor}
      `
      function Controls({useMediaQuery, useInput, inputActions, sessionId, useAccess}) {
        const compact = useMediaQuery('(max-width: 860px)')
        const input = typeof useInput === 'function' ? useInput(s => s) : undefined
        const allowed = typeof useAccess === 'function' && useAccess('session/prompt') === true
        const editor = React.useRef(null)
        React.useLayoutEffect(() => { editor.current = {sessionId,actions:inputActions,input,allowed} })
        React.useLayoutEffect(() => {
          if (sessionId && inputActions) return store.bindEditor(sessionId, () => editor.current)
        }, [sessionId,inputActions])
        const handledNotice = React.useRef(null)
        React.useSyncExternalStore(localeSubscribe, localeRead)
        const snapshot = React.useSyncExternalStore(store.subscribe, store.getSnapshot)
        const {state, error, revision, busy} = snapshot
        const guard = snapshot.guard
        const badge = guardInfo(guard)
        const guardText = badge ? t(badge.labelKey) : ''
        const guardTitle = guardTooltip(guard, t)
        React.useEffect(() => {
          if (typeof sessionId === 'string' && sessionId) store.observeSession(sessionId)
        }, [sessionId])
        const draftNotice = snapshot.notice
        const pendingNotice = draftNotice && draftNotice.id !== handledNotice.current ? draftNotice : null
        React.useEffect(() => {
          if (!pendingNotice || !inputActions || typeof inputActions.setDraft !== 'function') return
          if (input && input.phase && input.phase !== 'plain') return
          const draft = input && typeof input.draft === 'string' ? input.draft : ''
          handledNotice.current = pendingNotice.id
          if (draft.includes(pendingNotice.text)) return
          inputActions.setDraft(appendNotice(draft, pendingNotice.text))
        }, [pendingNotice?.id, inputActions, input?.phase, input?.draft])
        const {active, mainOp, micOp, micDisabled, micPressed, micIcon, switchChecked:on, notice} = view(state, snapshot.mic)
        const alert = Boolean(error) || state === 'offline' || badge?.tone === 'alert'
        const transitioning = ['opening', 'starting', 'stopping'].includes(state)
        const status = t(error || state)
        const liveStatus = [status, guardText].filter(Boolean).join(' · ')
        const label = [t('name'), status, guardText, mainOp && t(mainOp)].filter(Boolean).join(' · ')
        const shortcut = snapshot.shortcut
        const shortcutText = shortcut ? t(shortcut.state === 'ready' ? 'shortcutReady' : 'shortcutBusy') + ' ' + shortcut.hotkey : ''
        const mainTitle = [label, shortcutText, guardTitle].filter(Boolean).join('\n')
        const micLabel = [t('name'), micOp ? t(micOp) : state === 'closed' && t('disabled'), status].filter(Boolean).join(' · ')
        const micTitle = micOp === 'listen' ? micLabel + '\n' + t('privacy') : micLabel
        const click = op => event => { event.stopPropagation(); store.request(op, revision) }
        const toggle = h('svg', {width:23,height:14,viewBox:'0 0 23 14','aria-hidden':true},
          h('rect',{x:1,y:1,width:21,height:12,rx:6,fill:'currentColor',fillOpacity:on ? 1 : .24}),
          h('circle',{cx:on ? 16 : 7,cy:7,r:4.1,fill:on ? 'var(--dsw-alias-bg-layer-1)' : 'currentColor'}))
        const mic = micIcon === 'unknown' ? h('b', {'aria-hidden':true, style:{width:16,fontSize:16}}, '?') :
          h('svg', {width:16,height:16,viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
          strokeWidth:1.9,strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true},
          h('rect',{x:9,y:2,width:6,height:12,rx:3,fill:active ? 'currentColor' : 'none'}),
          h('path',{d:'M5 10v1a7 7 0 0 0 14 0v-1M12 18v4M9 22h6'}),
          micIcon === 'muted' && h('path',{d:'M3 3l18 18'}))
        return h('span', {className:'dsh-sky-pair',role:'group','aria-label':t('name'),'data-alert':alert},
          h('style', null, css),
          h('button', {type:'button', role:on === undefined ? 'button' : 'switch',
            'aria-checked':on, 'aria-label':label, title:mainTitle,
            disabled:!!busy || !mainOp, onClick:click(mainOp), style:{position:'relative'}},
            alert && !notice && h('b',{'aria-hidden':true},'!'),
            notice ? t(notice) : !compact && (active || transitioning ? status : t('name')),
            !compact && badge && h('span',{className:'dsh-sky-guard','data-tone':badge.tone,title:guardTitle,'aria-hidden':true},guardText),
            on === undefined ? !notice && '…' : toggle,
            transitioning && h('progress',{'aria-label':status})),
          h('span',{className:'dsh-sky-split','aria-hidden':true}),
          h('button',{type:'button',title:micTitle,'aria-label':micTitle,'aria-pressed':micPressed,
            disabled:!!busy || micDisabled, onClick:click(micOp)},mic),
          h('span',{role:'status',className:'dsh-sky-live'},liveStatus))
      }
      ctx.slots.inject(slot, () => ctx.slots.register({name:slot,id,order:50,label:() => t('name')},Controls))
    }
    return {inject:['connection','locale','slots'], apply, view, createStore, deliverHandoff, appendNotice, cleanGuard, cleanShortcut, guardInfo, guardTooltip}
  },
})
