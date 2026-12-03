import React, { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import Dashboard from './Dashboard.jsx'
import Config from './Config.jsx'
import Control from './Control.jsx'
import Login from './Login.jsx'
import { Dot, Spinner, cx, fmtDur } from './ui.jsx'
import { api, useApi, useLive } from './api.js'

const NAV = [
  { id: 'dashboard', label: 'Tổng quan', icon: '◧', title: 'Tổng quan', sub: 'Paper trading · sổ lệnh song song' },
  { id: 'config', label: 'Cấu hình', icon: '☰', title: 'Cấu hình', sub: 'Thông số của bot' },
  { id: 'control', label: 'Điều khiển', icon: '⏻', title: 'Điều khiển', sub: 'Chạy, dừng và nhật ký' },
]
export const STATE_TXT = { running: 'Bot đang chạy', stopped: 'Bot đã dừng', starting: 'Bot đang khởi động', stale: 'Bot không phản hồi' }
export const STATE_DOT = { running: 'bg-up', stopped: 'bg-mute', starting: 'bg-amber-500', stale: 'bg-down' }

function StatusPopover({ s }) {
  return (
    <div className="float absolute right-0 top-12 w-[400px] p-4 z-40 text-left">
      <div className="text-xs text-mute mb-3">Kết nối</div>
      <div className="space-y-3">
        {s.health.map(h => (
          <div key={h.k} className="flex items-start gap-3"><span className="mt-1.5"><Dot c={h.ok == null ? 'bg-mute/50' : h.ok ? 'bg-up' : 'bg-down'} /></span>
            <div className="min-w-0"><div className="text-sm font-medium text-ink">{h.k}</div><div className="text-xs text-mute truncate">{h.ok == null ? 'Chưa có dữ liệu' : `${h.detail} · ${h.sub}`}</div></div></div>
        ))}
      </div>
      <div className="mt-4 pt-3 border-t border-line/80 text-xs text-mute flex justify-between">
        <span>{s.uptime_s != null ? `Chạy ${fmtDur(s.uptime_s)}` : 'Chưa chạy'}</span>
        <span>{s.heartbeat_age_s != null ? `Heartbeat ${s.heartbeat_age_s}s trước` : ''}</span>
      </div>
    </div>
  )
}

function StatusButton() {
  const { data: s } = useApi('status', '/api/status', { refetchInterval: 15000 })
  const [open, setOpen] = useState(false)
  if (!s) return <span className="btn btn-ghost !py-2 !rounded-full"><Spinner />Đang kiểm tra…</span>
  const conn = s.state !== 'running' ? '' : s.healthy == null ? ' · đang kết nối' : s.healthy ? ' · kết nối tốt' : ' · có kết nối lỗi'
  return (
    <div className="relative">
      <button onClick={() => setOpen(!open)} className="btn btn-ghost !py-2 !rounded-full">
        <Dot c={s.state === 'running' && s.healthy === false ? 'bg-amber-500' : STATE_DOT[s.state]} />{STATE_TXT[s.state]}{conn}<span className="text-mute text-xs">▾</span>
      </button>
      {open && <StatusPopover s={s} />}
    </div>
  )
}

export default function App() {
  const qc = useQueryClient()
  const me = useQuery({ queryKey: ['me'], queryFn: () => api('/api/auth/me'), retry: false })
  const authed = me.isSuccess
  const live = useLive(authed)
  const get = () => (location.hash.replace('#/', '') || 'dashboard').split('/')
  const [route, setRoute] = useState(get())
  useEffect(() => { const f = () => setRoute(get()); addEventListener('hashchange', f); return () => removeEventListener('hashchange', f) }, [])
  useEffect(() => { const f = () => qc.setQueryData(['me'], null) || qc.invalidateQueries({ queryKey: ['me'] }); addEventListener('r1:unauth', f); return () => removeEventListener('r1:unauth', f) }, [qc])

  if (me.isLoading) return <div className="h-screen grid place-items-center"><Spinner className="!w-6 !h-6" /></div>
  if (!authed || !me.data) return <Login onDone={() => qc.invalidateQueries()} />

  const [page, sub] = route
  const cur = NAV.find(n => n.id === page) || NAV[0]
  const logout = async () => { await api('/api/auth/logout', { method: 'POST' }); qc.clear(); location.hash = ''; location.reload() }
  return (
    <div className="h-screen w-screen overflow-hidden flex">
      <aside className="sidebar">
        <div className="flex items-center gap-3 px-2 py-3 mb-3">
          <div className="w-9 h-9 rounded-xl grid place-items-center text-white font-bold text-xs" style={{ background: 'linear-gradient(145deg,#7a72ff,#4338ca)', boxShadow: '0 6px 12px rgba(79,70,229,.35), 0 1px 0 rgba(255,255,255,.4) inset' }}>R1</div>
          <div><div className="text-sm font-semibold leading-tight">R1 Trader</div><div className="text-[11px] text-mute">Paper · BSC</div></div>
        </div>
        <div className="px-2 pb-1.5 text-[11px] font-medium text-mute uppercase tracking-wider">Menu</div>
        <nav className="space-y-1">
          {NAV.map(n => (
            <a key={n.id} href={`#/${n.id}`} className={cx('flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition', cur.id === n.id ? 'bg-white text-accent shadow-[0_1px_2px_rgba(20,26,46,.10),0_6px_12px_rgba(79,70,229,.12)]' : 'text-sub hover:bg-white/60')}>
              <span className="w-5 text-center text-base">{n.icon}</span>{n.label}
            </a>
          ))}
        </nav>
        <div className="mt-auto rounded-xl bg-white/70 border border-white p-3 text-xs text-mute" style={{ boxShadow: '0 2px 6px rgba(20,26,46,.06)' }}>
          <div className="text-sm font-medium text-ink">Chế độ Paper</div>
          <div className="mt-1">Không dùng tiền thật</div>
        </div>
      </aside>
      <div className="flex-1 min-w-0 h-full flex flex-col">
        <div className="toolbar">
          <div><h1 className="text-lg font-semibold leading-tight">{cur.title}</h1><p className="text-xs text-mute">{cur.sub}</p></div>
          <div className="ml-auto flex items-center gap-4">
            {!live && <span className="text-[11px] text-amber-600 border border-amber-200 bg-amber-50 rounded-full px-2 py-0.5">Mất kết nối realtime, đang thử lại…</span>}
            <StatusButton />
            <button onClick={logout} title="Đăng xuất" className="w-9 h-9 rounded-full grid place-items-center text-xs font-semibold text-accent bg-accentbg border border-white" style={{ boxShadow: '0 2px 6px rgba(20,26,46,.12)' }}>{(me.data.user || 'A').slice(0, 2).toUpperCase()}</button>
          </div>
        </div>
        <div className="workspace">
          {cur.id === 'dashboard' ? <Dashboard key={sub} tab0={sub || 'open'} /> : cur.id === 'config' ? <Config /> : <Control />}
        </div>
      </div>
    </div>
  )
}
