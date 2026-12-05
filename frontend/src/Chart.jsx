import React, { useRef, useState, useEffect } from 'react'
const COLORS = ['#a3aab8', '#4f46e5', '#0ea5e9', '#f59e0b']
const TZ = 'Asia/Ho_Chi_Minh'
export const seriesColor = i => COLORS[i % COLORS.length]

export default function Chart({ points, keys, bank = 150 }) {
  const ref = useRef(null)
  const [dim, setDim] = useState({ w: 1000, h: 220 })
  const [hi, setHi] = useState(null)   // hovered point index
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect()
      setDim({ w: Math.max(320, Math.round(r.width)), h: Math.max(140, Math.round(r.height)) })
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const { w, h } = dim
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

  const onMove = e => {
    const r = ref.current.getBoundingClientRect()
    const vx = e.clientX - r.left
    let best = 0, bd = Infinity
    points.forEach((p, i) => { const d = Math.abs(x(p.t) - vx); if (d < bd) { bd = d; best = i } })
    setHi(best)
  }
  const hp = hi != null ? points[hi] : null
  const hx = hp ? x(hp.t) : 0
  const leftPct = hp ? (hx / w) * 100 : 0
  const flip = leftPct > 62

  return (
    <div className="relative w-full h-full overflow-hidden" ref={ref} onMouseMove={onMove} onMouseLeave={() => setHi(null)}>
      <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="block">
        <defs><linearGradient id="ga" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="#4f46e5" stopOpacity=".12" /><stop offset="1" stopColor="#4f46e5" stopOpacity="0" /></linearGradient></defs>
        {ticks.map((t, i) => <g key={i}><line x1={P.l} x2={w - P.r} y1={y(t)} y2={y(t)} stroke="#eceef2" /><text x={P.l - 8} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#8a93a3">${+t.toFixed(2)}</text></g>)}
        <line x1={P.l} x2={w - P.r} y1={y(bank)} y2={y(bank)} stroke="#c3c9d4" strokeDasharray="4 4" />
        {xt.map((t, i) => <text key={i} x={x(t)} y={h - 6} textAnchor={i === 0 ? 'start' : i === 3 ? 'end' : 'middle'} fontSize="11" fill="#8a93a3">{new Date(t * 1000).toLocaleString('vi-VN', { timeZone: TZ, ...fmt })}</text>)}
        {main && <path d={`${line(main)} L${x(t1)},${y(min)} L${x(t0)},${y(min)} Z`} fill="url(#ga)" />}
        {keys.map((k, i) => <path key={k} d={line(k)} fill="none" stroke={seriesColor(i)} strokeWidth={k === main ? 2.2 : 2} strokeLinejoin="round" />)}
        {hp && <>
          <line x1={hx} x2={hx} y1={P.t} y2={h - P.b} stroke="#9aa3b8" strokeDasharray="3 3" />
          {keys.map((k, i) => hp.eq[k] != null && <circle key={k} cx={hx} cy={y(hp.eq[k])} r="3.6" fill="#fff" stroke={seriesColor(i)} strokeWidth="2" />)}
        </>}
      </svg>
      {hp && (
        <div className="absolute top-1 pointer-events-none z-10" style={{ left: `${leftPct}%` }}>
          <div className="float !bg-white rounded-lg px-3 py-2 text-xs whitespace-nowrap" style={{ transform: flip ? 'translateX(calc(-100% - 10px))' : 'translateX(10px)' }}>
            <div className="text-mute mb-1">{new Date(hp.t * 1000).toLocaleString('vi-VN', { timeZone: TZ, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })} (UTC+7)</div>
            {keys.map((k, i) => hp.eq[k] != null && (
              <div key={k} className="flex items-center gap-2 mt-0.5"><i className="inline-block w-2.5 h-2.5 rounded-sm" style={{ background: seriesColor(i) }} />Sổ ${k}<b className="ml-3 text-ink">${(+hp.eq[k]).toFixed(2)}</b></div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
function niceStep(raw) {
  const p = Math.pow(10, Math.floor(Math.log10(raw || 1))), n = raw / p
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p
}
