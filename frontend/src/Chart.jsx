import React from 'react'
const COLORS = ['#a3aab8', '#4f46e5', '#0ea5e9', '#f59e0b']
const TZ = 'Asia/Ho_Chi_Minh'
export const seriesColor = i => COLORS[i % COLORS.length]

export default function Chart({ points, keys, bank = 150, w = 1100, h = 280 }) {
  const P = { l: 52, r: 14, t: 12, b: 26 }
  const vals = points.flatMap(p => keys.map(k => p.eq[k]).filter(v => v != null))
  const lo0 = Math.min(...vals, bank), hi0 = Math.max(...vals, bank)
  const pad = Math.max((hi0 - lo0) * 0.12, 0.5)
  const step = niceStep((hi0 - lo0 + 2 * pad) / 3)
  const min = Math.floor((lo0 - pad) / step) * step, max = min + Math.ceil((hi0 + pad - min) / step) * step
  const t0 = points[0].t, t1 = points[points.length - 1].t, span = Math.max(t1 - t0, 1)
  const x = t => P.l + ((t - t0) / span) * (w - P.l - P.r)
  const y = v => P.t + (1 - (v - min) / (max - min)) * (h - P.t - P.b)
  const line = k => points.filter(p => p.eq[k] != null).map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.eq[k]).toFixed(1)}`).join(' ')
  const ticks = []; for (let v = min; v <= max + 1e-9; v += step) ticks.push(v)
  const fmt = span < 86400 * 1.5 ? { hour: '2-digit', minute: '2-digit', hour12: false } : { day: '2-digit', month: '2-digit' }
  const xt = [0, 1 / 3, 2 / 3, 1].map(f => t0 + f * span)
  const main = keys[keys.length - 1]
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-auto block">
      <defs><linearGradient id="ga" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="#4f46e5" stopOpacity=".12" /><stop offset="1" stopColor="#4f46e5" stopOpacity="0" /></linearGradient></defs>
      {ticks.map((t, i) => <g key={i}><line x1={P.l} x2={w - P.r} y1={y(t)} y2={y(t)} stroke="#eceef2" /><text x={P.l - 8} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#8a93a3">${+t.toFixed(2)}</text></g>)}
      <line x1={P.l} x2={w - P.r} y1={y(bank)} y2={y(bank)} stroke="#c3c9d4" strokeDasharray="4 4" />
      {xt.map((t, i) => <text key={i} x={x(t)} y={h - 6} textAnchor={i === 0 ? 'start' : i === 3 ? 'end' : 'middle'} fontSize="11" fill="#8a93a3">{new Date(t * 1000).toLocaleString('vi-VN', { timeZone: TZ, ...fmt })}</text>)}
      {main && <path d={`${line(main)} L${x(t1)},${y(min)} L${x(t0)},${y(min)} Z`} fill="url(#ga)" />}
      {keys.map((k, i) => <path key={k} d={line(k)} fill="none" stroke={seriesColor(i)} strokeWidth={k === main ? 2.2 : 2} strokeLinejoin="round" />)}
    </svg>
  )
}
function niceStep(raw) {
  const p = Math.pow(10, Math.floor(Math.log10(raw || 1))), n = raw / p
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p
}
