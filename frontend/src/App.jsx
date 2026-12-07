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
        <Dot c={s.state === 'running' && s.healthy === false ? 'bg-amber-500' : STATE_DOT[s.state]} />{STATE_TXT[s.state]}<span className="hidden sm:inline">{conn}</span><span className="text-mute text-xs">▾</span>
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
  const lv = useApi('live', '/api/live', { refetchInterval: 20000, enabled: authed })
  const liveOn = !!lv.data?.enabled
  const [view, setView] = useState('paper')
  useEffect(() => { if (!liveOn && view === 'live') setView('paper') }, [liveOn, view])
  const get = () => (location.hash.replace('#/', '') || 'dashboard').split('/')
  const [route, setRoute] = useState(get())
  const [navOpen, setNavOpen] = useState(false)
  useEffect(() => { const f = () => { setRoute(get()); setNavOpen(false) }; addEventListener('hashchange', f); return () => removeEventListener('hashchange', f) }, [])
  useEffect(() => { const f = () => qc.setQueryData(['me'], null) || qc.invalidateQueries({ queryKey: ['me'] }); addEventListener('r1:unauth', f); return () => removeEventListener('r1:unauth', f) }, [qc])

  if (me.isLoading) return <div className="h-screen grid place-items-center"><Spinner className="!w-6 !h-6" /></div>
  if (!authed || !me.data) return <Login onDone={() => qc.invalidateQueries()} />

  const [page, sub] = route
  const cur = NAV.find(n => n.id === page) || NAV[0]
  const logout = async () => { await api('/api/auth/logout', { method: 'POST' }); qc.clear(); location.hash = ''; location.reload() }
  return (
    <div className="h-screen w-screen overflow-hidden flex">
      {navOpen && <div className="fixed inset-0 z-40 bg-ink/40 backdrop-blur-[1px] md:hidden" onClick={() => setNavOpen(false)} />}
      <aside className={cx('sidebar fixed z-50 inset-y-0 left-0 transition-transform duration-200 md:static md:translate-x-0', navOpen ? 'translate-x-0' : '-translate-x-full')}>
        <div className="flex items-center gap-3 px-2 py-3 mb-3">
          <img src="/logo_meme.webp" alt="logo" className="w-11 h-11 object-contain shrink-0" style={{ filter: 'drop-shadow(0 3px 6px rgba(0,0,0,.45))' }} />
          <div><div className="text-sm font-semibold leading-tight text-white">R01 Trader</div><div className={cx('text-[11px]', view === 'live' ? 'text-[#ff9ba3]' : 'text-[#9aa0c8]')}>{view === 'live' ? 'Live' : 'Paper'} · BSC</div></div>
        </div>
        <div className="px-2 pb-1.5 text-[11px] font-medium text-[#7b82ad] uppercase tracking-wider">Menu</div>
        <nav className="space-y-1">
          {NAV.map(n => (
            <a key={n.id} href={`#/${n.id}`} onClick={() => setNavOpen(false)} className={cx('flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition', cur.id === n.id ? 'bg-white text-accent shadow-[0_2px_6px_rgba(10,12,30,.35),0_10px_20px_-6px_rgba(79,70,229,.45)]' : 'text-[#aeb4dd] hover:bg-white/10 hover:text-white')}>
              <span className="w-5 text-center text-base">{n.icon}</span>{n.label}
            </a>
          ))}
        </nav>
        <div className={cx('mt-auto rounded-xl border p-3 text-xs', view === 'live' ? 'bg-[#ff6b7415] border-[#ff6b7440] text-[#ffb4bd]' : 'bg-white/[.07] border-white/10 text-[#9aa0c8]')} style={{ boxShadow: '0 1px 0 rgba(255,255,255,.06) inset' }}>
          <div className={cx('text-sm font-medium', view === 'live' ? 'text-[#ff9ba3]' : 'text-white')}>Chế độ {view === 'live' ? 'Live' : 'Paper'}</div>
          <div className="mt-1">{view === 'live' ? (lv.data?.dry_run ? 'DRY-RUN — chưa gửi tx thật' : 'ĐANG GỬI TX THẬT') : 'Không dùng tiền thật'}</div>
        </div>
      </aside>
      <div className="flex-1 min-w-0 h-full flex flex-col">
        <div className="toolbar">
          <button onClick={() => setNavOpen(true)} aria-label="Menu" className="md:hidden w-9 h-9 -ml-1 mr-1 rounded-lg grid place-items-center text-ink hover:bg-bg shrink-0 text-lg">☰</button>
          <div className="min-w-0 flex-1"><h1 className="text-base md:text-lg font-semibold leading-tight truncate">{cur.title}</h1><p className="text-xs text-mute truncate">{cur.id === 'dashboard' && view === 'live' ? 'Live trading · giao dịch thật (song song paper)' : cur.sub}</p></div>
          <div className="ml-auto flex items-center gap-2 md:gap-4">
            {liveOn && (
              <div className="flex p-0.5 bg-bg rounded-full border border-line text-xs font-medium">
                <button onClick={() => setView('paper')} className={cx('px-3 py-1.5 rounded-full transition', view === 'paper' ? 'bg-white shadow-[0_1px_2px_rgba(20,26,46,.12)] text-accent' : 'text-mute hover:text-ink')}>Paper</button>
                <button onClick={() => setView('live')} className={cx('px-3 py-1.5 rounded-full transition flex items-center gap-1.5', view === 'live' ? 'bg-white shadow-[0_1px_2px_rgba(20,26,46,.12)] text-down' : 'text-mute hover:text-ink')}><span className={cx('w-1.5 h-1.5 rounded-full', view === 'live' ? 'bg-down' : 'bg-down/40')} />Live</button>
              </div>
            )}
            {!live && <span className="hidden md:inline-block text-[11px] text-amber-600 border border-amber-200 bg-amber-50 rounded-full px-2 py-0.5">Mất kết nối realtime, đang thử lại…</span>}
            <StatusButton />
            <button onClick={logout} title="Đăng xuất" className="w-9 h-9 rounded-full grid place-items-center text-xs font-semibold text-accent bg-accentbg border border-white" style={{ boxShadow: '0 2px 6px rgba(20,26,46,.12)' }}>{(me.data.user || 'A').slice(0, 2).toUpperCase()}</button>
          </div>
        </div>
        <div className="workspace">
          {cur.id === 'dashboard' ? <Dashboard key={sub + view} tab0={sub || 'open'} view={view} /> : cur.id === 'config' ? <Config /> : <Control />}
        </div>
      </div>
    </div>
  )
}
