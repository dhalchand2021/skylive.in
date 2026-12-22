import { describe, expect, it } from 'vitest'
import { langFromLocale, tables, translate } from '../src/i18n'

describe('i18n', () => {
  it('has the same keys in Dutch and English, none empty', () => {
    expect(Object.keys(tables.nl).sort()).toEqual(Object.keys(tables.en).sort())
    for (const l of ['en', 'nl'] as const)
      for (const [k, v] of Object.entries(tables[l])) expect(v.trim(), `${l}:${k}`).not.toBe('')
  })
  it('follows the OS language: Dutch for nl, English otherwise', () => {
    expect(langFromLocale('nl-NL')).toBe('nl')
    expect(langFromLocale('nl_BE.UTF-8')).toBe('nl')
    expect(langFromLocale('en-US')).toBe('en')
    expect(langFromLocale('de-DE')).toBe('en')
    expect(langFromLocale('')).toBe('en')
    expect(langFromLocale(undefined)).toBe('en')
  })
  it('falls back to English, then to the key', () => {
    expect(translate('nl', 'tasks.stop')).toBe('Stop')
    expect(translate('nl', 'tray.quit')).toBe('Freefall afsluiten')
    expect(translate('nl', 'no.such')).toBe('no.such')
  })
  it('has no em dashes', () => {
    for (const l of ['en', 'nl'] as const)
      for (const v of Object.values(tables[l])) expect(v).not.toContain('—')
  })
})
