import React from 'react'
export const cx = (...a) => a.filter(Boolean).join(' ')
export const usd = (v, d = 2) => v == null || isNaN(v) ? '—' : (v < 0 ? '−' : '') + '$' + Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
export const pct = (v, d = 1) => v == null || isNaN(v) ? '—' : (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d) + '%'
export const clr = v => v > 0 ? 'text-up' : v < 0 ? 'text-down' : 'text-sub'
export const px = v => v == null ? '—' : '$' + (v >= 1 ? v.toFixed(3) : v >= 0.01 ? v.toFixed(4) : v.toPrecision(3))
export const short = a => a ? `${a.slice(0, 6)}…${a.slice(-4)}` : '—'
const TZ = 'Asia/Ho_Chi_Minh'
const _f = new Intl.DateTimeFormat('en-GB', { timeZone: TZ, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
export const fmtTime = ts => { if (!ts) return '—'; const p = Object.fromEntries(_f.formatToParts(new Date(ts * 1000)).map(x => [x.type, x.value])); return `${p.day}/${p.month} ${p.hour}:${p.minute}` }
export const fmtDur = s => {
  if (s == null) return '—'
  s = Math.max(0, Math.round(s))
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60)
  return d ? `${d} ngày ${h} giờ` : h ? `${h} giờ ${m} phút` : m ? `${m} phút` : `${s} giây`
}
export const Dot = ({ c = 'bg-up' }) => <span className={cx('inline-block w-2 h-2 rounded-full shrink-0', c)} />
export function Tip({ children }) {
  return <span className="tip ml-1.5 cursor-help"><span className="w-4 h-4 rounded-full border border-line text-[10px] text-mute grid place-items-center bg-white">?</span><span className="tipbox">{children}</span></span>
}
export function Tabs({ tabs, value, onChange }) {
  return (
    <div className="flex items-center gap-1 px-3 md:px-4 py-3 border-b border-line bg-white overflow-x-auto">
      <div className="inline-flex p-1 rounded-xl bg-bg shrink-0" style={{ boxShadow: 'inset 0 1px 2px rgba(20,26,46,.08)' }}>
        {tabs.map(t => (
          <button key={t.id} onClick={() => onChange(t.id)} className={cx('px-3 md:px-4 py-1.5 text-sm font-medium rounded-lg transition whitespace-nowrap', value === t.id ? 'bg-white text-accent shadow-[0_1px_2px_rgba(20,26,46,.12),0_4px_8px_rgba(20,26,46,.08)]' : 'text-mute hover:text-ink')}>
            {t.label}{t.count != null && <span className={cx('ml-2 text-xs', value === t.id ? 'text-accent/70' : 'text-mute')}>{t.count}</span>}
          </button>
        ))}
      </div>
    </div>
  )
}
export const Spinner = ({ className = '' }) => <span className={cx('inline-block w-4 h-4 rounded-full border-2 border-accent/25 border-t-accent animate-spin', className)} />
export function Empty({ title, children, icon = '◌' }) {
  return (
    <div className="flex flex-col items-center justify-center text-center py-14 px-6 h-full">
      <div className="w-11 h-11 rounded-2xl bg-bg border border-line grid place-items-center text-mute text-lg">{icon}</div>
      <div className="mt-3 text-sm font-medium text-ink">{title}</div>
      {children && <div className="mt-1 text-sm text-mute max-w-md">{children}</div>}
    </div>
  )
}
export function Loading({ label = 'Đang tải…' }) {
  return <div className="flex items-center justify-center gap-3 py-14 text-sm text-mute h-full"><Spinner />{label}</div>
}
export function ErrorBox({ error, onRetry }) {
  return (
    <div className="flex flex-col items-center justify-center py-12 text-center h-full">
      <div className="text-sm font-medium text-down">Không tải được dữ liệu</div>
      <div className="text-xs text-mute mt-1">{error?.message || String(error)}</div>
      {onRetry && <button onClick={onRetry} className="btn btn-ghost !py-1.5 mt-3">Thử lại</button>}
    </div>
  )
}
export function Modal({ open, title, children, onClose, footer, wide }) {
  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-ink/30 backdrop-blur-[2px] p-6" onMouseDown={onClose}>
      <div className={cx('float !bg-white w-full p-6', wide ? 'max-w-3xl' : 'max-w-md')} onMouseDown={e => e.stopPropagation()}>
        <h3 className="text-base font-semibold">{title}</h3>
        <div className="mt-3 text-sm text-sub">{children}</div>
        {footer && <div className="mt-6 flex justify-end gap-3">{footer}</div>}
      </div>
    </div>
  )
}
export function Toast({ toast }) {
  if (!toast) return null
  return <div className={cx('fixed bottom-6 right-6 z-50 float !bg-white px-4 py-3 text-sm max-w-sm', toast.ok === false ? '!border-down/40 text-down' : 'text-ink')}>{toast.msg}</div>
}
