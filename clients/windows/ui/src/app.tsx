import { StrictMode, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { motion, useReducedMotion } from 'motion/react'

import { GlassButton } from './components/liquid-glass/glass-button'
import { GlassInput } from './components/liquid-glass/glass-input'
import { GlassStyles } from './components/liquid-glass/glass-layer'
import { drag, Droplet, GlassPill, QuietButton, Scene, Stage, type Tone } from './glass'

type StepInfo = {
  id: string
  line: string
  text: string
  status: string
  ok?: boolean
  via?: string
  see?: number | null
  send?: number | null
  think?: number | null
  act?: number | null
  app?: number | null
  check?: number | null
  waitedMs?: number | null
}
type TaskInfo = {
  id: string
  run?: string | null
  title: string
  state: string
  started: number
  ended?: number | null
  mode: string
  notes?: string[]
  steps?: StepInfo[]
}
type MemoryInfo = { on: boolean; tasks: string[]; preferences: string[] }
type NotesAnswer = {
  ok: boolean
  error?: string | null
  app?: string | null
  apps: Record<string, string[]>
  enabled: boolean
}
type Status = {
  phase: string
  line: string
  summary: string
  mode?: string
  sharing?: string
  confirm?: { summary: string; remaining_s: number } | null
  listening?: boolean
  live?: boolean
  live_detail?: string | null
  live_error?: string | null
  live_note?: string | null
  mic_open?: boolean
  voice_stays_local?: boolean
  talk_key?: string
  voice_note?: string | null
  task?: string
  steps?: StepInfo[]
  recent?: TaskInfo[]
}
type ProviderInfo = { name: string; vendor: string; key: string | null; model: string; hint: string }
type DeciderInfo = { name: string; spec: string; key: string | null; note: string }
type LiveProviderInfo = { name: string; spec: string; vendor: string; key?: string | null; note: string }
type Disclosure = { recipients: string[]; text: string; unaccepted: string[]; newLine: string | null }
type SpeechModelInfo = {
  id: string
  name: string
  size: string
  note: string
  recommended: boolean
  state: 'checking' | 'unavailable' | 'missing' | 'ready' | 'downloading' | 'failed'
  progress?: number
  error?: string
  removalError?: string
}
type SpeechInfo = {
  available: boolean
  needsRuntime: boolean
  working: string | null
  removing: string | null
  models: SpeechModelInfo[]
}
type TalkKeyOption = { id: string; label: string }
type VoiceOption = { id: string; name: string }
type OnboardingInfo = {
  providers: ProviderInfo[]
  deciders: DeciderInfo[]
  keysSaved: string[]
  accepted: string[] | null
  provider: string
  model: string
  decider: string
  stt: string
  voice: boolean
  talk_key?: string
  talk_keys?: TalkKeyOption[]
  open_key?: string | null
  stop_key?: string | null
  openNote?: string | null
  shortcutNote?: string | null
  memory?: boolean
  update_daily?: boolean
  web_dom?: boolean
  ocr?: boolean
  set_of_mark?: boolean
  microphone?: string
  microphones?: string[]
  voice_engine?: string
  voice_name?: string
  voices?: VoiceOption[]
  cloud_voices?: string[]
  speech?: SpeechInfo
  live_provider?: string
  live_providers?: LiveProviderInfo[]
  tunnel: string
  tunnelSaved?: boolean
  display?: number
  private?: string
  mode?: string
  drive?: boolean
  confirm?: boolean
  countdown?: number
  pointer_speed?: string
  drawings?: boolean
  drawings_visible?: boolean
  displays?: { id: number; width: number; height: number; scale: number }[]
  apps?: string[]
  disclosure: Disclosure
}
type McpInfo = {
  cloudflared: string | null
  agents: { id: string; name: string; how: string; tunnel_found: boolean }[]
  issue: string | null
}
type CheckReport = {
  agents?: Record<string, string>
  permissions?: { name: string; status: string; note: string }[]
  mcp?: McpInfo
  disclosure?: Disclosure
}
type KeySaved = { account: string; ok: boolean; error?: string | null }
type UpdatePromptInfo = {
  kind: 'download' | 'restart' | 'rollback' | 'notice' | 'error'
  title: string
  detail: string
  buttons: { label: string; action: string }[]
}
type Received = {
  status?: Status
  firstRun?: string
  onboarding?: OnboardingInfo
  checksFor?: string
  checks?: CheckReport
  checksError?: string
  keySaved?: KeySaved
  speech?: SpeechInfo
  speechInstalled?: string
  memory?: MemoryInfo
  notes?: NotesAnswer
  history?: TaskInfo[]
  updatePrompt?: UpdatePromptInfo
  updateNote?: string | null
  openNote?: string | null
  shortcutNote?: string | null
  error?: string
}

declare global {
  interface Window {
    ipc?: { postMessage: (message: string) => void }
    freefall?: { receive: (message: Received) => void }
  }
}

const params = new URLSearchParams(window.location.search)
const kind = params.get('kind') ?? 'ask'
const tone: Tone = params.get('theme') === 'light' ? 'light' : 'dark'
document.documentElement.classList.toggle('dark', tone === 'dark')

function post(message: Record<string, unknown>) {
  window.ipc?.postMessage(JSON.stringify(message))
}

// The first state from the host (the first-run text with the setup catalog or
// the current status): the page asks for it before React renders, so the first
// paint has it while the glass engine is still taking its moment to draw.
const received: Received = {}
const listeners = new Set<(message: Received) => void>()
let started = false

function start() {
  if (started) return
  started = true
  createRoot(document.getElementById('root') as HTMLElement).render(
    <StrictMode>
      <App initial={received} />
    </StrictMode>,
  )
}

/** Register the host's channel, ask for the page's state, render the page. */
export function mount() {
  window.freefall = {
    receive: (message) => {
      if (message.status) received.status = message.status
      if (message.firstRun !== undefined) received.firstRun = message.firstRun
      if (message.onboarding) received.onboarding = message.onboarding
      if (message.history) received.history = message.history
      if (message.memory) received.memory = message.memory
      if (message.notes) received.notes = message.notes
      if (message.openNote !== undefined) received.openNote = message.openNote
      if (message.shortcutNote !== undefined) received.shortcutNote = message.shortcutNote
      if (message.updatePrompt !== undefined) received.updatePrompt = message.updatePrompt
      if (message.updateNote !== undefined) received.updateNote = message.updateNote
      for (const listener of listeners) listener(message)
      start()
    },
  }
  post({ type: 'ready' })
  // Never leave the window empty if the host's answer is late.
  window.setTimeout(start, 1000)
}

/** The dot of the status pill: amber while starting or running, green when done. */
function phaseColor(phase: string) {
  const dark = tone === 'dark'
  switch (phase) {
    case 'ready':
      return dark ? '#34D399' : '#16A36A'
    case 'stopped':
      return dark ? '#97A0B4' : '#6C7385'
    case 'error':
      return dark ? '#FF5577' : '#E3365A'
    default:
      return dark ? '#FFBB2E' : '#E09600'
  }
}

/** A plain panel (the kit's layout: glass is for the controls, plain panels hold them). */
const PANEL =
  'rounded-2xl border border-black/10 bg-white/60 backdrop-blur-md dark:border-white/10 dark:bg-white/5'

// Liquid Glass motion, with Motion (motion/react): the selected tab is one lens
// that slides between them on a spring (the kit's SPRINGS.slide), a switch's knob
// springs like the kit's press, and a new page arrives out of the kit's swap blur
// (glass-in: 0.38 s, cubic-bezier(.2,.8,.2,1)). Reduced motion is instant.
const LENS = { type: 'spring', visualDuration: 0.3, bounce: 0.22 } as const
const KNOB = { type: 'spring', visualDuration: 0.24, bounce: 0.3 } as const
const SLIDE = { type: 'spring', visualDuration: 0.32, bounce: 0.14 } as const

function StatusPill({ status }: { status?: Status }) {
  const reduce = useReducedMotion()
  return (
    <GlassPill className="h-[30px] gap-2 px-3.5 text-[12.5px] font-medium">
      {/* The dot eases to the new phase's colour. */}
      <motion.span
        initial={false}
        animate={{ backgroundColor: phaseColor(status?.phase ?? 'starting') }}
        transition={reduce ? { duration: 0 } : { duration: 0.4, ease: 'easeOut' }}
        className="size-2 shrink-0 rounded-full"
      />
      <span className="max-w-[440px] truncate">{status?.line || 'Starting'}</span>
    </GlassPill>
  )
}

function Header({ status }: { status?: Status }) {
  return (
    <header className="flex h-[84px] shrink-0 items-center justify-between px-10" {...drag(post)}>
      <div className="flex items-center gap-2.5">
        <Droplet size={34} />
        <span className="text-[21px] leading-none font-semibold text-(--ink)">Freefall</span>
      </div>
      <StatusPill status={status} />
    </header>
  )
}

/** The Ask and Status window's summary panel, with the active task's
 *  steps and Recent inside the same scrolling panel. */
function SummaryWithTasks({ status, className = '' }: { status?: Status; className?: string }) {
  return (
    <div className={`${PANEL} min-h-0 overflow-y-auto px-6 py-6 ${className}`}>
      <pre className="font-sans text-[13px] leading-5 whitespace-pre-wrap text-(--ink)">
        {status?.summary || 'Starting…'}
      </pre>
      <TaskPanels status={status} />
    </div>
  )
}

/** The per-action confirmation: Now does it, Cancel (or the end of the
 *  countdown) does not. The brain waits for this one answer. */
function ConfirmBar({ confirm }: { confirm?: Status['confirm'] }) {
  const [sent, setSent] = useState('')
  const summary = confirm?.summary ?? ''
  useEffect(() => {
    setSent('')
  }, [summary])
  if (!confirm) return null
  const answer = (approved: boolean) => {
    if (sent) return
    setSent(approved ? 'now' : 'cancel')
    post({ type: 'confirm', approved })
  }
  return (
    <div className="mx-10 mt-3 flex shrink-0 items-center gap-3 rounded-xl border border-[#FF6233]/40 bg-[#FF6233]/10 px-4 py-3">
      <div className="min-w-0 flex-1">
        <div className="text-[12.5px] font-semibold text-(--ink)">Confirm: {confirm.summary}</div>
        <div className="text-[11.5px] leading-4 text-(--ink-2)">
          {confirm.remaining_s > 0 ? `${confirm.remaining_s} s left` : 'Time is up'} · if you don&apos;t choose Now, it
          is not done
        </div>
      </div>
      <GlassButton size="md" disabled={Boolean(sent)} onClick={() => answer(true)}>
        Now
      </GlassButton>
      <GlassButton size="md" material="tinted" disabled={Boolean(sent)} onClick={() => answer(false)}>
        Cancel
      </GlassButton>
    </div>
  )
}

/** The Live preview: one always-on voice and screen session with its switch.
 *  The microphone state and who data is shared with are visible beside it.
 *  While voice stays on this PC (whisper-local or an on-device model) Live is
 *  disabled before anything is sent. */
function LiveToggle({ status }: { status?: Status }) {
  const live = Boolean(status?.live)
  const local = Boolean(status?.voice_stays_local)
  const mic = Boolean(status?.mic_open || status?.live || status?.listening)
  const detail = live
    ? status?.live_detail || 'Listening and watching'
    : status?.live_error || status?.live_note || (local ? 'Voice stays on this PC: Live is off' : 'Talk while it watches and acts')
  const failed = !live && Boolean(status?.live_error || status?.live_note)
  const reduce = useReducedMotion()
  return (
    <div className="mx-10 mt-3 flex shrink-0 items-center gap-3 rounded-xl border border-black/10 bg-white/45 px-4 py-2.5 dark:border-white/10 dark:bg-white/5">
      <span
        aria-hidden
        className={`size-2 shrink-0 rounded-full ${live ? 'bg-[#16A36A] dark:bg-[#34D399]' : 'bg-black/20 dark:bg-white/25'}`}
      />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="text-[12.5px] font-semibold text-(--ink)">Live</span>
          {mic ? (
            <span role="status" aria-label="Microphone on">
              <GlassPill className="h-[22px] px-2.5 text-[11px] font-semibold">Mic on</GlassPill>
            </span>
          ) : null}
          {status?.sharing ? (
            <span className="truncate text-[11.5px] text-(--ink-2)" aria-label="Sharing">
              Sharing: {status.sharing}
            </span>
          ) : null}
        </div>
        <div
          className={`truncate text-[11.5px] leading-4 ${
            failed ? 'text-[#E3365A] dark:text-[#FF5577]' : 'text-(--ink-2)'
          }`}
        >
          {detail}
        </div>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={live}
        aria-label="Live mode"
        disabled={local || !status}
        onClick={() => post({ type: 'live', on: !live })}
        className={`relative h-[22px] w-[38px] shrink-0 rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
          live ? 'bg-[#FF6233]' : 'bg-black/20 dark:bg-white/20'
        }`}
      >
        <motion.span
          animate={{ x: live ? 16 : 0 }}
          transition={reduce ? { duration: 0 } : KNOB}
          className="absolute top-[2px] left-[2px] size-[18px] rounded-full bg-white"
        />
      </button>
    </div>
  )
}

// ------------------------------------------------------------------ onboarding

const TABS = ['Agent', 'What is sent', 'Permissions', 'Voice']
const PAGES = ['Agent', 'What is sent', 'Permissions', 'Voice', 'Practice, optional']
const DEFAULT_TALK_KEYS: TalkKeyOption[] = [
  { id: 'ctrl+space', label: 'Ctrl+Space' },
  { id: 'ctrl+shift+space', label: 'Ctrl+Shift+Space' },
  { id: 'alt+space', label: 'Alt+Space' },
  { id: 'ctrl+alt+space', label: 'Ctrl+Alt+Space' },
  { id: 'f8', label: 'F8' },
  { id: 'f9', label: 'F9' },
]
const DEFAULT_CLOUD_VOICES = ['alloy', 'ash', 'coral', 'echo', 'fable', 'nova', 'onyx', 'sage', 'shimmer']
const DEFAULT_LIVE_PROVIDERS: LiveProviderInfo[] = [
  {
    name: 'Gemini Live',
    spec: 'gemini-live:gemini-4-live',
    vendor: 'gemini-live',
    key: 'GEMINI_API_KEY',
    note: 'Streams your voice and screen to Gemini Live. Uses your Gemini key.',
  },
  {
    name: 'OpenAI Realtime',
    spec: 'openai-realtime:gpt-realtime-2.1',
    vendor: 'openai-realtime',
    key: 'OPENAI_API_KEY',
    note: 'Streams your voice and screen to OpenAI Realtime. Uses your OpenAI key.',
  },
]

// The input modes, as on macOS: the demo is always a dry run; Drive moves
// the real pointer and keyboard, so it stays off until Allow Drive mode is on.
const MODES = [
  { id: 'dry-run', name: 'Dry run', note: 'Plans every step and posts nothing.' },
  { id: 'background', name: 'Background', note: "Acts through the Private app's own windows; your pointer and focus stay put. Choose a Private app to use it." },
  { id: 'drive', name: 'Drive', note: 'Moves your real pointer and types with your real keyboard. Press Esc twice to stop.' },
  { id: 'guide', name: 'Guide', note: 'Explains and points; it never acts.' },
]
const POINTER_SPEEDS = [
  { id: 'slow', name: 'Slow' },
  { id: 'normal', name: 'Normal' },
  { id: 'fast', name: 'Fast' },
]

// The providers a key or a local server can be set up for by hand: the
// API-key paths for Claude (Anthropic) and Antigravity (Gemini) land here,
// and so does every other provider Freefall offers, the ChatGPT plan included.
const MANUAL = ['OpenAI', 'Anthropic', 'Gemini', 'OpenRouter', 'DeepSeek', 'Local', 'ChatGPT plan']

const AGENT_ROWS: { id: string; name: string; line: string; button: string; pick: string }[] = [
  {
    id: 'codex',
    name: 'ChatGPT',
    line: 'Your ChatGPT plan through the Codex CLI. No API key.',
    button: 'Use ChatGPT',
    pick: 'ChatGPT plan',
  },
  {
    id: 'claude',
    name: 'Claude',
    line: 'Anthropic lets only its own apps use a Claude plan. Add an Anthropic API key instead.',
    button: 'Add Anthropic key',
    pick: 'Anthropic',
  },
  {
    id: 'antigravity',
    name: 'Antigravity',
    line: 'Freefall cannot use Antigravity yet. A Gemini API key works today.',
    button: 'Add Gemini key',
    pick: 'Gemini',
  },
]

/** "OpenAI", "OpenAI and Google", "OpenRouter, Google and OpenAI". */
function listNames(names: string[]): string {
  if (names.length === 0) return ''
  if (names.length === 1) return names[0]
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

type Choice = { name: string; spec: string; note: string }

/** The safety checker choices for the selected model (the same rule as the
 *  host and the brain: structured only when the provider has a key). */
function deciderChoices(info: OnboardingInfo | undefined, provider: string, model: string): Choice[] {
  const choices: Choice[] = [
    { name: 'Local (offline)', spec: 'local', note: 'Runs on this PC. No key, no network. Catches clear risks only.' },
  ]
  const p = info?.providers.find((x) => x.name === provider)
  if (p && p.key && !['Demo', 'Local', 'ChatGPT plan'].includes(p.name)) {
    const m = model.trim() || p.model
    choices.push({
      name: `Structured with ${p.name}`,
      spec: `structured:${p.vendor}:${m}`,
      note: `Asks the ${p.name} model you picked to answer with a risk score. Uses your ${p.name} key.`,
    })
  }
  choices.push({
    name: 'OpenAI Decisions',
    spec: 'openai:gpt-6-luna',
    note: 'A small OpenAI model checks each action before it runs.',
  })
  choices.push({
    name: 'Jev through OpenRouter',
    spec: 'jev:openrouter:typesafe/jev-1.14',
    note: "TypeSafe's Jev model, billed through OpenRouter.",
  })
  choices.push({ name: 'Jev (TypeSafe)', spec: 'jev', note: "TypeSafe's Jev directly." })
  return choices
}

function pillClass(on: boolean) {
  return `h-[28px] rounded-full px-3 text-[12.5px] font-semibold transition-colors ${
    on
      ? 'bg-[#FF6233] text-white'
      : 'bg-white/60 text-(--ink-2) hover:text-(--ink) dark:bg-white/10'
  }`
}

// ---------------------------------------------------------------- shortcuts
// The same rules as `clients/windows/src/tray.rs`: one key plus modifiers,
// Esc is kept for stopping, plain keys would fire while typing, and
// Windows' own shortcuts are refused (or warned about). The host checks
// them again before saving.

const SHORTCUT_KEYS = new Set([
  'space', 'tab', 'return', 'backspace', 'delete', 'insert', 'home', 'end', 'pageup', 'pagedown',
  'esc', 'up', 'down', 'left', 'right', 'pause', 'print', 'comma', 'period', 'slash', 'semicolon',
  'quote', 'bracketleft', 'bracketright', 'backslash', 'minus', 'equal', 'backquote',
  ...'abcdefghijklmnopqrstuvwxyz'.split(''),
  ...'0123456789'.split(''),
  ...Array.from({ length: 24 }, (_, i) => `f${i + 1}`),
])
const KEY_ALIASES: Record<string, string> = {
  escape: 'esc', enter: 'return', del: 'delete', ins: 'insert', pgup: 'pageup', page_up: 'pageup',
  pgdn: 'pagedown', page_down: 'pagedown', arrowup: 'up', uparrow: 'up', arrowdown: 'down',
  downarrow: 'down', arrowleft: 'left', leftarrow: 'left', arrowright: 'right', rightarrow: 'right',
  spacebar: 'space', ',': 'comma', '.': 'period', '/': 'slash', ';': 'semicolon', "'": 'quote',
  '[': 'bracketleft', ']': 'bracketright', '\\': 'backslash', '-': 'minus', '=': 'equal', '`': 'backquote',
}
const SYSTEM_SHORTCUTS: Record<string, { what: string; blocking: boolean }> = {
  'alt+tab': { what: 'the app switcher', blocking: true },
  'alt+shift+tab': { what: 'the app switcher', blocking: true },
  'alt+f4': { what: 'closing a window', blocking: true },
  'alt+esc': { what: 'switching windows', blocking: true },
  'win+space': { what: 'switching the keyboard input', blocking: false },
  'win+tab': { what: 'Task View', blocking: true },
  'win+d': { what: 'Show Desktop', blocking: true },
  'win+e': { what: 'File Explorer', blocking: true },
  'win+l': { what: 'Lock', blocking: true },
  'win+r': { what: 'Run', blocking: true },
  'win+s': { what: 'Search', blocking: true },
  'win+q': { what: 'Search', blocking: true },
  'win+i': { what: 'Settings', blocking: true },
  'win+x': { what: 'the Quick Link menu', blocking: true },
  'win+a': { what: 'Quick Settings', blocking: true },
  'win+shift+s': { what: 'Snipping Tool', blocking: true },
  'win+ctrl+d': { what: 'a new virtual desktop', blocking: true },
  'win+ctrl+left': { what: 'switching virtual desktops', blocking: true },
  'win+ctrl+right': { what: 'switching virtual desktops', blocking: true },
  'win+ctrl+f4': { what: 'closing a virtual desktop', blocking: true },
  'ctrl+shift+esc': { what: 'Task Manager', blocking: true },
  'ctrl+alt+delete': { what: 'the Windows security screen', blocking: true },
  'ctrl+alt+tab': { what: 'the app switcher', blocking: true },
  'ctrl+c': { what: 'Copy', blocking: true },
  'ctrl+v': { what: 'Paste', blocking: true },
  'ctrl+x': { what: 'Cut', blocking: true },
  'ctrl+z': { what: 'Undo', blocking: true },
  'ctrl+y': { what: 'Redo', blocking: true },
  'ctrl+shift+z': { what: 'Redo', blocking: true },
  'ctrl+a': { what: 'Select All', blocking: true },
  'ctrl+s': { what: 'Save', blocking: true },
  'ctrl+p': { what: 'Print', blocking: true },
  'ctrl+f': { what: 'Find', blocking: true },
  'ctrl+n': { what: 'New', blocking: true },
  'ctrl+shift+n': { what: 'a new window', blocking: true },
  'ctrl+o': { what: 'Open', blocking: true },
  'ctrl+t': { what: 'New Tab', blocking: true },
  'ctrl+shift+t': { what: 'Reopen Tab', blocking: true },
  'ctrl+w': { what: 'Close Tab', blocking: true },
  'ctrl+shift+w': { what: 'Close Window', blocking: true },
  'ctrl+backspace': { what: 'deleting a word', blocking: true },
  'ctrl+delete': { what: 'deleting a word', blocking: true },
  'alt+print': { what: 'copying the window picture', blocking: true },
  print: { what: 'copying the screen', blocking: true },
}

/** "win+shift+space" -> "win+shift+space" (canonical), or null. */
function canonicalShortcut(combo: string): string | null {
  let win = false, ctrl = false, alt = false, shift = false
  let key = ''
  for (const raw of combo.split('+')) {
    const t = raw.trim().toLowerCase()
    if (!t) return null
    if (['win', 'windows', 'cmd', 'meta', 'super', 'rightwin'].includes(t)) win = true
    else if (['control', 'ctrl', 'rightctrl', 'rightcontrol'].includes(t)) ctrl = true
    else if (['alt', 'option', 'rightalt', 'rightoption'].includes(t)) alt = true
    else if (['shift', 'rightshift'].includes(t)) shift = true
    else {
      if (key) return null
      const k = KEY_ALIASES[t] ?? t
      if (!SHORTCUT_KEYS.has(k)) return null
      key = k
    }
  }
  if (!key) return null
  return [win ? 'win' : null, ctrl ? 'ctrl' : null, alt ? 'alt' : null, shift ? 'shift' : null, key]
    .filter(Boolean)
    .join('+')
}

function shortcutKeyLabel(key: string): string {
  if (key === 'space') return 'Space'
  if (key === 'pageup') return 'Page Up'
  if (key === 'pagedown') return 'Page Down'
  if (key.length === 1 && key >= 'a' && key <= 'z') return key.toUpperCase()
  return key.charAt(0).toUpperCase() + key.slice(1)
}

function shortcutLabel(combo: string | null | undefined): string {
  const c = combo ? canonicalShortcut(combo) : null
  if (!c) return 'None'
  const parts = c.split('+')
  const key = parts.pop()!
  const mods = parts.map((m) => (m === 'win' ? 'Win' : m === 'ctrl' ? 'Ctrl' : m === 'alt' ? 'Alt' : 'Shift'))
  return [...mods, shortcutKeyLabel(key)].join('+')
}

function shortcutWords(combo: string | null | undefined): string {
  const c = combo ? canonicalShortcut(combo) : null
  if (!c) return 'None'
  const parts = c.split('+')
  const key = parts.pop()!
  const mods = parts.map((m) => (m === 'win' ? 'Windows' : m === 'ctrl' ? 'Control' : m === 'alt' ? 'Alt' : 'Shift'))
  const all = [...mods, shortcutKeyLabel(key)]
  return all.length === 1 ? all[0] : `${all.slice(0, -1).join(', ')} and ${all[all.length - 1]}`
}

function shortcutConflict(combo: string, others: (string | null | undefined)[]): { message: string; blocking: boolean } | null {
  const c = canonicalShortcut(combo)
  if (!c) return { message: 'That shortcut is not one Freefall offers.', blocking: true }
  const parts = c.split('+')
  const key = parts[parts.length - 1]
  const mods = parts.slice(0, -1)
  const label = shortcutLabel(c)
  if (key === 'esc') {
    return { message: 'Esc is kept for stopping: Esc twice always stops everything.', blocking: true }
  }
  if (others.some((o) => o && canonicalShortcut(o) === c)) {
    return { message: `${label} is already a Freefall shortcut. Each one needs its own keys.`, blocking: true }
  }
  const functionKey = /^f([1-9]|1[0-9]|2[0-4])$/.test(key)
  if (!mods.some((m) => m === 'ctrl' || m === 'alt' || m === 'win') && !functionKey) {
    return { message: 'Add Ctrl, Alt or Win so normal typing never triggers it.', blocking: true }
  }
  const known = SYSTEM_SHORTCUTS[c]
  if (known) return { message: `${label} is used by Windows for ${known.what}.`, blocking: known.blocking }
  return null
}

function keyFromEvent(event: KeyboardEvent): string | null {
  const code = event.code
  if (/^Key[A-Z]$/.test(code)) return code.slice(3).toLowerCase()
  if (/^Digit[0-9]$/.test(code)) return code.slice(5)
  if (/^Numpad[0-9]$/.test(code)) return code.slice(6)
  if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) return code.toLowerCase()
  const map: Record<string, string> = {
    Space: 'space', Tab: 'tab', Enter: 'return', Backspace: 'backspace', Delete: 'delete', Insert: 'insert',
    Home: 'home', End: 'end', PageUp: 'pageup', PageDown: 'pagedown', Escape: 'esc', ArrowUp: 'up',
    ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right', Pause: 'pause', PrintScreen: 'print',
    Comma: 'comma', Period: 'period', Slash: 'slash', Semicolon: 'semicolon', Quote: 'quote',
    BracketLeft: 'bracketleft', BracketRight: 'bracketright', Backslash: 'backslash', Minus: 'minus',
    Equal: 'equal', Backquote: 'backquote',
  }
  return map[code] ?? null
}

/** Shows a shortcut and records a new one: press Change, then the keys.
 *  Esc cancels; a shortcut Windows or Freefall already uses is refused
 *  with the reason. Clearable shortcuts can be removed (open, stop). */
function ShortcutRecorder({
  id,
  label,
  value,
  others,
  clearable,
  onChange,
}: {
  id: string
  label: string
  value: string | null
  others: (string | null | undefined)[]
  clearable: boolean
  onChange: (combo: string | null) => void
}) {
  const [recording, setRecording] = useState(false)
  const [problem, setProblem] = useState<{ message: string; blocking: boolean } | null>(null)
  useEffect(() => {
    if (!recording) return
    const onKey = (event: KeyboardEvent) => {
      event.preventDefault()
      event.stopPropagation()
      if (event.key === 'Escape' && !event.ctrlKey && !event.shiftKey && !event.altKey && !event.metaKey) {
        setRecording(false)
        return
      }
      if (['Shift', 'Control', 'Alt', 'Meta', 'OS'].includes(event.key)) return
      const key = keyFromEvent(event)
      if (!key) return
      const mods = [
        event.metaKey ? 'win' : null,
        event.ctrlKey ? 'ctrl' : null,
        event.altKey ? 'alt' : null,
        event.shiftKey ? 'shift' : null,
      ].filter(Boolean)
      const combo = [...mods, key].join('+')
      const conflict = shortcutConflict(combo, others)
      setProblem(conflict)
      if (!(conflict?.blocking ?? false)) onChange(combo)
      setRecording(false)
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [recording, others, onChange])
  const current = problem ?? (value ? shortcutConflict(value, others) : null)
  const blocking = current?.blocking ?? false
  return (
    <div className="flex flex-col gap-1" id={id}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-[12.5px] text-(--ink)">{label}</span>
        <div className="flex items-center gap-1.5">
          <kbd
            aria-live="polite"
            className="flex h-[28px] min-w-[56px] items-center justify-center rounded-lg border border-black/10 bg-white/55 px-2.5 font-sans text-[12px] font-semibold text-(--ink) dark:border-white/15 dark:bg-white/10"
          >
            {recording ? 'Press keys…' : shortcutLabel(value)}
          </kbd>
          <GlassButton
            size="sm"
            onClick={() => {
              if (recording) {
                setRecording(false)
              } else {
                setProblem(null)
                setRecording(true)
              }
            }}
            aria-label={`${recording ? 'Cancel recording for' : 'Change'} ${label}`}
          >
            {recording ? 'Cancel' : 'Change'}
          </GlassButton>
          {clearable && value && !recording ? (
            <GlassButton
              size="sm"
              onClick={() => {
                setProblem(null)
                onChange(null)
              }}
              aria-label={`Remove ${label} shortcut`}
            >
              Remove
            </GlassButton>
          ) : null}
        </div>
      </div>
      {current ? (
        <span
          role="alert"
          className={`text-right text-[11.5px] leading-4 ${blocking ? 'text-[#E3365A] dark:text-[#FF5577]' : 'text-[#B26A00] dark:text-[#FFBB55]'}`}
        >
          {current.message}
        </span>
      ) : null}
      <span className="sr-only" aria-label={`${label} shortcut: ${shortcutWords(value)}`} />
    </div>
  )
}

// ------------------------------------------------------- history and steps

function stepTotalMs(s: StepInfo): number {
  return [s.see, s.send, s.think, s.act, s.app, s.check]
    .map((v) => (typeof v === 'number' && Number.isFinite(v) ? v : 0))
    .reduce((a, b) => a + b, 0)
}

function formatSeconds(ms: number): string {
  return `${(ms / 1000).toFixed(1)} s`
}

function formatClock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

function agoLabel(ms: number): string {
  const secs = Math.max(1, Math.floor((Date.now() - ms) / 1000))
  if (secs < 3600) return `${Math.max(1, Math.floor(secs / 60))} m`
  if (secs < 86400) return `${Math.floor(secs / 3600)} h`
  return new Date(ms).toLocaleDateString(undefined, { weekday: 'short' })
}

function taskDurationMs(t: TaskInfo): number {
  return Math.max(0, (t.ended ?? Date.now()) - t.started)
}

function TaskGlyph({ state, landed }: { state?: string; landed?: boolean }) {
  const ok = state === 'done' || landed === true
  const active = state === 'active'
  return (
    <span
      aria-hidden
      className={`grid size-[18px] shrink-0 place-items-center rounded-full border text-[10px] font-bold ${
        ok
          ? 'border-[#16A36A]/50 bg-[#16A36A]/15 text-[#0E7A50] dark:text-[#5CE0A8]'
          : active
            ? 'border-[#FF6233]/50 bg-[#FF6233]/15 text-[#FF6233]'
            : 'border-[#E3365A]/40 bg-[#E3365A]/10 text-[#E3365A] dark:text-[#FF5577]'
      }`}
    >
      {ok ? '✓' : active ? '●' : '×'}
    </span>
  )
}

/** The active task's completed steps, with each step's clocks, and Stop. */
function NowSection({ status }: { status?: Status }) {
  const steps = status?.steps ?? []
  if (status?.phase !== 'running' && steps.length === 0) return null
  return (
    <section aria-label="Active steps" className="mb-3">
      <div className="mb-1.5 flex items-center justify-between">
        <h2 className="text-[12px] font-semibold tracking-[0.06em] text-(--ink-2) uppercase">Now</h2>
        <div className="flex items-center gap-2">
          <span className="max-w-[240px] truncate text-[12px] font-semibold text-(--ink)">
            {status?.task || 'Working'}
          </span>
          <button
            type="button"
            onClick={() => post({ type: 'stop' })}
            aria-label="Stop task"
            className="h-[24px] rounded-full border border-black/15 bg-white/55 px-2.5 text-[11.5px] font-semibold text-(--ink) outline-none hover:bg-white/80 focus-visible:ring-2 focus-visible:ring-[#3291FF] dark:border-white/20 dark:bg-white/10"
          >
            ■ Stop
          </button>
        </div>
      </div>
      {steps.length === 0 ? (
        <p className="text-[12px] text-(--ink-3)">No steps yet.</p>
      ) : (
        <ol className="flex flex-col" aria-label="Active steps list">
          {steps.map((s) => (
            <li
              key={s.id}
              className="flex h-[26px] items-center gap-2"
              aria-label={`${s.status} step, ${s.text}, ${formatSeconds(stepTotalMs(s))}`}
            >
              <TaskGlyph state={s.ok === false ? 'failed' : 'done'} />
              <span className="min-w-0 flex-1 truncate text-[12.5px] text-(--ink)">{s.text || s.line}</span>
              {stepTotalMs(s) > 0 ? (
                <span className="text-[11.5px] text-(--ink-3)">{formatSeconds(stepTotalMs(s))}</span>
              ) : null}
            </li>
          ))}
        </ol>
      )}
      <div className="mt-2 h-px bg-black/10 dark:bg-white/10" />
    </section>
  )
}

/** The latest finished tasks (at most 3) with See all. */
function RecentSection({ status }: { status?: Status }) {
  const recent = status?.recent ?? []
  return (
    <section aria-label="Recent tasks" className="mt-3">
      <div className="mb-1 flex items-center justify-between">
        <h2 className="text-[12px] font-semibold tracking-[0.06em] text-(--ink-2) uppercase">Recent</h2>
        <button
          type="button"
          onClick={() => post({ type: 'history' })}
          aria-label="See all tasks in History"
          className="rounded px-1 text-[11.5px] font-semibold text-[#FF6233] outline-none hover:underline focus-visible:ring-2 focus-visible:ring-[#3291FF]"
        >
          See all
        </button>
      </div>
      {recent.length === 0 ? (
        <p className="h-[26px] text-[12px] leading-[26px] text-(--ink-2)">Nothing yet. Ask for something above.</p>
      ) : (
        <ul aria-label="Recent task list">
          {recent.map((t) => (
            <li
              key={t.id}
              className="flex h-[26px] items-center gap-2"
              aria-label={`${t.state === 'done' ? 'Done' : 'Stopped'}: ${t.title}, ${formatSeconds(taskDurationMs(t))}, ${agoLabel(t.started)} ago`}
            >
              <TaskGlyph landed={t.state === 'done'} />
              <span className="min-w-0 flex-1 truncate text-[12px] text-(--ink)">{t.title}</span>
              <span className="text-[11.5px] text-(--ink-3)">{formatClock(taskDurationMs(t))}</span>
              <span className="w-[34px] text-right text-[11px] text-(--ink-3)">{agoLabel(t.started)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/** What the active task and Recent panels hold, inside the status summary
 *  panel where the page can scroll them. */
function TaskPanels({ status }: { status?: Status }) {
  return (
    <div className="mt-3">
      <NowSection status={status} />
      <RecentSection status={status} />
    </div>
  )
}

function Onboarding({
  firstRun,
  info,
  initialMemory,
  initialNotes,
  initialOpenNote,
  initialShortcutNote,
}: {
  firstRun: string
  info?: OnboardingInfo
  initialMemory?: MemoryInfo
  initialNotes?: NotesAnswer
  initialOpenNote?: string | null
  initialShortcutNote?: string | null
}) {
  const [page, setPage] = useState(0)
  const [provider, setProvider] = useState(info?.provider ?? 'OpenRouter')
  const [model, setModel] = useState(info?.model ?? '')
  const [decider, setDecider] = useState(info?.decider ?? 'local')
  const [stt, setStt] = useState(info?.stt ?? '')
  const [voice, setVoice] = useState(info?.voice ?? false)
  const [talkKey, setTalkKey] = useState(info?.talk_key ?? 'ctrl+space')
  const [openKey, setOpenKey] = useState<string | null>(
    info && info.open_key !== undefined ? info.open_key : 'win+shift+space',
  )
  const [stopKey, setStopKey] = useState<string | null>(info?.stop_key ?? null)
  const [memory, setMemory] = useState(info?.memory ?? true)
  const [updateDaily, setUpdateDaily] = useState(info?.update_daily ?? false)
  const [webDom, setWebDom] = useState(info?.web_dom ?? false)
  const [ocr, setOcr] = useState(info?.ocr ?? false)
  const [setOfMark, setSetOfMark] = useState(info?.set_of_mark ?? false)
  const [microphone, setMicrophone] = useState(info?.microphone ?? '')
  const [voiceEngine, setVoiceEngine] = useState(info?.voice_engine ?? 'system')
  const [voiceName, setVoiceName] = useState(info?.voice_name ?? '')
  const [speech, setSpeech] = useState<SpeechInfo | undefined>(info?.speech)
  const [liveProvider, setLiveProvider] = useState(info?.live_provider ?? 'gemini-live:gemini-4-live')
  const [tunnel, setTunnel] = useState(info?.tunnel ?? '')
  const [tunnelToken, setTunnelToken] = useState('')
  const [tunnelSaved, setTunnelSaved] = useState(Boolean(info?.tunnelSaved))
  const [display, setDisplay] = useState(info?.display ?? 1)
  const [privateApp, setPrivateApp] = useState(info?.private ?? '')
  const [mode, setMode] = useState(info?.mode ?? 'dry-run')
  const [drive, setDrive] = useState(Boolean(info?.drive))
  const [confirm, setConfirm] = useState(info?.confirm ?? true)
  const [countdown, setCountdown] = useState(info?.countdown ?? 3)
  const [pointerSpeed, setPointerSpeed] = useState(info?.pointer_speed ?? 'normal')
  const [drawings, setDrawings] = useState(info?.drawings ?? true)
  const [drawingsVisible, setDrawingsVisible] = useState(info?.drawings_visible ?? true)
  const [accepted, setAccepted] = useState<string[] | null>(info?.accepted ?? null)
  const [keysSaved, setKeysSaved] = useState<string[]>(info?.keysSaved ?? [])
  const [checks, setChecks] = useState<CheckReport | undefined>(undefined)
  const [checksProblem, setChecksProblem] = useState('')
  const [checking, setChecking] = useState(true)
  const [tick, setTick] = useState(0)
  const [keyText, setKeyText] = useState('')
  const [keyNote, setKeyNote] = useState('')
  const [replacingKey, setReplacingKey] = useState(false)
  const [manualOpen, setManualOpen] = useState(false)
  const [memoryTasks, setMemoryTasks] = useState<string[]>(initialMemory?.tasks ?? [])
  const [memoryPreferences, setMemoryPreferences] = useState<string[]>(initialMemory?.preferences ?? [])
  const [notes, setNotes] = useState<NotesAnswer>(
    initialNotes ?? { ok: true, error: null, app: null, apps: {}, enabled: true },
  )
  const [notesWorking, setNotesWorking] = useState(false)
  const [noteApp, setNoteApp] = useState('')
  const [noteText, setNoteText] = useState('')
  const [removeNotesApp, setRemoveNotesApp] = useState<string | null>(null)
  const pendingNoteAdd = useRef(false)
  const [openNote, setOpenNote] = useState<string | null>(initialOpenNote ?? null)
  const [shortcutNote, setShortcutNote] = useState<string | null>(initialShortcutNote ?? null)
  const [error, setError] = useState('')
  const reduce = useReducedMotion()

  // The page may load before the host's catalog arrives; take it once.
  const synced = useRef(false)
  useEffect(() => {
    if (!info || synced.current) return
    synced.current = true
    setProvider(info.provider)
    setModel(info.model)
    setDecider(info.decider)
    setStt(info.stt)
    setVoice(info.voice)
    setTalkKey(info.talk_key ?? 'ctrl+space')
    setMicrophone(info.microphone ?? '')
    setVoiceEngine(info.voice_engine ?? 'system')
    setVoiceName(info.voice_name ?? '')
    setSpeech(info.speech)
    setLiveProvider(info.live_provider ?? 'gemini-live:gemini-4-live')
    setTunnel(info.tunnel)
    setTunnelSaved(Boolean(info.tunnelSaved))
    setDisplay(info.display ?? 1)
    setPrivateApp(info.private ?? '')
    setMode(info.mode ?? 'dry-run')
    setDrive(Boolean(info.drive))
    setConfirm(info.confirm ?? true)
    setCountdown(Math.min(10, Math.max(1, info.countdown ?? 3)))
    setPointerSpeed(info.pointer_speed ?? 'normal')
    setDrawings(info.drawings ?? true)
    setDrawingsVisible(info.drawings_visible ?? true)
    setOpenKey(info.open_key === undefined ? 'win+shift+space' : info.open_key)
    setStopKey(info.stop_key ?? null)
    setOpenNote(info.openNote ?? null)
    setShortcutNote(info.shortcutNote ?? null)
    setMemory(info.memory ?? true)
    setUpdateDaily(info.update_daily ?? false)
    setWebDom(info.web_dom ?? false)
    setOcr(info.ocr ?? false)
    setSetOfMark(info.set_of_mark ?? false)
    setAccepted(info.accepted)
    setKeysSaved(info.keysSaved)
  }, [info])

  const checkKey = `${provider}|${model}|${decider}|${stt}|${voice ? 1 : 0}|${talkKey}|${openKey ?? ''}|${stopKey ?? ''}|${memory ? 1 : 0}|${microphone}|${voiceEngine}|${voiceName}|${liveProvider}|${display}|${privateApp}|${mode}|${drive ? 1 : 0}|${confirm ? 1 : 0}|${countdown}|${pointerSpeed}|${drawings ? 1 : 0}|${drawingsVisible ? 1 : 0}|${webDom ? 1 : 0}|${ocr ? 1 : 0}|${setOfMark ? 1 : 0}`
  const checkKeyRef = useRef(checkKey)
  checkKeyRef.current = checkKey

  // Ask the host for the setup check (agent CLIs, cloudflared, permissions
  // and the disclosure) for the current choices, a moment after a change.
  useEffect(() => {
    if (!info) return
    const id = window.setTimeout(() => {
      setChecking(true)
      post({
        type: 'check',
        key: checkKey,
        settings: {
          provider,
          model,
          decider,
          stt,
          voice,
          talk_key: talkKey,
          open_key: openKey,
          stop_key: stopKey,
          memory,
          update_daily: updateDaily,
          web_dom: webDom,
          ocr,
          set_of_mark: setOfMark,
          microphone,
          voice_engine: voiceEngine,
          voice_name: voiceName,
          live_provider: liveProvider,
          display,
          private: privateApp,
          mode,
          drive,
          confirm,
          countdown,
          pointer_speed: pointerSpeed,
          drawings,
          drawings_visible: drawingsVisible,
        },
      })
    }, 250)
    return () => window.clearTimeout(id)
  }, [info, checkKey, tick])

  useEffect(() => {
    const onMessage = (message: Received) => {
      if (message.checksFor !== undefined) {
        if (message.checksFor === checkKeyRef.current) {
          setChecking(false)
          if (message.checks) {
            setChecks(message.checks)
            setChecksProblem('')
          } else {
            setChecksProblem(message.checksError ?? 'The setup check failed.')
          }
        } else {
          // An answer for an older selection: ask again for the current one.
          setTick((n) => n + 1)
        }
      }
      if (message.keySaved) {
        const saved = message.keySaved
        if (saved.ok) {
          setKeysSaved((list) => (list.includes(saved.account) ? list : [...list, saved.account]))
          setKeyNote('')
          setKeyText('')
          setReplacingKey(false)
          setTick((n) => n + 1)
        } else {
          setKeyNote(saved.error ?? 'The key could not be saved.')
        }
      }
      if (message.error !== undefined) setError(message.error)
      if (message.speech) setSpeech(message.speech)
      if (message.speechInstalled) {
        // A download that finished ready becomes the model to use.
        setStt(message.speechInstalled)
        setTick((n) => n + 1)
      }
      if (message.memory) {
        setMemoryTasks(message.memory.tasks)
        setMemoryPreferences(message.memory.preferences)
      }
      if (message.openNote !== undefined) setOpenNote(message.openNote)
      if (message.shortcutNote !== undefined) setShortcutNote(message.shortcutNote)
      if (message.notes) {
        setNotes(message.notes)
        setNotesWorking(false)
        if (pendingNoteAdd.current && message.notes.ok) {
          setNoteText('')
          pendingNoteAdd.current = false
        } else if (!message.notes.ok) {
          pendingNoteAdd.current = false
        }
      }
    }
    listeners.add(onMessage)
    return () => {
      listeners.delete(onMessage)
    }
  }, [])

  // Read what speech models are on disk each time the Voice page opens.
  useEffect(() => {
    if (page === 3 && info) post({ type: 'speech', action: 'status' })
  }, [page, info])

  // The per-app notes and the memory entries are read when the setup page
  // that shows them opens; the brain's notes command runs in the background.
  useEffect(() => {
    if (page === 1 && info) {
      post({ type: 'notes', action: 'list' })
      post({ type: 'memory', action: 'refresh' })
    }
  }, [page, info])

  const disclosure = checks?.disclosure
  const fresh = !checking && Boolean(disclosure)
  const recips = disclosure?.recipients ?? []
  const covered = fresh && accepted !== null && recips.every((r) => accepted.includes(r))
  // The brain's check does not know what this page already accepted, so the
  // page works out who is new against its own accepted list.
  const unaccepted = accepted === null ? recips : recips.filter((r) => !accepted.includes(r))
  const newLine =
    accepted !== null && unaccepted.length > 0 ? `New since you last agreed: ${listNames(unaccepted)}.` : null
  const choices = deciderChoices(info, provider, model)
  const current = info?.providers.find(
    (p) => p.name === provider || provider.toLowerCase().startsWith(`${p.vendor}:`),
  )
  const agentState = checks?.agents ?? {}
  const signedIn = AGENT_ROWS.filter((r) => agentState[r.id] === 'signed-in')
  const agentsChecking = checking && !checks
  const providerKey = current?.key ?? null
  const keyIsSaved = providerKey !== null && keysSaved.includes(providerKey)
  const dataLine = !fresh
    ? 'Checking what is sent…'
    : recips.length > 0
      ? `Data goes to ${listNames(recips)}`
      : 'Data stays on this PC'

  // A decider that no longer matches the selected provider falls back to local.
  useEffect(() => {
    if (info && !choices.some((c) => c.spec === decider)) setDecider('local')
  }, [info, provider, model, decider])

  const pickProvider = (name: string) => {
    setProvider(name)
    setModel('')
    setKeyText('')
    setKeyNote('')
    setReplacingKey(false)
    setError('')
    if (!deciderChoices(info, name, '').some((c) => c.spec === decider)) setDecider('local')
  }

  const useAgent = (pick: string) => {
    pickProvider(pick)
    if (pick !== 'ChatGPT plan') setManualOpen(true)
  }

  const pickDisplay = (id: number) => {
    setDisplay(id)
    setPrivateApp('')
    setError('')
  }

  const pickPrivate = (name: string) => {
    setPrivateApp(name)
    setError('')
  }

  const pickMode = (next: string) => {
    if (next === 'drive' && !drive) return
    setMode(next)
    setError('')
  }

  const pickDrive = (on: boolean) => {
    setDrive(on)
    if (!on && mode === 'drive') setMode('dry-run')
    setError('')
  }

  const saveKey = () => {
    if (!providerKey || !keyText.trim()) return
    setKeyNote('Saving…')
    post({ type: 'saveKey', account: providerKey, key: keyText })
  }

  const acceptDisclosure = () => {
    if (!fresh || covered) return
    setAccepted((before) => Array.from(new Set([...(before ?? []), ...recips])))
    setError('')
  }

  // Back is always fine; the disclosure tab can be read at any time, and the
  // steps past it open once the disclosure is accepted.
  const goTab = (index: number) => {
    if (index <= page || index === 1 || (index >= 2 && covered)) {
      setError('')
      setPage(index)
    }
  }

  const finish = () => {
    if (!covered) return
    const settings = {
      provider,
      model,
      decider,
      stt,
      voice,
      talk_key: talkKey,
      open_key: openKey,
      stop_key: stopKey,
      memory,
      update_daily: updateDaily,
      web_dom: webDom,
      ocr,
      set_of_mark: setOfMark,
      microphone,
      voice_engine: voiceEngine,
      voice_name: voiceName,
      live_provider: liveProvider,
      tunnel,
      display,
      private: privateApp,
      mode,
      drive,
      confirm,
      countdown,
      pointer_speed: pointerSpeed,
      drawings,
      drawings_visible: drawingsVisible,
      ...(tunnel.trim() && tunnelToken.trim() ? { tunnelToken } : {}),
      accepted: accepted ?? [],
    }
    post({ type: 'continue', settings })
  }

  const goForward = () => {
    if (page < 4) {
      if (page === 1 && !covered) return
      setError('')
      setPage(page + 1)
      return
    }
    finish()
  }

  const canContinue = page === 1 || page === 4 ? covered : true

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (target?.closest('button') || target?.closest('input')) return
      if (event.key === 'Escape') post({ type: 'quit' })
      else if (event.key === 'Enter') goForward()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (!info && !firstRun) {
    return (
      <Stage height={760}>
        <Scene tone={tone} />
        <GlassStyles />
        <div className="relative z-10 flex h-full w-full items-center justify-center">
          <span className="text-[15px] text-(--ink-2)">Starting Freefall…</span>
        </div>
      </Stage>
    )
  }

  // Centre of each provider pill of the hero (logical px of the 800×760 window).
  const heroPills: [string, number, number][] = [
    ['Local', 400, 34],
    ['OpenRouter', 168, 82],
    ['Anthropic', 560, 76],
    ['OpenAI', 280, 142],
    ['Gemini', 600, 142],
  ]

  const talkKeys = info?.talk_keys?.length ? info.talk_keys : DEFAULT_TALK_KEYS
  const talkKeyLabel = shortcutLabel(talkKey)
  const microphones = info?.microphones ?? []
  const voices = info?.voices ?? []
  const cloudVoices = info?.cloud_voices?.length ? info.cloud_voices : DEFAULT_CLOUD_VOICES
  const speechModels = speech?.models ?? []
  const liveProviders = info?.live_providers?.length ? info.live_providers : DEFAULT_LIVE_PROVIDERS
  const isLocalStt = stt === 'whisper-local' || speechModels.some((m) => m.id === stt)
  const cloudSpeech = !isLocalStt
  const noteApps = Array.from(
    new Set(
      (info?.apps ?? [])
        .map((a) => a.trim())
        .filter((a) => a && a.toLowerCase().replace(/\.exe$/, '') !== 'freefall-tray'),
    ),
  ).sort((a, b) => a.localeCompare(b))
  const noteAppNames = Object.keys(notes.apps).sort((a, b) => a.localeCompare(b))
  const memoryEmpty = memoryTasks.length === 0 && memoryPreferences.length === 0
  const addNote = () => {
    if (notesWorking || !noteApp || !noteText.trim()) return
    pendingNoteAdd.current = true
    setNotesWorking(true)
    post({ type: 'notes', action: 'add', app: noteApp, note: noteText })
  }
  const removeNoteApp = (app: string) => {
    if (notesWorking) return
    setNotesWorking(true)
    post({ type: 'notes', action: 'remove', app })
  }
  const removeSpeechModel = (id: string) => {
    if (stt === id) setStt('')
    post({ type: 'speech', action: 'remove', model: id })
  }

  return (
    <Stage height={760}>
      <Scene tone={tone} />
      <GlassStyles />
      <div className="relative z-10 h-full w-full">
        <div className="absolute top-0 left-0 h-[210px] w-[800px]" {...drag(post)}>
          <Droplet size={60} className="absolute top-[108px] left-[370px]" />
          {heroPills.map(([name, cx, cy]) => (
            <GlassPill
              key={name}
              style={{ left: cx, top: cy }}
              className="absolute h-8 -translate-x-1/2 -translate-y-1/2 px-4 text-[13px]"
            >
              {name}
            </GlassPill>
          ))}
        </div>
        <Droplet size={24} className="absolute top-[230px] left-[40px]" />
        <span className="absolute top-[228px] left-[76px] text-[20px] leading-[28px] font-semibold text-(--ink)">
          Freefall
        </span>
        <GlassPill className="absolute top-[228px] right-[40px] h-[32px] gap-0 p-1 text-[12px] font-semibold">
          {TABS.map((name, i) => (
            <button
              key={name}
              type="button"
              onClick={() => goTab(i)}
              className={`relative h-[24px] rounded-full px-3 transition-colors ${
                i === page ? 'text-white' : 'text-(--ink-2) hover:text-(--ink)'
              }`}
            >
              {/* One lens for the selected tab: Motion slides it between the tabs on a spring. */}
              {i === page ? (
                <motion.span
                  layoutId="onboarding-tab"
                  transition={reduce ? { duration: 0 } : LENS}
                  className="absolute inset-0 rounded-full bg-[#FF6233]"
                />
              ) : null}
              <span className="relative z-10">{name}</span>
            </button>
          ))}
        </GlassPill>
        {/* The page's title and line arrive on a spring, out of the kit's swap blur. */}
        <motion.div
          key={`title-${page}`}
          initial={reduce ? false : { opacity: 0, y: 6, filter: 'blur(3px)' }}
          animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
          transition={
            reduce
              ? { duration: 0 }
              : {
                  y: SLIDE,
                  opacity: { duration: 0.38, ease: [0.2, 0.8, 0.2, 1] },
                  filter: { duration: 0.38, ease: [0.2, 0.8, 0.2, 1] },
                }
          }
          className="absolute top-[276px] left-[40px] w-[720px]"
        >
          <h1 className="text-[26px] leading-[34px] font-semibold text-(--ink)">{PAGES[page]}</h1>
          <p className="mt-1.5 text-[14px] leading-5 text-(--ink-2)">
            {page === 0
              ? 'Pick the model that plans and checks what Freefall does. Nothing is captured or sent yet.'
              : page === 1
                ? 'Nothing leaves your PC until you choose Continue.'
                : page === 2
                  ? 'What Windows lets Freefall do. There are no permission prompts to wait for.'
                  : page === 3
                    ? 'Spoken replies stay off unless you turn them on.'
                    : 'Try Freefall before you send anything real.'}
          </p>
        </motion.div>
        <motion.div
          key={`page-${page}`}
          initial={reduce ? false : { opacity: 0, filter: 'blur(3px)' }}
          animate={{ opacity: 1, filter: 'blur(0px)' }}
          transition={
            reduce
              ? { duration: 0 }
              : { opacity: { duration: 0.38, ease: [0.2, 0.8, 0.2, 1] }, filter: { duration: 0.38, ease: [0.2, 0.8, 0.2, 1] } }
          }
          className={`${PANEL} absolute top-[352px] left-[40px] h-[312px] w-[720px] min-h-0 overflow-y-auto px-5 py-4`}
        >
          {page === 0 ? (
            <div className="flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <h2 className="text-[14px] font-semibold text-(--ink)">Signed in on this PC</h2>
                <GlassButton size="sm" onClick={() => setTick((n) => n + 1)}>
                  Check again
                </GlassButton>
              </div>
              {agentsChecking ? (
                <p className="text-[13px] leading-5 text-(--ink-2)">Looking for agents signed in on this PC…</p>
              ) : checksProblem ? (
                <p className="text-[13px] leading-5 text-(--ink-2)">{checksProblem}</p>
              ) : signedIn.length === 0 ? (
                <p className="text-[13px] leading-5 text-(--ink-2)">
                  No signed-in agent found on this PC. Set one up below, or pick the Demo model.
                </p>
              ) : (
                <div className="flex flex-col">
                  {signedIn.map((row) => (
                    <div
                      key={row.id}
                      className="flex items-center gap-3 border-b border-black/10 py-2 last:border-b-0 dark:border-white/10"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="text-[13.5px] font-semibold text-(--ink)">
                          {row.name}{' '}
                          <span className="font-normal text-(--ink-2)">· signed in on this PC</span>
                        </div>
                        <div className="text-[12px] leading-4 text-(--ink-2)">{row.line}</div>
                      </div>
                      <GlassButton size="sm" onClick={() => useAgent(row.pick)}>
                        {row.button}
                      </GlassButton>
                    </div>
                  ))}
                </div>
              )}
              <p className="text-[11.5px] leading-4 text-(--ink-3)">
                Freefall only asks each tool whether it is signed in. It never opens their sign-in files.
              </p>

              <div className="flex items-center justify-between">
                <button
                  type="button"
                  onClick={() => setManualOpen((open) => !open)}
                  className="text-[13px] font-semibold text-(--ink-2) hover:text-(--ink)"
                >
                  {manualOpen ? '▾ Configure manually' : '▸ Configure manually'}
                </button>
                <button
                  type="button"
                  onClick={() => pickProvider('Demo')}
                  className="text-[12.5px] font-semibold text-[#FF6233]"
                >
                  Just looking? Use the Demo model
                </button>
              </div>

              {manualOpen ? (
                <div className="flex flex-col gap-2">
                  <div className="flex flex-wrap gap-1.5">
                    {MANUAL.map((name) => (
                      <button key={name} type="button" onClick={() => pickProvider(name)} className={pillClass(provider === name)}>
                        {name}
                      </button>
                    ))}
                  </div>
                  {provider === 'Local' ? (
                    <p className="text-[12px] leading-4 text-(--ink-2)">
                      Ollama on this PC. No key, no cloud. Install Ollama and pull the model once; Freefall never
                      downloads it for you.
                    </p>
                  ) : provider === 'ChatGPT plan' ? (
                    <p className="text-[12px] leading-4 text-(--ink-2)">
                      Runs your own Codex CLI (codex login). No API key.
                    </p>
                  ) : provider === 'Demo' ? (
                    <p className="text-[12px] leading-4 text-(--ink-2)">
                      Demo runs on this PC and never acts. It shows a plan and where it would act. Pick a real model
                      to get work done.
                    </p>
                  ) : current?.key ? (
                    keyIsSaved && !replacingKey ? (
                      <div className="flex items-center gap-2">
                        <GlassPill className="h-[26px] px-3 text-[12px]">
                          Key saved in Windows Credential Manager
                        </GlassPill>
                        <GlassButton size="sm" onClick={() => setReplacingKey(true)}>
                          Replace
                        </GlassButton>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2">
                        <GlassInput
                          size="md"
                          type="password"
                          value={keyText}
                          onValueChange={(next) => setKeyText(next)}
                          placeholder={`Paste your ${current?.name ?? ''} key`}
                          aria-label={`${current?.name ?? ''} API key`}
                          autoComplete="off"
                          spellCheck={false}
                          className="min-w-0 flex-1"
                        />
                        <GlassButton size="md" disabled={!keyText.trim()} onClick={saveKey}>
                          Save key
                        </GlassButton>
                      </div>
                    )
                  ) : null}
                  {current?.key && !keyIsSaved ? (
                    <p className="text-[12px] leading-4 text-(--ink-2)">
                      Get one at {current?.hint}. Kept in Windows Credential Manager, never in settings.ini or a log.
                    </p>
                  ) : null}
                  {keyNote ? <p className="text-[12px] leading-4 text-(--ink-2)">{keyNote}</p> : null}
                  {current?.key ? (
                    <div className="flex items-center gap-2">
                      <span className="w-[48px] text-[12.5px] font-semibold text-(--ink-2)">Model</span>
                      <GlassInput
                        size="md"
                        value={model}
                        onValueChange={(next) => setModel(next)}
                        placeholder={current?.model ?? ''}
                        aria-label="Model"
                        autoComplete="off"
                        spellCheck={false}
                        className="min-w-0 flex-1"
                      />
                    </div>
                  ) : null}
                  <p className="text-[12.5px] font-semibold text-(--ink)">{dataLine}</p>
                </div>
              ) : null}

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Share</h2>
                <div className="flex flex-wrap gap-1.5">
                  {(info?.displays?.length ? info.displays : [{ id: 1, width: 0, height: 0, scale: 1 }]).map((d) => (
                    <button
                      key={d.id}
                      type="button"
                      onClick={() => pickDisplay(d.id)}
                      className={pillClass(display === d.id && !privateApp)}
                    >
                      {d.width ? `Display ${d.id} (${Math.round(d.width)}×${Math.round(d.height)})` : `Display ${d.id}`}
                    </button>
                  ))}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <button type="button" onClick={() => setPrivateApp('')} className={pillClass(!privateApp)}>
                    Whole screen
                  </button>
                  {(info?.apps ?? []).map((name) => (
                    <button
                      key={name}
                      type="button"
                      onClick={() => pickPrivate(name)}
                      className={pillClass(privateApp.toLowerCase() === name.toLowerCase())}
                    >
                      Private: {name}
                    </button>
                  ))}
                </div>
                <p className="text-[12px] leading-4 text-(--ink-2)">
                  {privateApp
                    ? `Private mode sends only the windows of ${privateApp}.`
                    : `Shares display ${display}, except apps you hide from capture.`}
                </p>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Input mode</h2>
                <div className="flex flex-wrap gap-1.5">
                  {MODES.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      disabled={m.id === 'drive' && !drive}
                      onClick={() => pickMode(m.id)}
                      className={`${pillClass(mode === m.id)} disabled:cursor-not-allowed disabled:opacity-40`}
                    >
                      {m.name}
                    </button>
                  ))}
                </div>
                <p className="text-[12px] leading-4 text-(--ink-2)">{MODES.find((m) => m.id === mode)?.note ?? ''}</p>
                <div className="flex items-center justify-between">
                  <button type="button" onClick={() => pickDrive(!drive)} className={pillClass(drive)}>
                    Allow Drive mode: {drive ? 'On' : 'Off'}
                  </button>
                </div>
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  Drive moves your real mouse and keyboard; press Esc twice to stop.
                </p>
                <div className="flex items-center justify-between">
                  <span className="text-[12.5px] text-(--ink)">Pointer speed</span>
                  <div className="flex flex-wrap gap-1.5">
                    {POINTER_SPEEDS.map((p) => (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => setPointerSpeed(p.id)}
                        className={pillClass(pointerSpeed === p.id)}
                      >
                        {p.name}
                      </button>
                    ))}
                  </div>
                </div>
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  How fast the agent&apos;s pointer moves in Drive. Your own mouse moves stay immediate.
                </p>
                <div className="flex items-center justify-between">
                  <button type="button" onClick={() => setConfirm(!confirm)} className={pillClass(confirm)}>
                    Ask before acting: {confirm ? 'On' : 'Off'}
                  </button>
                </div>
                {confirm ? (
                  <div className="flex items-center justify-between">
                    <span className="text-[12.5px] text-(--ink-2)">Countdown</span>
                    <div className="flex items-center gap-2">
                      <QuietButton
                        className="w-[36px]"
                        onClick={() => setCountdown(Math.max(1, countdown - 1))}
                      >
                        −
                      </QuietButton>
                      <span className="w-[34px] text-center text-[12.5px] font-semibold text-(--ink)">
                        {countdown} s
                      </span>
                      <QuietButton
                        className="w-[36px]"
                        onClick={() => setCountdown(Math.min(10, countdown + 1))}
                      >
                        +
                      </QuietButton>
                    </div>
                  </div>
                ) : null}
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  Risky actions show Now and Cancel. If you don&apos;t choose Now before the countdown ends, it is not
                  done.
                </p>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Drawing</h2>
                <div className="flex items-center justify-between">
                  <button type="button" onClick={() => setDrawings(!drawings)} className={pillClass(drawings)}>
                    Let Freefall draw on my screen: {drawings ? 'On' : 'Off'}
                  </button>
                </div>
                <div className="flex items-center justify-between">
                  <button
                    type="button"
                    disabled={!drawings}
                    onClick={() => setDrawingsVisible(!drawingsVisible)}
                    className={`${pillClass(drawingsVisible)} disabled:cursor-not-allowed disabled:opacity-40`}
                  >
                    Let the model see its drawings: {drawingsVisible ? 'On' : 'Off'}
                  </button>
                </div>
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  Drawings, ink and the answer card appear on a click-through overlay and never act on their own. They
                  are hidden from the frames the model sees unless you allow it (full screen only, never Private).
                  Freefall never draws over a password field.
                </p>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Safety checker</h2>
                <div className="flex flex-wrap gap-1.5">
                  {choices.map((c) => (
                    <button key={c.spec} type="button" onClick={() => setDecider(c.spec)} className={pillClass(decider === c.spec)}>
                      {c.name}
                    </button>
                  ))}
                </div>
                <p className="text-[12px] leading-4 text-(--ink-2)">
                  {choices.find((c) => c.spec === decider)?.note ?? ''}
                </p>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Work through MCP</h2>
                <p className="text-[12px] leading-4 text-(--ink-2)">
                  FreeMilk and Hark Pro work through Freefall's MCP server over a cloudflared tunnel of their own.
                  Freefall only checks the address and token; it never starts or changes your tunnel.
                </p>
                <div className="flex items-center gap-2">
                  <GlassInput
                    size="md"
                    value={tunnel}
                    onValueChange={(next) => setTunnel(next)}
                    placeholder="wss://your-tunnel.example"
                    aria-label="MCP tunnel address"
                    autoComplete="off"
                    spellCheck={false}
                    className="min-w-0 flex-1"
                  />
                </div>
                {tunnel.trim() && !tunnelSaved ? (
                  <div className="flex items-center gap-2">
                    <GlassInput
                      size="md"
                      type="password"
                      value={tunnelToken}
                      onValueChange={(next) => setTunnelToken(next)}
                      placeholder="Paste the tunnel token (32+ hex characters)"
                      aria-label="MCP tunnel token"
                      autoComplete="off"
                      spellCheck={false}
                      className="min-w-0 flex-1"
                    />
                  </div>
                ) : tunnelSaved ? (
                  <p className="text-[12px] leading-4 text-(--ink-2)">Tunnel token saved in Windows Credential Manager.</p>
                ) : null}
                <p className="text-[12px] leading-4 text-(--ink-2)">
                  {checks?.mcp?.cloudflared
                    ? 'A trusted cloudflared is installed.'
                    : 'No trusted cloudflared found. Install it yourself to use a tunnel agent.'}
                </p>
              </div>
            </div>
          ) : null}

          {page === 1 ? (
            <div className="flex flex-col gap-3">
              {fresh && disclosure ? (
                <p className="text-[13.5px] leading-5 font-semibold text-(--ink)">{disclosure.text}</p>
              ) : null}
              <pre className="font-sans text-[13px] leading-5 whitespace-pre-wrap text-(--ink-2)">{firstRun}</pre>
              {newLine ? (
                <p className="text-[12.5px] leading-5 font-semibold text-(--ink)">{newLine}</p>
              ) : null}
              {recips.length > 0 ? (
                <div className="flex flex-wrap gap-1.5">
                  {recips.map((name) => (
                    <GlassPill key={name} className="h-[24px] px-3 text-[12px]">
                      {name}
                    </GlassPill>
                  ))}
                </div>
              ) : null}
              <button
                type="button"
                role="checkbox"
                aria-checked={covered}
                onClick={acceptDisclosure}
                disabled={!fresh || covered}
                className="flex items-start gap-3 rounded-xl border border-black/10 bg-white/50 px-4 py-3 text-left disabled:cursor-default dark:border-white/10 dark:bg-white/5"
              >
                <span
                  aria-hidden
                  className={`mt-0.5 grid size-[18px] shrink-0 place-items-center rounded-[6px] border text-[12px] ${
                    covered ? 'border-[#FF6233] bg-[#FF6233] text-white' : 'border-black/30 dark:border-white/30'
                  }`}
                >
                  {covered ? '✓' : ''}
                </span>
                <span className="text-[13px] leading-5 text-(--ink)">
                  {!fresh
                    ? 'Checking what is sent…'
                    : covered
                      ? recips.length > 0
                        ? `You agreed: Freefall may send to ${listNames(recips)}.`
                        : 'You agreed: nothing leaves this PC.'
                      : recips.length > 0
                        ? `I understand: ${listNames(recips)} receives my screen, voice and app text.`
                        : 'I understand: nothing leaves this PC.'}
                </span>
              </button>
              <p className="text-[11.5px] leading-4 text-(--ink-3)">
                Private mode sends only the windows of one app you pick.
              </p>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Memory</h2>
                <button
                  type="button"
                  role="switch"
                  aria-checked={memory}
                  aria-label="Remember my recent tasks and preferences"
                  onClick={() => setMemory((on) => !on)}
                  className="flex items-center justify-between rounded-xl border border-black/10 bg-white/50 px-3 py-2.5 text-left dark:border-white/10 dark:bg-white/5"
                >
                  <span className="flex flex-col">
                    <span className="text-[13px] font-semibold text-(--ink)">
                      Remember my recent tasks and preferences: {memory ? 'On' : 'Off'}
                    </span>
                    <span className="text-[11.5px] leading-4 text-(--ink-2)">
                      Kept only on this PC in ~/.freefall (readable by you alone). A short summary goes to the model
                      you picked with each request, so it plans with your context.
                    </span>
                  </span>
                  <span
                    aria-hidden
                    className={`relative ml-2 h-[22px] w-[38px] shrink-0 rounded-full transition-colors ${
                      memory ? 'bg-[#FF6233]' : 'bg-black/20 dark:bg-white/20'
                    }`}
                  >
                    <motion.span
                      animate={{ x: memory ? 16 : 0 }}
                      transition={reduce ? { duration: 0 } : KNOB}
                      className="absolute top-[2px] left-[2px] size-[18px] rounded-full bg-white"
                    />
                  </span>
                </button>
                {memoryEmpty ? (
                  <p className="text-[12px] text-(--ink-3)">Nothing remembered yet.</p>
                ) : (
                  <ul className="flex flex-col gap-1" aria-label="Remembered tasks and preferences">
                    {memoryPreferences.map((line, i) => (
                      <li key={`p-${i}`} className="flex items-start gap-2 text-[12px] leading-4">
                        <span className="w-[70px] shrink-0 font-semibold text-(--ink-2)">Preference</span>
                        <span className="min-w-0 flex-1 break-words text-(--ink)">{line}</span>
                      </li>
                    ))}
                    {memoryTasks.map((line, i) => (
                      <li key={`t-${i}`} className="flex items-start gap-2 text-[12px] leading-4">
                        <span className="w-[70px] shrink-0 font-semibold text-(--ink-2)">Task</span>
                        <span className="min-w-0 flex-1 truncate text-(--ink)">{line}</span>
                      </li>
                    ))}
                  </ul>
                )}
                <div className="flex items-center gap-2">
                  <GlassButton
                    size="sm"
                    disabled={memoryEmpty}
                    onClick={() => post({ type: 'memory', action: 'clear' })}
                  >
                    Clear memory
                  </GlassButton>
                </div>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Notes for one app</h2>
                <p className="text-[12px] leading-4 text-(--ink-2)">
                  Instructions the model follows in one app only, such as how to sign emails in your mail app. An app&apos;s
                  notes are sent only with requests while that app is the one Freefall works in or the one in front, never
                  for other apps. They never turn confirmations off.
                </p>
                {!notes.enabled ? (
                  <p className="text-[12px] leading-4 text-(--ink-3)">
                    Notes are off in the brain&apos;s config (app_notes = false), so none are sent.
                  </p>
                ) : null}
                {noteAppNames.length === 0 ? (
                  <p className="text-[12px] text-(--ink-3)">No app notes yet.</p>
                ) : (
                  <ul className="flex flex-col" aria-label="Per-app notes">
                    {noteAppNames.map((app) => (
                      <li
                        key={app}
                        className="flex items-start gap-2 border-b border-black/10 py-2 last:border-b-0 dark:border-white/10"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="text-[12.5px] font-semibold text-(--ink)">{app}</div>
                          {(notes.apps[app] ?? []).map((line, i) => (
                            <div key={i} className="text-[12px] leading-4 text-(--ink-2)">
                              {line}
                            </div>
                          ))}
                        </div>
                        <GlassButton
                          size="sm"
                          disabled={notesWorking}
                          aria-label={`Remove all notes for ${app}`}
                          onClick={() => setRemoveNotesApp(app)}
                        >
                          Remove
                        </GlassButton>
                      </li>
                    ))}
                  </ul>
                )}
                {removeNotesApp ? (
                  <div
                    role="alertdialog"
                    aria-label={`Remove all notes for ${removeNotesApp}`}
                    className="rounded-xl border border-[#E3365A]/35 bg-[#E3365A]/10 px-3 py-2.5"
                  >
                    <div className="text-[12.5px] font-semibold text-(--ink)">
                      Remove all notes for {removeNotesApp}?
                    </div>
                    <div className="text-[11.5px] leading-4 text-(--ink-2)">
                      Every note for this app is deleted. This cannot be undone.
                    </div>
                    <div className="mt-2 flex items-center gap-2">
                      <GlassButton
                        size="sm"
                        disabled={notesWorking}
                        onClick={() => {
                          const app = removeNotesApp
                          setRemoveNotesApp(null)
                          removeNoteApp(app)
                        }}
                      >
                        Remove all notes
                      </GlassButton>
                      <GlassButton size="sm" onClick={() => setRemoveNotesApp(null)}>
                        Cancel
                      </GlassButton>
                    </div>
                  </div>
                ) : null}
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    aria-label="App for the note"
                    value={noteApp}
                    onChange={(event) => setNoteApp(event.target.value)}
                    className="h-[32px] max-w-[180px] rounded-xl border border-black/10 bg-white/60 px-2.5 text-[12.5px] text-(--ink) outline-none focus-visible:ring-2 focus-visible:ring-[#3291FF] dark:border-white/15 dark:bg-white/10"
                  >
                    <option value="">Choose a running app</option>
                    {noteApps.map((name) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                  </select>
                  <GlassInput
                    size="md"
                    value={noteText}
                    onValueChange={(next) => setNoteText(next)}
                    placeholder="One line, up to 200 characters"
                    aria-label="Note for the app"
                    autoComplete="off"
                    className="min-w-[200px] flex-1"
                  />
                  <GlassButton
                    size="md"
                    disabled={notesWorking || !noteApp || !noteText.trim()}
                    onClick={addNote}
                  >
                    Add note
                  </GlassButton>
                </div>
                {notes.error ? (
                  <p role="alert" className="text-[12px] leading-4 text-[#E3365A] dark:text-[#FF5577]">
                    {notes.error}
                  </p>
                ) : null}
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Updates</h2>
                <button
                  type="button"
                  role="switch"
                  aria-checked={updateDaily}
                  aria-label="Check for updates once a day"
                  onClick={() => setUpdateDaily((on) => !on)}
                  className="flex items-center justify-between rounded-xl border border-black/10 bg-white/50 px-3 py-2.5 text-left dark:border-white/10 dark:bg-white/5"
                >
                  <span className="flex flex-col">
                    <span className="text-[13px] font-semibold text-(--ink)">
                      Check for updates once a day: {updateDaily ? 'On' : 'Off'}
                    </span>
                    <span className="text-[11.5px] leading-4 text-(--ink-2)">
                      Asks GitHub for a newer signed release and only tells you; nothing downloads without your OK.
                      Off: Freefall checks only when you pick Check for Updates in the tray's right-click menu.
                    </span>
                  </span>
                  <span
                    aria-hidden
                    className={`relative ml-2 h-[22px] w-[38px] shrink-0 rounded-full transition-colors ${
                      updateDaily ? 'bg-[#FF6233]' : 'bg-black/20 dark:bg-white/20'
                    }`}
                  >
                    <motion.span
                      animate={{ x: updateDaily ? 16 : 0 }}
                      transition={reduce ? { duration: 0 } : KNOB}
                      className="absolute top-[2px] left-[2px] size-[18px] rounded-full bg-white"
                    />
                  </span>
                </button>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Browser pages</h2>
                <button
                  type="button"
                  role="switch"
                  aria-checked={webDom}
                  aria-label="Read browser and Electron pages (DOM)"
                  onClick={() => setWebDom((on) => !on)}
                  className="flex items-center justify-between rounded-xl border border-black/10 bg-white/50 px-3 py-2.5 text-left dark:border-white/10 dark:bg-white/5"
                >
                  <span className="flex flex-col">
                    <span className="text-[13px] font-semibold text-(--ink)">
                      Read browser and Electron pages (DOM): {webDom ? 'On' : 'Off'}
                    </span>
                    <span className="text-[11.5px] leading-4 text-(--ink-2)">
                      Reads the bound browser or Electron page's roles, names, ARIA text, shadow DOM and semantic locators
                      through a loopback Chrome DevTools endpoint it already has, or Chromium accessibility through UI
                      Automation, for the bound tab or window only. Password and secure fields are never read.
                      Off: Freefall reads only the accessibility tree.
                    </span>
                  </span>
                  <span
                    aria-hidden
                    className={`relative ml-2 h-[22px] w-[38px] shrink-0 rounded-full transition-colors ${
                      webDom ? 'bg-[#FF6233]' : 'bg-black/20 dark:bg-white/20'
                    }`}
                  >
                    <motion.span
                      animate={{ x: webDom ? 16 : 0 }}
                      transition={reduce ? { duration: 0 } : KNOB}
                      className="absolute top-[2px] left-[2px] size-[18px] rounded-full bg-white"
                    />
                  </span>
                </button>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Screen text and marks</h2>
                <button
                  type="button"
                  role="switch"
                  aria-checked={ocr}
                  aria-label="Read screen text on this PC (OCR)"
                  onClick={() => setOcr((on) => !on)}
                  className="flex items-center justify-between rounded-xl border border-black/10 bg-white/50 px-3 py-2.5 text-left dark:border-white/10 dark:bg-white/5"
                >
                  <span className="flex flex-col">
                    <span className="text-[13px] font-semibold text-(--ink)">
                      Read screen text on this PC (OCR): {ocr ? 'On' : 'Off'}
                    </span>
                    <span className="text-[11.5px] leading-4 text-(--ink-2)">
                      Uses Windows&apos; own OCR when the accessibility table is empty, and on full screen. Text boxes
                      are screen text, not app controls: a press clicks their box. Password fields are skipped, and
                      nothing goes to a cloud OCR service. Off: accessibility only.
                    </span>
                  </span>
                  <span
                    aria-hidden
                    className={`relative ml-2 h-[22px] w-[38px] shrink-0 rounded-full transition-colors ${
                      ocr ? 'bg-[#FF6233]' : 'bg-black/20 dark:bg-white/20'
                    }`}
                  >
                    <motion.span
                      animate={{ x: ocr ? 16 : 0 }}
                      transition={reduce ? { duration: 0 } : KNOB}
                      className="absolute top-[2px] left-[2px] size-[18px] rounded-full bg-white"
                    />
                  </span>
                </button>
                <button
                  type="button"
                  role="switch"
                  aria-checked={setOfMark}
                  aria-label="Draw numbered marks on the model's screenshot copy"
                  onClick={() => setSetOfMark((on) => !on)}
                  className="flex items-center justify-between rounded-xl border border-black/10 bg-white/50 px-3 py-2.5 text-left dark:border-white/10 dark:bg-white/5"
                >
                  <span className="flex flex-col">
                    <span className="text-[13px] font-semibold text-(--ink)">
                      Numbered marks on the model&apos;s screenshot: {setOfMark ? 'On' : 'Off'}
                    </span>
                    <span className="text-[11.5px] leading-4 text-(--ink-2)">
                      Draws each accessibility and OCR element&apos;s number on the copy of the screenshot sent to the
                      model, never on your screen. Off: the copy is sent as captured.
                    </span>
                  </span>
                  <span
                    aria-hidden
                    className={`relative ml-2 h-[22px] w-[38px] shrink-0 rounded-full transition-colors ${
                      setOfMark ? 'bg-[#FF6233]' : 'bg-black/20 dark:bg-white/20'
                    }`}
                  >
                    <motion.span
                      animate={{ x: setOfMark ? 16 : 0 }}
                      transition={reduce ? { duration: 0 } : KNOB}
                      className="absolute top-[2px] left-[2px] size-[18px] rounded-full bg-white"
                    />
                  </span>
                </button>
              </div>
            </div>
          ) : null}

          {page === 2 ? (
            <div className="flex flex-col">
              {(checks?.permissions ?? []).length === 0 ? (
                <p className="text-[13px] leading-5 text-(--ink-2)">Checking what applies on this PC…</p>
              ) : (
                (checks?.permissions ?? []).map((perm) => (
                  <div
                    key={perm.name}
                    className="flex items-start gap-3 border-b border-black/10 py-2.5 last:border-b-0 dark:border-white/10"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="text-[13.5px] font-semibold text-(--ink)">{perm.name}</div>
                      <div className="text-[12px] leading-4 text-(--ink-2)">{perm.note}</div>
                    </div>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11.5px] font-semibold ${
                        perm.status === 'ok'
                          ? 'bg-[#16A36A]/15 text-[#0E7A50] dark:text-[#5CE0A8]'
                          : 'bg-black/10 text-(--ink-2) dark:bg-white/10'
                      }`}
                    >
                      {perm.status === 'ok' ? 'Ready' : perm.status === 'limited' ? 'Limited' : perm.status}
                    </span>
                  </div>
                ))
              )}
              <p className="mt-2 text-[11.5px] leading-4 text-(--ink-3)">
                Windows asks for the microphone the first time push to talk uses it. You can continue without it.
              </p>
            </div>
          ) : null}

          {page === 3 ? (
            <div className="flex flex-col gap-3">
              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Hold to talk</h2>
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  Hold {talkKeyLabel} in any app to talk. Releasing sends the pointer for spoken instant commands; Esc
                  stops spoken replies and clears drawings. Typed Ask stays available alongside it.
                </p>
                <ShortcutRecorder
                  id="talk-shortcut"
                  label="Push to talk (hold)"
                  value={talkKey}
                  others={[openKey, stopKey]}
                  clearable={false}
                  onChange={(combo) => {
                    if (combo) setTalkKey(combo)
                    setError('')
                  }}
                />
                <div className="flex flex-wrap gap-1.5" role="group" aria-label="Talk shortcut quick picks">
                  {talkKeys.map((k) => (
                    <button key={k.id} type="button" onClick={() => setTalkKey(k.id)} className={pillClass(talkKey === k.id)}>
                      {k.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Shortcuts</h2>
                <ShortcutRecorder
                  id="open-shortcut"
                  label="Open the command box"
                  value={openKey}
                  others={[talkKey, stopKey]}
                  clearable
                  onChange={(combo) => {
                    setOpenKey(combo)
                    setOpenNote(null)
                    setError('')
                  }}
                />
                {openNote ? (
                  <p role="alert" className="text-[11.5px] leading-4 text-[#E3365A] dark:text-[#FF5577]">
                    {openNote}
                  </p>
                ) : null}
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[12.5px] text-(--ink)">Stop everything</span>
                  <kbd className="flex h-[28px] items-center rounded-lg border border-black/10 bg-white/55 px-2.5 font-sans text-[12px] font-semibold text-(--ink) dark:border-white/15 dark:bg-white/10">
                    Esc Esc
                  </kbd>
                </div>
                <ShortcutRecorder
                  id="stop-shortcut"
                  label="Also stop with"
                  value={stopKey}
                  others={[talkKey, openKey]}
                  clearable
                  onChange={(combo) => {
                    setStopKey(combo)
                    setShortcutNote(null)
                    setError('')
                  }}
                />
                {shortcutNote ? (
                  <p role="alert" className="text-[11.5px] leading-4 text-[#E3365A] dark:text-[#FF5577]">
                    {shortcutNote}
                  </p>
                ) : null}
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  Esc twice always stops everything and cannot be changed. Shortcuts Windows already uses (copy, app
                  switching and others) are refused. Open and stop work from any app.
                </p>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Microphone</h2>
                <div className="flex flex-wrap gap-1.5">
                  <button type="button" onClick={() => setMicrophone('')} className={pillClass(microphone === '')}>
                    System default
                  </button>
                  {microphones.map((m) => (
                    <button key={m} type="button" onClick={() => setMicrophone(m)} className={pillClass(microphone === m)}>
                      {m}
                    </button>
                  ))}
                </div>
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  {microphone
                    ? `Uses ${microphone} when it is connected, else the system default.`
                    : 'Uses the system default microphone.'}{' '}
                  When access is blocked or no microphone opens, Freefall says why in Ask and typed Ask keeps working.
                </p>
                <div>
                  <GlassButton size="sm" onClick={() => post({ type: 'openMicSettings' })}>
                    Open microphone settings
                  </GlassButton>
                </div>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Speech to text</h2>
                {speech && !speech.available ? (
                  <p className="text-[12px] leading-4 text-(--ink-2)">
                    On-device speech needs Python 3.12 or 3.13 in this brain. You can still use the cloud, or set it up
                    later.
                  </p>
                ) : speech?.needsRuntime ? (
                  <p className="text-[12px] leading-4 text-(--ink-2)">
                    On-device speech is not part of this brain. Reinstall Freefall to include it. You can still use the
                    cloud.
                  </p>
                ) : null}
                <div className="rounded-xl border border-black/10 bg-white/50 px-3 dark:border-white/10 dark:bg-white/5">
                  {speechModels.map((m) => {
                    const inUse = stt === m.id && m.state === 'ready'
                    const busy = speech?.working != null || speech?.removing != null
                    const disabled = busy || Boolean(speech?.needsRuntime) || speech?.available === false
                    return (
                      <div
                        key={m.id}
                        className="flex items-center gap-2 border-b border-black/10 py-2 dark:border-white/10"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="text-[13px] font-semibold text-(--ink)">
                            {m.name}{' '}
                            <span className="font-normal text-(--ink-2)">
                              {m.recommended ? `Recommended · ${m.size}` : m.size}
                            </span>
                            {inUse ? (
                              <span className="ml-2 text-[11.5px] font-semibold text-[#0E7A50] dark:text-[#5CE0A8]">
                                In use
                              </span>
                            ) : null}
                          </div>
                          {m.state === 'downloading' ? (
                            <div className="flex items-center gap-2">
                              <span className="h-[6px] w-[150px] shrink-0 overflow-hidden rounded-full bg-black/10 dark:bg-white/15">
                                <span
                                  className="block h-full rounded-full bg-[#FF6233]"
                                  style={{ width: `${Math.round((m.progress ?? 0) * 100)}%` }}
                                />
                              </span>
                              <span className="text-[12px] text-(--ink-2)">
                                Downloading {Math.round((m.progress ?? 0) * 100)}%
                              </span>
                            </div>
                          ) : m.state === 'failed' ? (
                            <div className="text-[12px] leading-4 text-[#E3365A] dark:text-[#FF5577]">
                              {m.error ?? 'The speech model could not be installed.'}
                            </div>
                          ) : (
                            <div className="text-[12px] leading-4 text-(--ink-2)">{m.note}</div>
                          )}
                          {m.removalError ? (
                            <div className="text-[12px] leading-4 text-[#E3365A] dark:text-[#FF5577]">
                              {m.removalError}
                            </div>
                          ) : null}
                        </div>
                        <div className="flex shrink-0 items-center gap-1.5">
                          {m.state === 'missing' || m.state === 'failed' ? (
                            <GlassButton
                              size="sm"
                              disabled={disabled}
                              onClick={() => post({ type: 'speech', action: 'install', model: m.id })}
                            >
                              {m.state === 'failed' ? 'Try again' : 'Download'}
                            </GlassButton>
                          ) : m.state === 'downloading' ? (
                            <GlassButton size="sm" onClick={() => post({ type: 'speechCancel' })}>
                              Cancel
                            </GlassButton>
                          ) : m.state === 'ready' ? (
                            <>
                              {!inUse ? (
                                <GlassButton size="sm" onClick={() => setStt(m.id)}>
                                  Use
                                </GlassButton>
                              ) : null}
                              <GlassButton size="sm" disabled={busy} onClick={() => removeSpeechModel(m.id)}>
                                Remove
                              </GlassButton>
                            </>
                          ) : m.state === 'checking' && speech?.available && !speech?.needsRuntime ? (
                            <span className="text-[12px] text-(--ink-3)">Checking…</span>
                          ) : m.state === 'unavailable' ? (
                            <span className="text-[12px] text-(--ink-3)">Unavailable</span>
                          ) : null}
                        </div>
                      </div>
                    )
                  })}
                  <div className="flex items-center gap-2 border-b border-black/10 py-2 dark:border-white/10">
                    <div className="min-w-0 flex-1">
                      <div className="text-[13px] font-semibold text-(--ink)">
                        Whisper on this PC
                        {stt === 'whisper-local' ? (
                          <span className="ml-2 text-[11.5px] font-semibold text-[#0E7A50] dark:text-[#5CE0A8]">
                            In use
                          </span>
                        ) : null}
                      </div>
                      <div className="text-[12px] leading-4 text-(--ink-2)">
                        No download. Uses a Whisper server on this PC at 127.0.0.1:8178; your voice stays on this PC.
                      </div>
                    </div>
                    {stt !== 'whisper-local' ? (
                      <GlassButton size="sm" onClick={() => setStt('whisper-local')}>
                        Use
                      </GlassButton>
                    ) : null}
                  </div>
                  <div className="flex items-center gap-2 py-2">
                    <div className="min-w-0 flex-1">
                      <div className="text-[13px] font-semibold text-(--ink)">
                        Cloud
                        {cloudSpeech ? (
                          <span className="ml-2 text-[11.5px] font-semibold text-[#0E7A50] dark:text-[#5CE0A8]">
                            In use
                          </span>
                        ) : null}
                      </div>
                      <div className="text-[12px] leading-4 text-(--ink-2)">
                        No download. Your voice goes with your request, to the companies you agreed to.
                      </div>
                    </div>
                    {!cloudSpeech ? (
                      <GlassButton size="sm" onClick={() => setStt('')}>
                        Use
                      </GlassButton>
                    ) : null}
                  </div>
                </div>
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  {stt === ''
                    ? 'Nothing downloads until you pick a model. You can continue without one and pick it later in Set up… > Voice.'
                    : isLocalStt
                      ? 'Your voice stays on this PC. The text of what you say still goes to your model.'
                      : 'Speech to text runs where your cloud choice sends it, never to a new company.'}
                </p>
              </div>

              <div className="flex flex-col gap-1.5">
                <h2 className="text-[14px] font-semibold text-(--ink)">Live</h2>
                <div className="flex flex-wrap gap-1.5">
                  {liveProviders.map((p) => (
                    <button
                      key={p.spec}
                      type="button"
                      onClick={() => setLiveProvider(p.spec)}
                      className={pillClass(liveProvider === p.spec)}
                    >
                      {p.name}
                    </button>
                  ))}
                </div>
                <p className="text-[12px] leading-4 text-(--ink-2)">
                  {isLocalStt
                    ? 'Voice stays on this PC: Live is off. Pick Cloud for speech to text to use Live.'
                    : (liveProviders.find((p) => p.spec === liveProvider)?.note ??
                      'Streams your voice and screen to a realtime model while Live is on.')}
                </p>
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  Live keeps a realtime model hearing you and watching the screen while it is on; spoken replies
                  follow &quot;Also speak replies&quot;. Esc twice stops it, and a failed microphone closes it.
                </p>
              </div>

              <div className="flex flex-col gap-1.5">
                <button
                  type="button"
                  role="switch"
                  aria-checked={voice}
                  onClick={() => setVoice((on) => !on)}
                  className="flex w-full items-center justify-between rounded-xl border border-black/10 bg-white/50 px-4 py-3 text-left dark:border-white/10 dark:bg-white/5"
                >
                  <span className="flex flex-col">
                    <span className="text-[13.5px] font-semibold text-(--ink)">Also speak replies</span>
                    <span className="text-[12px] leading-4 text-(--ink-2)">
                      Off by default. Answers are always written on screen; this reads them out loud too.
                    </span>
                  </span>
                  <span
                    aria-hidden
                    className={`relative h-[22px] w-[38px] shrink-0 rounded-full transition-colors ${
                      voice ? 'bg-[#FF6233]' : 'bg-black/20 dark:bg-white/20'
                    }`}
                  >
                    <motion.span
                      animate={{ x: voice ? 16 : 0 }}
                      transition={reduce ? { duration: 0 } : KNOB}
                      className="absolute top-[2px] left-[2px] size-[18px] rounded-full bg-white"
                    />
                  </span>
                </button>
                {voice ? (
                  <>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          setVoiceEngine('system')
                          setVoiceName('')
                        }}
                        className={pillClass(voiceEngine === 'system')}
                      >
                        On this PC
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setVoiceEngine('openai')
                          setVoiceName('')
                        }}
                        className={pillClass(voiceEngine === 'openai')}
                      >
                        OpenAI
                      </button>
                      <GlassButton
                        size="sm"
                        onClick={() => post({ type: 'testVoice', voice_engine: voiceEngine, voice_name: voiceName })}
                      >
                        Play a test reply
                      </GlassButton>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {voiceEngine === 'system' ? (
                        <>
                          <button
                            type="button"
                            onClick={() => setVoiceName('')}
                            className={pillClass(voiceName === '')}
                          >
                            System default
                          </button>
                          {voices.map((v) => (
                            <button
                              key={v.id}
                              type="button"
                              onClick={() => setVoiceName(v.id)}
                              className={pillClass(voiceName === v.id)}
                            >
                              {v.name}
                            </button>
                          ))}
                        </>
                      ) : (
                        cloudVoices.map((name) => (
                          <button
                            key={name}
                            type="button"
                            onClick={() => setVoiceName(name)}
                            className={pillClass((voiceName || 'alloy') === name)}
                          >
                            {name[0].toUpperCase() + name.slice(1)}
                          </button>
                        ))
                      )}
                    </div>
                    <p className="text-[12px] leading-4 text-(--ink-2)">
                      {voiceEngine === 'system'
                        ? 'Spoken on this PC. Nothing leaves it.'
                        : keysSaved.includes('OPENAI_API_KEY')
                          ? "Each reply's text goes to OpenAI."
                          : 'Needs an OpenAI key. Until then it speaks on this PC.'}
                    </p>
                  </>
                ) : null}
                <p className="text-[11.5px] leading-4 text-(--ink-3)">
                  The talk key silences a spoken reply at once, and so does Esc. Spoken replies need no key on this PC.
                </p>
              </div>
            </div>
          ) : null}

          {page === 4 ? (
            <div className="flex flex-col gap-3">
              <p className="text-[13px] leading-5 text-(--ink-2)">
                Try Demo uses a scripted model on this PC and a simulated screen. It needs no key, makes no network
                connection and dry-runs one request: it shows what it would do and clicks or types nothing in your apps.
              </p>
              <p className="text-[13px] leading-5 text-(--ink-2)">
                Freefall remembers Demo for the next launch. Pick the tray menu's Set up… to choose a real model again.
              </p>
              <div className="flex items-center gap-2">
                <GlassButton size="md" onClick={() => post({ type: 'demo' })}>
                  Try Demo
                </GlassButton>
                <span className="text-[12px] leading-4 text-(--ink-3)">
                  Or choose Finish to start Freefall with {current?.name ?? provider}.
                </span>
              </div>
            </div>
          ) : null}
        </motion.div>
        <div className="absolute top-[672px] left-[40px] h-[16px] w-[720px] truncate text-[12px] leading-4 text-[#E3365A] dark:text-[#FF5577]">
          {error}
        </div>
        <div className="absolute top-[692px] left-[40px] flex h-12 w-[720px] items-center">
          <QuietButton className="w-[88px]" onClick={() => post({ type: 'quit' })}>
            Quit
          </QuietButton>
          {page > 0 ? (
            <QuietButton
              className="ml-2 w-[80px]"
              onClick={() => {
                setError('')
                setPage(page - 1)
              }}
            >
              Back
            </QuietButton>
          ) : null}
          <span className="ml-5 w-[240px] text-[12px] leading-4 text-(--ink-3)">Esc quits · Enter continues</span>
          <div className="ml-auto flex items-center gap-2">
            {page < 4 ? (
              <GlassButton size="lg" className="w-[116px]" onClick={() => post({ type: 'demo' })}>
                Try Demo
              </GlassButton>
            ) : null}
            <GlassButton
              size="lg"
              material="tinted"
              disabled={!canContinue}
              className="w-[128px] bg-[#FF6233] text-white"
              onClick={goForward}
            >
              {page === 4 ? 'Finish' : 'Continue'}
            </GlassButton>
          </div>
        </div>
      </div>
    </Stage>
  )
}

function Ask({ status, updateNote }: { status?: Status; updateNote?: string | null }) {
  const [text, setText] = useState('')
  const typed = useRef('')
  typed.current = text
  const confirmRef = useRef(status?.confirm)
  confirmRef.current = status?.confirm
  const submit = () => {
    const value = typed.current.trim()
    if (!value) return
    post({ type: 'ask', text: value })
    setText('')
    requestAnimationFrame(() => document.querySelector<HTMLInputElement>('input')?.focus())
  }
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (confirmRef.current) {
        // A confirmation is waiting: Enter is Now, Esc is Cancel.
        if (event.key === 'Enter' || event.key === 'Escape') {
          event.preventDefault()
          post({ type: 'confirm', approved: event.key === 'Enter' })
        }
        return
      }
      const target = event.target as HTMLElement | null
      if (target?.closest('button') || target?.closest('input')) return
      if (event.key === 'Escape') {
        post({ type: 'close' })
        return
      }
      if (event.key === 'Enter' && !(event.target as HTMLElement | null)?.closest('button')) {
        event.preventDefault()
        submit()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  useEffect(() => {
    document.querySelector<HTMLInputElement>('input')?.focus()
  }, [])
  return (
    <Stage height={620}>
      <Scene tone={tone} />
      <GlassStyles />
      <div className="relative z-10 flex h-full w-full flex-col">
        <Header status={status} />
        <ConfirmBar confirm={status?.confirm} />
        <LiveToggle status={status} />
        <div className="mt-3 flex shrink-0 items-center gap-2 px-10">
          <GlassInput
            size="lg"
            value={text}
            onValueChange={(next) => setText(next)}
            placeholder="Ask Freefall to do something…"
            aria-label="Ask Freefall"
            autoComplete="off"
            spellCheck={false}
            className="w-full min-w-0 flex-1"
            start={
              <>
                <Droplet size={20} />
                <span className="text-[11px] font-semibold tracking-[0.06em]">NOW</span>
              </>
            }
          />
          <GlassButton
            size="lg"
            material="tinted"
            className="w-[112px] bg-[#FF6233] text-white"
            onClick={submit}
          >
            Ask
          </GlassButton>
        </div>
        <div
          className={`mt-2 flex h-[18px] shrink-0 items-center px-10 text-[12px] leading-4 ${
            status?.voice_note ? 'text-[#E3365A] dark:text-[#FF5577]' : 'text-(--ink-3)'
          }`}
          role="status"
        >
          {status?.voice_note ?? ''}
        </div>
        {updateNote ? (
          <div
            role="status"
            className="mx-10 mt-1 flex shrink-0 items-center gap-2 rounded-xl border border-black/10 bg-white/50 px-3 py-2 text-[12px] leading-4 text-(--ink-2) dark:border-white/10 dark:bg-white/5"
          >
            <span className="min-w-0 flex-1">{updateNote}</span>
            <GlassButton size="sm" onClick={() => post({ type: 'updateNote', action: 'download' })}>
              Download…
            </GlassButton>
            <GlassButton size="sm" onClick={() => post({ type: 'updateNote', action: 'later' })}>
              Later
            </GlassButton>
          </div>
        ) : null}
        <SummaryWithTasks status={status} className="mx-10 mt-3 flex-1" />
        <footer className="flex h-[72px] shrink-0 items-center justify-between px-10 pb-8">
          <span className="text-[12px] leading-4 text-(--ink-3)">
            {status?.voice_stays_local
              ? 'Voice stays on this PC · Live is off · Esc closes'
              : status?.live
                ? 'Live: microphone on · Esc twice stops · Esc closes · Enter asks'
                : status?.listening
                  ? 'Listening… release to send'
                  : `Hold ${status?.talk_key ?? 'Ctrl+Space'} to talk · Esc closes · Enter asks`}
          </span>
          <div className="flex items-center gap-2">
            <GlassButton size="md" className="w-[96px]" onClick={() => post({ type: 'history' })}>
              History
            </GlassButton>
            <GlassButton size="md" className="w-[96px]" onClick={() => post({ type: 'close' })}>
              Close
            </GlassButton>
          </div>
        </footer>
      </div>
    </Stage>
  )
}

function StatusWindow({ status }: { status?: Status }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') post({ type: 'close' })
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  return (
    <Stage height={620}>
      <Scene tone={tone} />
      <GlassStyles />
      <div className="relative z-10 flex h-full w-full flex-col">
        <Header status={status} />
        <ConfirmBar confirm={status?.confirm} />
        <LiveToggle status={status} />
        <SummaryWithTasks status={status} className="mx-10 mt-4 mb-6 flex-1" />
        <footer className="flex h-[72px] shrink-0 items-center justify-between px-10 pb-8">
          <span className="text-[12px] leading-4 text-(--ink-3)">Esc closes</span>
          <div className="flex items-center gap-2">
            <GlassButton size="md" className="w-[96px]" onClick={() => post({ type: 'history' })}>
              History
            </GlassButton>
            <GlassButton size="md" className="w-[96px]" onClick={() => post({ type: 'close' })}>
              Close
            </GlassButton>
          </div>
        </footer>
      </div>
    </Stage>
  )
}

const CLOCK_NAMES = ['See', 'Send', 'Think', 'Act', 'App', 'Check']
const CLOCK_COLORS = ['#97A0B4', '#6C7385', '#16A36A', '#7BD8A8', '#3291FF', '#8FC4FF']

function filterTasks(tasks: TaskInfo[], query: string): TaskInfo[] {
  const q = query.trim().toLowerCase()
  return q ? tasks.filter((t) => t.title.toLowerCase().includes(q)) : tasks
}

function detailTask(tasks: TaskInfo[], query: string, selection: string | null): TaskInfo | undefined {
  const visible = filterTasks(tasks, query)
  return (
    visible.find((t) => t.id === selection) ??
    visible.find((t) => t.state !== 'active') ??
    visible[0]
  )
}

function dayBucket(ms: number): string {
  const d = new Date(ms)
  const today = new Date()
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const diff = Math.round((start(today) - start(d)) / 86400000)
  if (diff === 0) return 'Today'
  if (diff === 1) return 'Yesterday'
  return 'Earlier'
}

function TaskHistoryRow({
  task,
  selected,
  onSelect,
}: {
  task: TaskInfo
  selected: boolean
  onSelect: () => void
}) {
  const ok = task.state === 'done'
  const active = task.state === 'active'
  return (
    <div
      id={`task-${task.id}`}
      role="option"
      aria-selected={selected}
      aria-label={`${active ? 'Active' : ok ? 'Done' : 'Stopped'}: ${task.title}, ${new Date(task.started).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}, ${formatClock(taskDurationMs(task))}`}
      onClick={onSelect}
      className={`flex h-[38px] cursor-pointer items-center gap-2 rounded-lg px-2 outline-none ${
        selected ? 'bg-[#FF6233]/15 ring-1 ring-[#FF6233]/45' : 'hover:bg-white/40 dark:hover:bg-white/10'
      }`}
    >
      <TaskGlyph state={task.state} />
      <div className="min-w-0 flex-1">
        <div className="truncate text-[12.5px] font-semibold text-(--ink)">{task.title}</div>
        <div className="text-[10.5px] text-(--ink-3)">
          {new Date(task.started).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
        </div>
      </div>
      <span className="text-[11px] text-(--ink-3)">{formatClock(taskDurationMs(task))}</span>
    </div>
  )
}

function HistoryActionRow({ n, step, scale }: { n: number; step: StepInfo; scale: number }) {
  const values = [step.see, step.send, step.think, step.act, step.app, step.check].map((v) =>
    typeof v === 'number' && Number.isFinite(v) ? v : 0,
  )
  const total = stepTotalMs(step)
  const width = 180
  const tooltip = CLOCK_NAMES.map((name, i) => `${name} ${Math.round(values[i])} ms`).join('  ')
  const ok = step.ok !== false
  return (
    <div
      className="flex items-center gap-2 py-1.5"
      role="listitem"
      aria-label={`Action ${n}, ${step.text}, ${formatSeconds(total)}: think ${Math.round(values[2])} milliseconds, act ${Math.round(values[3])}`}
    >
      <span className="w-[16px] shrink-0 text-[11px] text-(--ink-3)">{n}</span>
      <div className="min-w-0 w-[150px] shrink-0">
        <div className="truncate font-mono text-[11px] text-(--ink)">{step.line}</div>
        <div className="truncate text-[10.5px] text-(--ink-3)">{step.text}</div>
      </div>
      <span
        aria-hidden
        className={`w-[12px] shrink-0 text-center text-[10px] font-bold ${ok ? 'text-[#0E7A50] dark:text-[#5CE0A8]' : 'text-[#E3365A] dark:text-[#FF5577]'}`}
      >
        {ok ? '✓' : '×'}
      </span>
      <div
        title={tooltip}
        className="flex h-[10px] items-center gap-[1px] overflow-hidden rounded"
        style={{ width }}
      >
        {values.map((v, i) => {
          const w = Math.max(0, Math.min(1, v / scale)) * width
          if (w <= 0) return null
          if (i === 3 && typeof step.waitedMs === 'number' && step.waitedMs > 0) {
            const ww = Math.min(w, (step.waitedMs / scale) * width)
            return (
              <span key={i} className="flex h-full shrink-0" style={{ width: w }}>
                <span
                  className="h-full rounded-l"
                  style={{
                    width: Math.max(1, w - ww),
                    background: CLOCK_COLORS[i],
                  }}
                />
                <span
                  className="h-full rounded-r"
                  style={{
                    width: ww,
                    background:
                      'repeating-linear-gradient(135deg, rgba(255,187,46,0.35) 0 2px, #FFBB2E 2px 3.4px)',
                  }}
                />
              </span>
            )
          }
          return (
            <span
              key={i}
              className="h-full shrink-0 rounded-[2px]"
              style={{ width: Math.max(1.5, w), background: CLOCK_COLORS[i] }}
            />
          )
        })}
      </div>
      <span className="ml-auto w-[58px] shrink-0 text-right font-mono text-[11.5px] font-semibold text-(--ink)">
        {formatSeconds(total)}
      </span>
    </div>
  )
}

/** History: tasks by day, each action with its six clocks (See, Send,
 *  Think, Act, App, Check), Replay in Dry-run and Copy log. */
function HistoryWindow({ history }: { history: TaskInfo[] }) {
  const [query, setQuery] = useState('')
  const [selection, setSelection] = useState<string | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)
  const visible = filterTasks(history, query)
  const detail = detailTask(history, query, selection)
  const selectedId = detail?.id ?? null
  const groups: [string, TaskInfo[]][] = ['Today', 'Yesterday', 'Earlier']
    .map((bucket) => [bucket, visible.filter((t) => dayBucket(t.started) === bucket)] as [string, TaskInfo[]])
    .filter(([, items]) => items.length > 0)
  const waited = detail ? (detail.steps ?? []).reduce((sum, s) => sum + (s.waitedMs ?? 0), 0) : 0
  const maxTotal = detail ? Math.max(1, ...(detail.steps ?? []).map(stepTotalMs)) : 1
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        post({ type: 'close' })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const onListKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (visible.length === 0) return
    const index = Math.max(0, visible.findIndex((t) => t.id === selectedId))
    let next = index
    if (event.key === 'ArrowDown') next = Math.min(visible.length - 1, index + 1)
    else if (event.key === 'ArrowUp') next = Math.max(0, index - 1)
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = visible.length - 1
    else return
    event.preventDefault()
    setSelection(visible[next].id)
  }
  const copyLog = () => {
    if (!detail) return
    const log = (detail.steps ?? [])
      .map((s) => `${s.line}\t${formatSeconds(stepTotalMs(s))}`)
      .join('\n')
    post({ type: 'copyLog', text: log })
  }
  const started = detail ? new Date(detail.started) : null
  const dayLabel = detail
    ? dayBucket(detail.started) === 'Earlier'
      ? started!.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
      : dayBucket(detail.started)
    : ''
  return (
    <Stage height={520}>
      <Scene tone={tone} />
      <GlassStyles />
      <div className="relative z-10 flex h-full w-full flex-col">
        <header className="flex h-[64px] shrink-0 items-center gap-2.5 px-6" {...drag(post)}>
          <Droplet size={28} />
          <span className="text-[18px] leading-none font-semibold text-(--ink)">History</span>
        </header>
        <div className="flex min-h-0 flex-1 gap-3 px-5">
          <aside className={`${PANEL} flex w-[250px] shrink-0 flex-col p-3`} aria-label="Task list">
            <GlassInput
              size="md"
              value={query}
              onValueChange={(next) => setQuery(next)}
              placeholder="Search tasks"
              aria-label="Search tasks"
              autoComplete="off"
              spellCheck={false}
              className="mb-2 w-full"
            />
            <div
              ref={listRef}
              role="listbox"
              tabIndex={0}
              aria-label="Tasks"
              aria-activedescendant={selectedId ? `task-${selectedId}` : undefined}
              onKeyDown={onListKey}
              className="min-h-0 flex-1 overflow-y-auto rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-[#3291FF]"
            >
              {groups.length === 0 ? (
                <p className="px-2 py-3 text-[12px] leading-4 text-(--ink-2)">
                  {query.trim() ? 'No tasks match your search' : 'No tasks yet'}
                </p>
              ) : (
                groups.map(([bucket, items]) => (
                  <div key={bucket} role="group" aria-label={bucket}>
                    <div className="px-2 pt-2 pb-1 text-[10.5px] font-semibold tracking-[0.08em] text-(--ink-3) uppercase">
                      {bucket}
                    </div>
                    {items.map((t) => (
                      <TaskHistoryRow
                        key={t.id}
                        task={t}
                        selected={t.id === selectedId}
                        onSelect={() => setSelection(t.id)}
                      />
                    ))}
                  </div>
                ))
              )}
            </div>
          </aside>
          <section
            className={`${PANEL} min-w-0 flex-1 overflow-y-auto px-5 py-4`}
            aria-label="Task details"
          >
            {detail ? (
              <div className="flex flex-col gap-3">
                <div>
                  <h1 className="text-[17px] leading-6 font-semibold text-(--ink)">{detail.title}</h1>
                  <p className="text-[11.5px] leading-4 text-(--ink-2)">
                    {`${dayLabel} ${started!.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} · ${detail.mode} · ${(detail.steps ?? []).length} actions · ${formatSeconds(taskDurationMs(detail))}${waited > 0 ? `, ${formatSeconds(waited)} of it waiting for you` : ''}`}
                  </p>
                </div>
                {(detail.notes ?? []).length > 0 ? (
                  <p className="rounded-xl bg-black/5 px-3 py-2.5 text-[12px] leading-4 text-(--ink-2) dark:bg-white/5">
                    {(detail.notes ?? []).join(' ')}
                  </p>
                ) : null}
                <div className="flex flex-wrap items-center gap-3" aria-hidden>
                  {CLOCK_NAMES.map((name, i) => (
                    <span key={name} className="flex items-center gap-1">
                      <span
                        className="inline-block size-[8px] rounded-[2px]"
                        style={{ background: CLOCK_COLORS[i] }}
                      />
                      <span className="text-[10.5px] text-(--ink-2)">{name}</span>
                    </span>
                  ))}
                  <span className="flex items-center gap-1">
                    <span
                      className="inline-block size-[8px] rounded-[2px]"
                      style={{
                        background:
                          'repeating-linear-gradient(135deg, rgba(255,187,46,0.35) 0 2px, #FFBB2E 2px 3.4px)',
                      }}
                    />
                    <span className="text-[10.5px] text-(--ink-2)">Waited for you</span>
                  </span>
                </div>
                <div className="flex flex-col divide-y divide-black/10 dark:divide-white/10" role="list" aria-label="Actions">
                  {(detail.steps ?? []).map((s, i) => (
                    <HistoryActionRow key={s.id} n={i + 1} step={s} scale={maxTotal} />
                  ))}
                </div>
                <div className="flex items-center gap-2">
                  <GlassButton size="md" onClick={() => post({ type: 'replay', text: detail.title })}>
                    Replay in Dry-run
                  </GlassButton>
                  <GlassButton size="md" disabled={(detail.steps ?? []).length === 0} onClick={copyLog}>
                    Copy log
                  </GlassButton>
                </div>
              </div>
            ) : (
              <p className="text-[13px] text-(--ink-2)">
                {query.trim() ? 'No tasks match your search' : 'No tasks yet'}
              </p>
            )}
          </section>
        </div>
        <footer className="flex h-[60px] shrink-0 items-center justify-between px-6">
          <span className="text-[12px] leading-4 text-(--ink-3)">
            Esc closes · ↑ ↓ choose a task · Replay runs in Dry-run
          </span>
          <GlassButton size="md" className="w-[96px]" onClick={() => post({ type: 'close' })}>
            Close
          </GlassButton>
        </footer>
      </div>
    </Stage>
  )
}

function UpdatePromptWindow({ prompt }: { prompt?: UpdatePromptInfo }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') post({ type: 'updatePrompt', action: 'later' })
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  return (
    <Stage height={360}>
      <Scene tone={tone} />
      <GlassStyles />
      <div className="relative z-10 flex h-full w-full flex-col">
        <header className="flex h-[64px] shrink-0 items-center gap-2.5 px-10" {...drag(post)}>
          <Droplet size={28} />
          <span className="text-[18px] leading-none font-semibold text-(--ink)">Freefall update</span>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-10">
          {prompt ? (
            <div className="flex flex-col gap-2.5">
              <h1 className="text-[17px] leading-6 font-semibold text-(--ink)">{prompt.title}</h1>
              {prompt.detail ? (
                <p className="text-[13px] leading-5 whitespace-pre-line text-(--ink-2)">{prompt.detail}</p>
              ) : null}
            </div>
          ) : null}
        </div>
        <footer className="flex h-[72px] shrink-0 items-center justify-end gap-2 px-10">
          {(prompt?.buttons ?? []).map((button, i) => (
            <GlassButton
              key={button.action}
              size="md"
              material={i === 0 ? 'tinted' : 'clear'}
              className={i === 0 ? 'bg-[#FF6233] text-white' : undefined}
              onClick={() => post({ type: 'updatePrompt', action: button.action })}
            >
              {button.label}
            </GlassButton>
          ))}
        </footer>
      </div>
    </Stage>
  )
}

export function App({ initial }: { initial: Received }) {
  const [status, setStatus] = useState<Status | undefined>(initial.status)
  const [firstRun, setFirstRun] = useState(initial.firstRun ?? '')
  const [info, setInfo] = useState<OnboardingInfo | undefined>(initial.onboarding)
  const [history, setHistory] = useState<TaskInfo[]>(initial.history ?? [])
  const [updatePrompt, setUpdatePrompt] = useState<UpdatePromptInfo | undefined>(initial.updatePrompt)
  const [updateNote, setUpdateNote] = useState<string | null>(initial.updateNote ?? null)
  useEffect(() => {
    const onMessage = (message: Received) => {
      if (message.status) setStatus(message.status)
      if (message.firstRun !== undefined) setFirstRun(message.firstRun)
      if (message.onboarding) setInfo(message.onboarding)
      if (message.history) setHistory(message.history)
      if (message.updatePrompt) setUpdatePrompt(message.updatePrompt)
      if (message.updateNote !== undefined) setUpdateNote(message.updateNote)
    }
    listeners.add(onMessage)
    onMessage(initial)
    return () => {
      listeners.delete(onMessage)
    }
  }, [initial])
  if (kind === 'onboarding')
    return (
      <Onboarding
        firstRun={firstRun}
        info={info}
        initialMemory={initial.memory}
        initialNotes={initial.notes}
        initialOpenNote={initial.openNote}
        initialShortcutNote={initial.shortcutNote}
      />
    )
  if (kind === 'update') return <UpdatePromptWindow prompt={updatePrompt} />
  if (kind === 'status') return <StatusWindow status={status} />
  if (kind === 'history') return <HistoryWindow history={history} />
  return <Ask status={status} updateNote={updateNote} />
}
