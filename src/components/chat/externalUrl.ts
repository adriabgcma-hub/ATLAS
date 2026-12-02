import { isTauri } from '@tauri-apps/api/core'

/** Solo http/https: fuera del webview no se abren esquemas locales ni rutas. */
export function externalUrl(href?: string): string | null {
  const value = href?.trim()
  if (!value || !/^https?:\/\//i.test(value)) return null
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.toString() : null
  } catch {
    return null
  }
}

/** Abre en el navegador del sistema; el webview de Tauri no abre pestañas. */
export async function openExternal(url: string): Promise<void> {
  if (isTauri()) {
    const { openUrl } = await import('@tauri-apps/plugin-opener')
    await openUrl(url)
    return
  }
  window.open(url, '_blank', 'noopener,noreferrer')
}
