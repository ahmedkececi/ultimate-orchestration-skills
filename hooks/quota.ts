import type { Register } from 'claude-code'
import { register as panel } from '../skills/uos-benchmarks/hooks/panel'

// A copied skill folder loads panel.ts by itself.
export const register: Register = (on, options) => {
  panel(on, options)
}
