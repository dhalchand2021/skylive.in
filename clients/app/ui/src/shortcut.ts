// The shortcut recorder: a keydown becomes the text the backend validates
// ("ctrl+shift+space"). The backend refuses anything it does not know.

const NAMED: Record<string, string> = {
  ' ': 'space', Enter: 'enter', Tab: 'tab', Backspace: 'backspace', ArrowUp: 'up', ArrowDown: 'down',
  ArrowLeft: 'left', ArrowRight: 'right', Home: 'home', End: 'end', PageUp: 'pageup', PageDown: 'pagedown',
  Insert: 'insert', Delete: 'delete', ',': 'comma', '.': 'period', '/': 'slash', ';': 'semicolon', "'": 'quote',
  '-': 'minus', '=': 'equal',
}

export interface KeyLike {
  key: string
  ctrlKey: boolean
  altKey: boolean
  shiftKey: boolean
  metaKey: boolean
}

const MODIFIER_KEYS = ['Control', 'Alt', 'Shift', 'Meta', 'AltGraph', 'OS']

/** null while only modifiers are down, or for a key that cannot be a shortcut. */
export function comboFromEvent(e: KeyLike): string | null {
  if (MODIFIER_KEYS.includes(e.key)) return null
  let key = NAMED[e.key]
  if (!key) {
    if (/^F([1-9]|1[0-2])$/.test(e.key)) key = e.key.toLowerCase()
    else if (/^[a-zA-Z0-9]$/.test(e.key)) key = e.key.toLowerCase()
  }
  if (!key) return null
  const mods = [e.ctrlKey && 'ctrl', e.altKey && 'alt', e.shiftKey && 'shift', e.metaKey && 'meta'].filter(Boolean)
  return mods.length ? [...mods, key].join('+') : null
}

/** "ctrl+shift+space" -> "Ctrl+Shift+Space" */
export function displayCombo(text: string): string {
  return text
    .split('+')
    .map((p) => (p.length === 1 ? p.toUpperCase() : p[0]!.toUpperCase() + p.slice(1)))
    .join('+')
}
