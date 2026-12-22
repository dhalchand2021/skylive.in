import type { HistoryEntry } from './types'

export function filterEntries(entries: HistoryEntry[], query: string): HistoryEntry[] {
  const q = query.trim().toLowerCase()
  return q ? entries.filter((e) => e.text.toLowerCase().includes(q)) : entries
}

export type DayGroup = 'today' | 'yesterday' | 'earlier'

export function dayGroup(ms: number, now: Date = new Date()): DayGroup {
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const diff = Math.round((day(now) - day(new Date(ms))) / 86_400_000)
  return diff <= 0 ? 'today' : diff === 1 ? 'yesterday' : 'earlier'
}

export function groupEntries(entries: HistoryEntry[], now: Date = new Date()): [DayGroup, HistoryEntry[]][] {
  const groups: Record<DayGroup, HistoryEntry[]> = { today: [], yesterday: [], earlier: [] }
  for (const e of entries) groups[dayGroup(e.started_ms, now)].push(e)
  return (['today', 'yesterday', 'earlier'] as const).filter((g) => groups[g].length).map((g) => [g, groups[g]])
}
