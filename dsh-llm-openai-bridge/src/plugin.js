/**
 * DSH Host plugin: expose one DSH model route as a loopback
 * OpenAI-compatible endpoint for local agents such as MiniSkydive.
 */
import os from 'node:os'
import path from 'node:path'
import { createBridge, resolveConfig } from './bridge.js'

export const name = 'dsh-llm-openai-bridge'
export const inject = ['llm', 'attachments']

/** Directory holding the bearer token, status file and request log. */
export function bridgeDataDir() {
  const base = process.env.LOCALAPPDATA || path.join(os.homedir(), '.local', 'share')
  return path.join(base, 'dsh-llm-openai-bridge')
}

export function apply(ctx, config = {}) {
  const cfg = resolveConfig(config)
  ctx.effect(() => {
    const bridge = createBridge({
      config: cfg,
      dataDir: bridgeDataDir(),
      llm: {
        stream: options => ctx.llm.stream(options),
        resolveModelInfo: (provider, model, signal) => ctx.llm.resolveModelInfo(provider, model, signal),
        listProviders: () => ctx.llm.listProviders(),
        listModels: provider => ctx.llm.listModels(provider),
      },
      saveImage: input => ctx.attachments.saveImage(input),
    })
    const started = bridge.start().catch(() => undefined)
    return async () => {
      await started
      await bridge.stop()
    }
  })
}
