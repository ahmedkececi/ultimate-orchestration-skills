import type { Register } from 'claude-code'
import { register as panel } from '../skills/uos-benchmarks/hooks/panel'

// Claude names the quota of the plan with every answer. Without this, UOS has to ask for it about every two minutes.
// Only the percentages and their reset times leave this file, and they stay on this computer.
export const register: Register = (on, options) => {
  panel(on, options) // A plugin can name only one module.
  on('session.measure', async ($, e, next) => {
    const result = await next(e)
    if (e.rateLimits?.length) {
      const stdin = JSON.stringify(e.rateLimits)
      void (async () => {
        const env = await $.process.hookEnv()
        const script = env.CLAUDE_PLUGIN_ROOT + '/skills/uos-benchmarks/scripts/live_quota.py'
        for (const python of ['python3', 'python']) {
          try {
            const { exitCode } = await $.process.run([python, '-I', '-B', script, 'heard'], { stdin, timeoutMs: 10_000 })
            if (exitCode === 0) return
          } catch {}
        }
      })().catch(() => {})
    }
    return result
  })
}
