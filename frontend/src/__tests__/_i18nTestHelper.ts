/**
 * Shared i18n test helper.
 *
 * Resolves `t(key, params)` against the real English catalogue so component
 * tests assert the translated copy actually shown to operators (and catch a
 * missing key when a raw key is returned instead of copy).
 */
import en from '../i18n/locales/en.json'

type Params = Record<string, unknown>

function lookup(raw: unknown, key: string): unknown {
  let node: unknown = raw
  for (const part of key.split('.')) {
    if (node && typeof node === 'object' && part in (node as Record<string, unknown>)) {
      node = (node as Record<string, unknown>)[part]
    } else {
      return undefined
    }
  }
  return node
}

function interpolate(template: string, params?: Params): string {
  if (!params) return template
  return template.replace(/\{\{\s*(\w+)\s*\}\}/g, (_, name: string) => {
    const value = params[name]
    return value === undefined || value === null ? '' : String(value)
  })
}

export function tTest(key: string, options?: Params | string): string {
  const resolved = lookup(en as unknown, key)
  if (typeof resolved !== 'string') {
    if (typeof options === 'string') return options
    const fallback = options?.defaultValue
    return typeof fallback === 'string' ? fallback : key
  }
  if (typeof options === 'object' && options !== null) {
    return interpolate(resolved, options)
  }
  return interpolate(resolved)
}

/** True when the English catalogue contains a non-empty string for `key`. */
export function hasTranslation(key: string): boolean {
  const resolved = lookup(en as unknown, key)
  return typeof resolved === 'string' && resolved.trim().length > 0
}
