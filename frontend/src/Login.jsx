import React, { useState } from 'react'
import { api } from './api.js'
import { Spinner } from './ui.jsx'

export default function Login({ onDone }) {
  const [u, setU] = useState('admin'), [p, setP] = useState(''), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const submit = async e => {
    e.preventDefault(); setBusy(true); setErr('')
    try { await api('/api/auth/login', { method: 'POST', body: { username: u, password: p } }); onDone() }
    catch (x) { setErr(x.message) } finally { setBusy(false) }
  }
  return (
    <div className="h-screen w-screen grid place-items-center" style={{ background: 'radial-gradient(900px 520px at 15% -10%, #d9deff 0%, transparent 60%), radial-gradient(800px 480px at 100% 110%, #dcecff 0%, transparent 55%), #eef0f6' }}>
      <form onSubmit={submit} className="card w-[400px] p-8" style={{ boxShadow: '0 1px 0 #fff inset,0 2px 4px rgba(20,26,46,.06),0 24px 48px -12px rgba(40,50,110,.30)' }}>
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl grid place-items-center text-white font-bold text-xs" style={{ background: 'linear-gradient(145deg,#7a72ff,#4338ca)', boxShadow: '0 6px 12px rgba(79,70,229,.35)' }}>R1</div>
          <div><div className="text-lg font-semibold leading-tight">R1 Trader</div><div className="text-xs text-mute">Đăng nhập quản trị</div></div>
        </div>
        <label className="block mt-7 text-sm font-medium">Tên đăng nhập</label>
        <input className="inp mt-1.5" value={u} onChange={e => setU(e.target.value)} autoComplete="username" />
        <label className="block mt-4 text-sm font-medium">Mật khẩu</label>
        <input className="inp mt-1.5" type="password" value={p} onChange={e => setP(e.target.value)} autoComplete="current-password" autoFocus />
        {err && <div className="mt-4 text-sm text-down bg-downbg rounded-lg px-3 py-2">{err}</div>}
        <button disabled={busy || !p} className="btn btn-primary w-full mt-6 disabled:opacity-60">{busy && <Spinner className="!border-white/40 !border-t-white" />}Đăng nhập</button>
        <p className="text-[11px] text-mute mt-5 text-center">Chế độ Paper · không dùng tiền thật</p>
      </form>
    </div>
  )
}
