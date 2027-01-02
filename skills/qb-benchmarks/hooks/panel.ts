import type { EngineInterface, Register, RenderElement } from 'claude-code'

type Fold = { first: string; note: string; gone: string[] }
type Plan = { left: number; old: string; last: string; done?: boolean }
let plan: Plan | undefined
let newest: Fold | undefined // Until its turn ends it takes in the rows of the command that made the cut.
const folds = new Map<string, Fold>() // By the ID of each row in them. A later fold can take in an earlier one.
const open = new Set<string>()

const learn = (fold: Fold) => [fold.first, ...fold.gone].forEach((id) => folds.set(id, fold))

async function remember($: EngineInterface) {
  for (const key of await $.store.keys()) if (key.startsWith('fold/')) learn((await $.store.get(key)) as Fold)
  if (folds.size) $.ui.invalidate('ui.render')
}

// An edit in the panel goes back to the old message, as the edit button of the app does. Claude forgets what came after
// it, and the app shows one line there that opens it. If this fails, the prompt hook tells Claude about the edit instead.
async function goBack($: EngineInterface, back: string, fold: Fold) {
  if ((await $.session.surface()) === 'terminal') return
  const rows = await $.session.messages({ last: 4096 })
  if (!Array.isArray(rows)) return
  const at = rows.findIndex((row) => row.uuid === back)
  if (at < 1) return // Something has to stay, so the first message cannot go.
  const [old, last] = [rows[at]!.text, rows[rows.length - 1]!.text]
  const mine: Plan = (plan = { left: rows.length - at, old, last })
  try {
    await $.command.run({ command: 'compact' }) // The hook below answers it, so no model is asked.
  } finally {
    plan = undefined
  }
  if (!mine.done) return
  learn((newest = fold))
  $.ui.invalidate('ui.render')
  void save($, fold).catch(() => {})
}

async function save($: EngineInterface, fold: Fold) {
  const key = 'fold/' + fold.first
  await $.store.delete(key) // The newest goes last.
  await $.store.set(key, fold)
  const keys = (await $.store.keys()).filter((name) => name.startsWith('fold/'))
  for (const name of keys.slice(0, -200)) await $.store.delete(name)
}

// This file belongs to the whole plugin or to a copied skill folder.
const scripts = (root = '') => (/[\\/]qb-benchmarks$/.test(root) ? root : root + '/skills/qb-benchmarks') + '/scripts/'

// Claude names the quota of the plan with every answer. Without this, Quebee has to ask for it about every two minutes.
// Only the percentages and their reset times leave this file, and they stay on this computer.
async function hear($: EngineInterface, stdin: string) {
  const env = await $.process.hookEnv()
  for (const python of ['python3', 'python']) {
    try {
      const argv = [python, '-I', '-B', scripts(env.CLAUDE_PLUGIN_ROOT) + 'live_quota.py', 'heard']
      if ((await $.process.run(argv, { stdin, timeoutMs: 10_000 })).exitCode === 0) return
    } catch {}
  }
}

// What the new conversation has to know after a refresh. Quebee puts it together, so no model has to write a summary.
let handed: { from: string; text: string } | undefined

const keep = 'Keep the open work, running units, decisions, approvals and the next step.'

