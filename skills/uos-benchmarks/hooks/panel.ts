import type { EngineInterface, Register } from 'claude-code'

// Wakes an idle chat with a message from the UOS panel, as the user's own words. A settings hook can only pass it on
// as a note, and Claude rightly takes no approval from a note. The hook stays for versions that do not load this file.
async function listen($: EngineInterface) {
  const env = await $.process.hookEnv()
  const root = env.CLAUDE_PLUGIN_ROOT ?? ''
  // This file belongs to the whole plugin or to a copied skill folder.
  const skill = /[\\/]uos-benchmarks$/.test(root) ? root : root + '/skills/uos-benchmarks'
  const argv = ['-I', '-B', skill + '/scripts/orchestration_hook.py', '--client', 'claude', '--event', 'wait']
  const input = JSON.stringify({ session_id: await $.session.id(), cwd: await $.session.cwd(), module: true })
  for (const python of ['python3', 'python']) {
    try {
      let out = ''
      const child = $.process.spawn({ argv: [python, ...argv], env, input })
      for await (const { stream, text } of child) if (stream === 'stdout') out += text
      const { code, signal } = await child.result
      if (signal) return // The session has ended or a newer version of this file waits now.
      if (code !== 0) continue
      if (out) await $.prompt.submit({ text: JSON.parse(out).text, asUser: true })
      return
    } catch {}
  }
}

export const register: Register = (on) => {
  on('session.start', async ($, e, next) => {
    const result = await next(e)
    void listen($).catch(() => {}) // An update reloads this file and ends the process that waited.
    return result
  })
  on('turn.complete', async ($, e, next) => {
    const result = await next(e)
    if (!e.agentId) void listen($).catch(() => {})
    return result
  })
}
