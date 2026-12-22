import { useEffect, useId, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react'

import { GlassLayer } from './components/liquid-glass/glass-layer'

export type Tone = 'dark' | 'light'

/**
 * The colour scene behind the glass, as the kit's own example: a deep wall, four
 * colour discs and a 35% scrim. The clear glass has colour to bend and a frosted
 * card or field has colour to take.
 */
export function Scene({ tone }: { tone: Tone }) {
  const light = tone === 'light'
  return (
    <div
      aria-hidden
      className="pointer-events-none absolute inset-0 overflow-hidden"
      style={{ background: light ? '#E9EEF9' : '#0B1030' }}
    >
      <span className="absolute -top-24 -left-16 size-80 rounded-full" style={{ background: light ? '#7CB8FF' : '#22D3EE' }} />
      <span className="absolute -top-32 right-4 size-72 rounded-full" style={{ background: light ? '#B79CFF' : '#A855F7' }} />
      <span className="absolute -right-20 -bottom-28 size-96 rounded-full" style={{ background: light ? '#FFC48C' : '#EC4899' }} />
      <span className="absolute -bottom-40 left-24 size-80 rounded-full" style={{ background: light ? '#FF9DC2' : '#1D4ED8' }} />
      <span className="absolute inset-0" style={{ background: light ? 'rgba(255, 255, 255, 0.35)' : 'rgba(0, 0, 0, 0.35)' }} />
    </div>
  )
}

/** The Freefall droplet: orange liquid glass, with a rim light and a highlight. */
export function Droplet({ size = 32, className = '' }: { size?: number; className?: string }) {
  const id = useId().replace(/[^a-zA-Z0-9]/g, '')
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden className={`shrink-0 ${className}`}>
      <defs>
        <linearGradient id={`${id}b`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#FFB07A" />
          <stop offset="1" stopColor="#F0582B" />
        </linearGradient>
        <radialGradient id={`${id}s`} cx="0.35" cy="0.4" r="0.42">
          <stop offset="0" stopColor="#FFFFFF" stopOpacity="0.78" />
          <stop offset="1" stopColor="#FFFFFF" stopOpacity="0" />
        </radialGradient>
      </defs>
      <path d="M32 5C39 17 50 26 50 39a18 18 0 0 1-36 0c0-13 12-22 18-34Z" fill={`url(#${id}b)`} />
      <path
        d="M32 5C39 17 50 26 50 39a18 18 0 0 1-36 0c0-13 12-22 18-34Z"
        fill="none"
        stroke="#FFFFFF"
        strokeOpacity="0.45"
        strokeWidth="1.6"
      />
      <ellipse cx="26" cy="33" rx="9" ry="6" transform="rotate(-24 26 33)" fill={`url(#${id}s)`} />
      <path d="M20 46a14 14 0 0 0 22 2" fill="none" stroke="#7A1E08" strokeOpacity="0.25" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

/**
 * A clear glass pill that holds still under the pointer: a provider pill, the
 * "First run" badge or the status pill. It is the kit's own GlassLayer (bend,
 * rim light, shadow) in a host of our own; its CSS below is the kit's fallback
 * look before WebGL2 draws and where WebGL2 is missing.
 */
export function GlassPill({
  className = '',
  style,
  tint = 0.6,
  children,
}: {
  className?: string
  style?: CSSProperties
  tint?: number
  children?: ReactNode
}) {
  return (
    <div
      data-glass-host=""
      style={style}
      className={`relative inline-flex shrink-0 items-center justify-center rounded-full border border-black/10 bg-white/60 font-semibold whitespace-nowrap text-neutral-900 shadow-sm backdrop-blur-md select-none dark:border-white/15 dark:bg-white/10 dark:text-white data-[glass-tone=dark]:text-white data-[glass-tone=light]:text-neutral-900 ${className}`}
    >
      <GlassLayer material="clear" tint={tint} swell={false} pull={false} />
      {children}
    </div>
  )
}

/** A button of words alone (Quit): no glass, so the glass stays for what matters. */
export function QuietButton({
  className = '',
  onClick,
  children,
}: {
  className?: string
  onClick?: () => void
  children?: ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`h-12 shrink-0 cursor-pointer rounded-full px-4 text-[15px] font-semibold whitespace-nowrap text-(--ink-2) outline-none transition-colors hover:bg-white/10 hover:text-(--ink) focus-visible:ring-2 focus-visible:ring-[#3291FF] active:bg-black/10 dark:hover:bg-white/10 ${className}`}
    >
      {children}
    </button>
  )
}

/**
 * The 800 px-wide stage of a window (800×760 or 800×620), scaled to the CSS
 * width WebView2 has at this monitor's DPI. Every position inside is logical px,
 * as the kit's own pages are at 96 dpi: 13 px text is 13 px on screen at 125%.
 */
export function Stage({ height, children }: { height: number; children: ReactNode }) {
  const [scale, setScale] = useState(() => (typeof window === 'undefined' ? 1 : window.innerWidth / 800))
  useEffect(() => {
    const update = () => setScale(window.innerWidth / 800)
    update()
    window.addEventListener('resize', update)
    return () => window.removeEventListener('resize', update)
  }, [])
  return (
    <div className="relative h-full w-full overflow-hidden">
      <div className="absolute top-0 left-0 origin-top-left" style={{ width: 800, height, transform: `scale(${scale})` }}>
        {children}
      </div>
    </div>
  )
}

/** The header drags the window: the tray app runs it (WM_NCLBUTTONDOWN, HTCAPTION). */
export function drag(post: (message: Record<string, unknown>) => void) {
  return {
    'data-drag': '',
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      if (event.button === 0) post({ type: 'drag' })
    },
  }
}