// Wakes an idle chat with a message from the Quebee panel, as the user's own words. A settings hook can only pass it on
// as a note, and Claude rightly takes no approval from a note. The hook stays for versions that do not load this file.
async function listen($: EngineInterface) {
  const env = await $.process.hookEnv()
  const argv = ['-I', '-B', scripts(env.CLAUDE_PLUGIN_ROOT) + 'orchestration_hook.py', '--client', 'claude', '--event', 'wait']
  let window: number | undefined, fixed = false
  try { // The message matters more than the size of the context.
    const { context } = await $.session.usage({ breakdown: 'summary' }), full = context.breakdown
    window = full?.rawMaxTokens ?? context.window
    fixed = full?.isAutoCompactEnabled === false || ['env', 'settings'].includes(full?.autocompactSource ?? '') // The user's own choice.
  } catch {}
  const input = JSON.stringify({ session_id: await $.session.id(), cwd: await $.session.cwd(), module: true, tune: true, fresh: true, window, fixed })
  for (const python of ['python3', 'python']) {
    try {
      let out = ''
      const child = $.process.spawn({ argv: [python, ...argv], env, input })
      for await (const { stream, text } of child) if (stream === 'stdout') out += text
      const { code, signal } = await child.result
      if (signal) return // The session has ended or a newer version of this file waits now.
      if (code !== 0) continue
      if (!out) return
      const { text, back, fold, want } = JSON.parse(out)
      if (want) {
        // As if the user had typed it there. Both count for this chat only.
        for (const command of ['model', 'effort'])
          if (want[command]) await $.command.run({ command, args: want[command] }).catch(() => {})
        if (want.compact) await $.command.run({ command: 'compact', args: keep }).catch(() => {})
        if (want.fresh && want.handover) {
          handed = { from: await $.session.id(), text: want.handover }
          await $.command.run({ command: 'clear', args: '' }).catch(() => {})
          const id = await $.session.id()
          if (id === handed?.from) handed = undefined
          else if (handed) await $.store.set('handover/' + id, handed.text) // An update can reload this file before the next message.
        }
        return listen($)
      }
      if (back) await goBack($, back, fold).catch(() => {})
      await $.prompt.submit({ text, asUser: true })
      return
    } catch {}
  }
}

export const register: Register = (on) => {
  on('session.start', async ($, e, next) => {
    const result = await next(e)
    void remember($).catch(() => {})
    void listen($).catch(() => {}) // An update reloads this file and ends the process that waited.
    return result
  })
  on('turn.complete', async ($, e, next) => {
    const result = await next(e)
    if (e.agentId) return result
    if (newest) void save($, newest).catch(() => {})
    newest = undefined
    void listen($).catch(() => {})
    return result
  })
  on('session.measure', async ($, e, next) => {
    const result = await next(e)
    if (e.rateLimits?.length) void hear($, JSON.stringify(e.rateLimits)).catch(() => {})
    return result
  })
  on('prompt.context', async ($, e, next) => {
    const id = await $.session.id()
    const text = handed && handed.from !== id ? handed.text : await $.store.get('handover/' + id)
    if (typeof text !== 'string') return next(e)
    const result = await next(e)
    handed = undefined
    void $.store.delete('handover/' + id)
    return { ...result, blocks: [...result.blocks, { name: 'quebeeHandover', text }] }
  })
  on('session.compact', async ($, e, next) => {
    if (!plan || e.agentId || e.trigger !== 'manual') {
      const result = await next(e)
      if (!e.agentId) void listen($).catch(() => {}) // Claude starts its session hooks again, which ends the wait.
      return result
    }
    const at = e.messages.length - plan.left
    if (e.messages[at]?.text !== plan.old || e.messages[e.messages.length - 1]?.text !== plan.last)
      return { skip: 'The chat went on in the meantime. / Bu arada sohbet devam etti.' }
    plan.done = true
    return { messages: e.messages.slice(0, at) }
  })
  on('session.append', { door: 'command' }, async ($, e, next) => {
    if (newest && !e.agentId) {
      newest.gone.push(e.uuid)
      learn(newest)
      $.ui.invalidate('ui.render')
    }
    return next(e)
  })
  on('ui.render', { component: ['UserMessage', 'AssistantMessage', 'ToolUse', 'ToolGroup'] }, async ($, e, next) => {
    const ids = e.component === 'ToolGroup' ? e.props.calls.map((call) => call.tool_use_id ?? '') : [e.requestId.replace(/-t\d+$/, '')]
    const fold = folds.get(ids[0] ?? '')
    if (!fold || ids.some((id) => folds.get(id) !== fold)) return next(e)
    const { Box, Button } = $.ui.resolve(e)
    const { first, note } = fold
    if (ids[0] !== first) return open.has(first) ? next(e) : (h(Box, null) as RenderElement)
    const press = () => {
      if (!open.delete(first)) open.add(first)
      $.ui.invalidate('ui.render')
    }
    const line = h(Button, { key: 'quebee-fold', plain: true, onPress: press }, (open.has(first) ? '▾ ' : '▸ ') + note)
    return (open.has(first) ? h(Box, { flexDirection: 'column' }, line, await next(e)) : line) as RenderElement
  })
}
