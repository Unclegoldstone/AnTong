import type { Mode } from './types'

export const connectionStorageKey = 'antong:backend-connection'

export function readBackendConnection(storage: Pick<Storage, 'getItem'>): { mode: Mode; baseUrl: string } | null {
  try {
    const value = JSON.parse(storage.getItem(connectionStorageKey) || 'null')
    if (!value || !['api', 'mock'].includes(value.mode) || typeof value.baseUrl !== 'string') return null
    const url = new URL(value.baseUrl)
    if (!['http:', 'https:'].includes(url.protocol)) return null
    return { mode: value.mode, baseUrl: value.baseUrl }
  } catch { return null }
}
