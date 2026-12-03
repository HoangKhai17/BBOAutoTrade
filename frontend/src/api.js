import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

export class ApiError extends Error {
  constructor(status, message, data) { super(message); this.status = status; this.data = data }
}

export async function api(path, { method = 'GET', body } = {}) {
  const res = await fetch(path, {
    method, credentials: 'same-origin',
    headers: body !== undefined ? { 'content-type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  let data = null
  try { data = await res.json() } catch { /* empty body */ }
  if (!res.ok) {
    const msg = typeof data?.detail === 'string' ? data.detail : `Lỗi ${res.status}`
    if (res.status === 401 && !path.startsWith('/api/auth/login')) window.dispatchEvent(new Event('r1:unauth'))
    throw new ApiError(res.status, msg, data)
  }
  return data
}

export const useApi = (key, path, opts = {}) => useQuery({ queryKey: [key], queryFn: () => api(path), ...opts })

const wsUrl = p => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${p}`

// which queries to refresh when a bot file changes
const FILE_KEYS = {
  'state.json': ['positions', 'evals', 'equity'], 'equity.jsonl': ['equity'], 'evals.jsonl': ['evals'],
  'pending.json': ['pending'], 'dashboard.json': ['mempool', 'dashboard'], 'config.json': ['config'],
}

export function useLive(enabled) {
  const qc = useQueryClient()
  const [connected, setConnected] = useState(false)
  useEffect(() => {
    if (!enabled) return
    let ws, timer, closed = false
    const open = () => {
      ws = new WebSocket(wsUrl('/ws/live'))
      ws.onopen = () => setConnected(true)
      ws.onmessage = ev => {
        const m = JSON.parse(ev.data)
        if (m.status) qc.setQueryData(['status'], m.status)
        const keys = new Set((m.changed || []).flatMap(f => FILE_KEYS[f] || []))
        keys.forEach(k => qc.invalidateQueries({ queryKey: [k] }))
      }
      ws.onclose = ev => { setConnected(false); if (ev.code === 4401) window.dispatchEvent(new Event('r1:unauth')); else if (!closed) timer = setTimeout(open, 3000) }
    }
    open()
    return () => { closed = true; clearTimeout(timer); ws && ws.close() }
  }, [enabled, qc])
  return connected
}

export function useLogs(paused) {
  const [lines, setLines] = useState([])
  const [connected, setConnected] = useState(false)
  const pausedRef = useRef(paused); pausedRef.current = paused
  const buf = useRef([])
  useEffect(() => {
    let ws, timer, closed = false
    const open = () => {
      ws = new WebSocket(wsUrl('/ws/logs'))
      ws.onopen = () => setConnected(true)
      ws.onmessage = ev => {
        const m = JSON.parse(ev.data)
        buf.current = (m.type === 'init' ? m.lines : buf.current.concat(m.lines)).slice(-600)
        if (!pausedRef.current) setLines(buf.current)
      }
      ws.onclose = () => { setConnected(false); if (!closed) timer = setTimeout(open, 3000) }
    }
    open()
    return () => { closed = true; clearTimeout(timer); ws && ws.close() }
  }, [])
  useEffect(() => { if (!paused) setLines(buf.current) }, [paused])
  return { lines, connected }
}
