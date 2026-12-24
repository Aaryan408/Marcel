import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'

function useMedia(query: string) {
  return useSyncExternalStore((f) => { const m = matchMedia(query); m.addEventListener('change', f); return () => m.removeEventListener('change', f) }, () => matchMedia(query).matches)
}
export const useDesktop = () => useMedia('(min-width: 861px)')

export function useStored(key: string, first: boolean) {
  const [on, setOn] = useState(() => { try { return (localStorage.getItem(key) ?? String(first)) === 'true' } catch { return first } })
  const set = useCallback((v: boolean) => { setOn(v); try { localStorage.setItem(key, String(v)) } catch { /* private mode */ } }, [key])
  return [on, set] as const
}

/** Follows the system until the user chooses. index.html applies the first value before anything is drawn. */
export function useTheme() {
  const system = useMedia('(prefers-color-scheme: dark)')
  const [chosen, setChosen] = useState(() => { try { return localStorage.getItem('theme') } catch { return null } })
  const dark = chosen ? chosen === 'dark' : system
  useEffect(() => { document.documentElement.dataset.theme = dark ? 'dark' : 'light' }, [dark])
  return { dark, toggle: () => { const t = dark ? 'light' : 'dark'; setChosen(t); try { localStorage.setItem('theme', t) } catch { /* private mode */ } } }
}
