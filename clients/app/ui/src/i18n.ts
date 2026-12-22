import { computed, ref } from 'vue'
import en from '../../locales/en.json'
import nl from '../../locales/nl.json'
import type { Lang } from './types'

export const tables: Record<Lang, Record<string, string>> = { en, nl }

/** Dutch only for `nl`, `nl-NL`, `nl_BE`; everything else is English. */
export function langFromLocale(locale: string | undefined | null): Lang {
  const primary = (locale ?? '').split(/[-_.@]/)[0]?.toLowerCase()
  return primary === 'nl' ? 'nl' : 'en'
}

export const lang = ref<Lang>(langFromLocale(typeof navigator === 'undefined' ? '' : navigator.language))

export function translate(l: Lang, key: string): string {
  return tables[l][key] ?? tables.en[key] ?? key
}

export const t = (key: string): string => translate(lang.value, key)
export const language = computed(() => lang.value)

export function setLang(l: Lang): void {
  lang.value = l
  if (typeof document !== 'undefined') document.documentElement.lang = l
}

/** `{s}`-style placeholders. */
export function format(key: string, vars: Record<string, string | number>): string {
  return t(key).replace(/\{(\w+)\}/g, (m, k: string) => (k in vars ? String(vars[k]) : m))
}
