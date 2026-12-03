import React, { useState } from 'react'
import { Tabs, Empty, Loading, ErrorBox, cx, usd, pct, clr, px, short, fmtTime, fmtDur } from './ui.jsx'
import Chart, { seriesColor } from './Chart.jsx'
import { useApi } from './api.js'

const cd = s => { const a = Math.abs(s), m = Math.floor(a / 60), ss = a % 60, h = Math.floor(m / 60); return (s < 0 ? '−' : '') + (h ? `${h}:${String(m % 60).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${m}:${String(ss).padStart(2, '0')}`) }

function Kpi({ b, hero }) {
  const L = hero ? 'text-white/70' : 'text-mute', V = hero ? 'text-white' : 'text-ink'
  const pos = hero ? 'text-[#9df5bf]' : null
  return (
    <div className="kpi-wrap h-full"><div className={cx('kpi', hero && 'accent')}>
      <div className={cx('flex items-center justify-between text-sm', hero ? 'text-white/80' : 'text-sub')}><span>Sổ lệnh ${b.size}</span><span className={cx('text-xs rounded-full px-2 py-0.5', hero ? 'bg-white/15' : 'bg-bg')}>vốn {usd(b.bank, 0)}</span></div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className={cx('text-[32px] font-semibold tracking-tight leading-none', V)}>{usd(b.equity)}</span>
        <span className={cx('text-sm font-semibold', hero ? (b.return_pct < 0 ? 'text-[#ffb4bd]' : pos) : clr(b.return_pct))}>{pct(b.return_pct, 2)}</span>
      </div>
      <div className={cx('mt-4 grid grid-cols-3 gap-3 pt-3 border-t', hero ? 'border-white/20' : 'border-line')}>
        <div><div className={cx('text-xs', L)}>PnL</div><div className={cx('text-base font-semibold mt-0.5', hero ? (b.pnl < 0 ? 'text-[#ffb4bd]' : pos) : clr(b.pnl))}>{usd(b.pnl)}</div></div>
        <div><div className={cx('text-xs', L)}>Tỷ lệ thắng</div><div className={cx('text-base font-semibold mt-0.5', V)}>{b.win_rate == null ? '—' : `${(b.win_rate * 100).toFixed(0)}%`}</div></div>
        <div><div className={cx('text-xs', L)}>Đang mở</div><div className={cx('text-base font-semibold mt-0.5', V)}>{b.n_open}</div></div>
      </div>
    </div></div>
  )
}

function EquityCard() {
  const q = useApi('equity', '/api/equity', { refetchInterval: 60000 })
  const pts = q.data?.points || []
  const keys = [...new Set(pts.flatMap(p => Object.keys(p.eq)))].sort((a, b) => a - b)
  const last = pts[pts.length - 1]
  return (
    <section className="card flex flex-col min-h-[340px]">
      <div className="flex items-center justify-between px-7 pt-5 pb-1">
        <h2 className="text-base font-semibold">Equity</h2>
        {last && <div className="flex items-center gap-5 text-xs text-sub">
          {keys.map((k, i) => <span key={k}><i className="inline-block w-3 h-0.5 mr-1.5 align-middle" style={{ background: seriesColor(i) }} />Sổ ${k} <b className="text-ink font-semibold ml-1">{usd(last.eq[k])}</b></span>)}
          <span className="text-mute">{fmtTime(last.t)} (UTC+7)</span>
        </div>}
      </div>
      <div className="px-5 pb-5 flex-1 flex items-center">
        {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} onRetry={q.refetch} /> :
          pts.length < 2 ? <Empty title="Chưa đủ dữ liệu equity" icon="↗">Bot ghi equity mỗi 10 phút. Đường biểu đồ sẽ hiện sau vài lần ghi.</Empty> :
            <Chart points={pts} keys={keys} />}
      </div>
    </section>
  )
}

function Positions({ open }) {
  if (!open.length) return <Empty title="Chưa có vị thế đang mở" icon="◎">Bot chỉ vào lệnh khi một cặp đạt đủ điều kiện R1 ở mốc 24 giờ.</Empty>
  return (
    <table className="w-full">
      <thead><tr className="border-b border-line"><th className="th w-[20%]">Token</th><th className="th w-[8%]">Sổ</th><th className="th w-[12%]">PnL</th><th className="th w-[24%]">Giá vào → hiện tại</th><th className="th w-[22%]">Mức thoát gần nhất</th><th className="th text-right">Đã giữ</th></tr></thead>
      <tbody>{open.map((o, i) => {
        const useTrail = o.trail_price > o.sl_price, lvl = useTrail ? o.trail_price : o.sl_price, dist = o.current_price && lvl ? (o.current_price / lvl - 1) * 100 : null
        return (
          <tr key={o.pair + o.book + i} className="border-b border-line/70 last:border-0">
            <td className="td"><div className="font-semibold text-ink">{o.symbol || short(o.token)}</div><div className="text-xs text-mute">{short(o.pair)}</div></td>
            <td className="td text-sub">${o.book}</td>
            <td className={cx('td font-semibold', clr(o.pnl_pct))}>{pct(o.pnl_pct)}</td>
            <td className="td text-sub">{px(o.entry_price)} <span className="text-mute">→</span> <span className="text-ink font-medium">{px(o.current_price)}</span></td>
            <td className="td"><span className="text-ink">{useTrail ? 'Trailing' : 'SL'} {px(lvl)}</span>{dist != null && <div className="text-xs text-mute">cách {dist.toFixed(1)}%</div>}</td>
            <td className="td text-right text-sub">{fmtDur(o.held_s)}</td>
          </tr>)
      })}</tbody>
    </table>
  )
}
const REASON = { trail: 'Trailing', sl: 'SL', stop: 'SL', maxhold: 'Hết hạn giữ' }
function Closed() {
  const q = useApi('evals', '/api/evals')
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} onRetry={q.refetch} />
  const rows = q.data.closed
  if (!rows.length) return <Empty title="Chưa có lệnh nào đóng" icon="✓">Lệnh đóng khi chạm SL, trailing stop hoặc hết thời gian giữ.</Empty>
  return (
    <table className="w-full">
      <thead><tr className="border-b border-line"><th className="th w-[18%]">Thoát lúc</th><th className="th w-[18%]">Token</th><th className="th w-[10%]">Sổ</th><th className="th w-[18%]">Lý do</th><th className="th w-[14%]">Đã giữ</th><th className="th text-right">PnL</th></tr></thead>
      <tbody>{rows.slice(0, 100).map((c, i) => (
        <tr key={i} className="border-b border-line/70 last:border-0">
          <td className="td text-sub">{fmtTime(c.exit_ts)}</td><td className="td font-semibold">{c.symbol || short(c.token)}</td><td className="td text-sub">${c.book}</td>
          <td className="td text-sub">{REASON[c.reason] || c.reason}</td><td className="td text-sub">{c.hold_h} giờ</td>
          <td className={cx('td text-right font-semibold', clr(c.pnl_pct))}>{pct(c.pnl_pct)} <span className="text-xs font-normal text-mute ml-1">{usd(c.pnl_usd)}</span></td>
        </tr>))}</tbody>
    </table>
  )
}
function Pending() {
  const q = useApi('pending', '/api/pending', { refetchInterval: 30000 })
  const [, tick] = useState(0)
  React.useEffect(() => { const t = setInterval(() => tick(x => x + 1), 1000); return () => clearInterval(t) }, [])
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} onRetry={q.refetch} />
  const items = q.data.items
  if (!items.length) return <Empty title="Chưa có cặp nào đang chờ mốc 24h" icon="⏱">Cặp mới tìm được sẽ xuất hiện ở đây sau khi bot quét.</Empty>
  const now = Date.now() / 1000
  const ST = { wait: 'Chờ mốc 24h', await_swap: 'Chờ swap đầu sau 24h' }
  const c = q.data.counts
  return (<>
    <div className="px-6 py-3 text-xs text-mute border-b border-line/70">Đang chờ {c.wait} cặp · chờ swap đầu {c.await_swap} · armed {c.armed} · tới mốc trong 1 giờ: <b className="text-ink">{c.next_1h}</b>. Bảng hiện {items.length} cặp gần mốc nhất.</div>
    <table className="w-full">
      <thead><tr className="border-b border-line"><th className="th w-[30%]">Cặp</th><th className="th w-[24%]">Trạng thái</th><th className="th w-[18%]">Thanh khoản lúc arm</th><th className="th text-right">Còn lại tới mốc 24h</th></tr></thead>
      <tbody>{items.map(a => {
        const left = Math.round(a.birthday_ts - now)
        return (
          <tr key={a.pair} className="border-b border-line/70 last:border-0">
            <td className="td"><span className="font-semibold">{short(a.token)}</span> <span className="text-xs text-mute ml-1">cặp {short(a.pair)}</span></td>
            <td className="td text-sub">{a.armed ? 'Đang theo dõi (armed)' : ST[a.state]}</td>
            <td className="td text-sub">{a.arm_liq ? usd(a.arm_liq, 0) : '—'}</td>
            <td className={cx('td text-right font-semibold', left < 0 ? 'text-mute' : left < 300 ? 'text-accent' : 'text-ink')}>{left < 0 ? `đã qua ${cd(-left)}` : cd(left)}</td>
          </tr>)
      })}</tbody>
    </table></>
  )
}
function Mempool() {
  const q = useApi('mempool', '/api/mempool')
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} onRetry={q.refetch} />
  const m = q.data
  if (!m.available) return <Empty title="Chưa có số liệu mempool" icon="◌">Số liệu có sau khi bot ghi dashboard.json lần đầu (khoảng 1 phút sau khi chạy).</Empty>
  const S = ({ k, v, s }) => <div className="px-8 py-7 flex flex-col justify-center"><div className="text-xs text-mute">{k}</div><div className="text-3xl font-semibold mt-2">{v}</div><div className="text-xs text-mute mt-1">{s}</div></div>
  return (
    <div className="grid grid-cols-2 xl:grid-cols-4 divide-x divide-line">
      <S k="Luồng pending" v={m.tx_per_s != null ? `${Math.round(m.tx_per_s)} tx/s` : '—'} s={m.enabled ? (m.healthy ? 'kết nối tốt' : 'đang kết nối lại') : 'mempool đang tắt'} />
      <S k="Lệnh khớp sớm (N+1)" v={(m.entry_used || 0) + (m.exit_confirmed || 0)} s={`vào ${m.entry_used || 0} · thoát ${m.exit_confirmed || 0}`} />
      <S k="Dự đoán thoát" v={`${m.exit_confirmed}/${m.exit_predictions}`} s={`sai ${m.exit_false} · hết hạn ${m.exit_expired}`} />
      <S k="Thấy tx sớm hơn" v={m.lead_avg_s != null ? `${m.lead_avg_s}s` : '—'} s="trung bình trên lệnh đã đóng" />
    </div>
  )
}

export default function Dashboard({ tab0 = 'open' }) {
  const [tab, setTab] = useState(tab0)
  const pos = useApi('positions', '/api/positions', { refetchInterval: 30000 })
  const pend = useApi('pending', '/api/pending', { refetchInterval: 30000 })
  const ev = useApi('evals', '/api/evals')
  const books = pos.data?.books || []
  const tabs = [{ id: 'open', label: 'Vị thế đang mở', count: pos.data?.open.length }, { id: 'closed', label: 'Lệnh đã đóng', count: ev.data?.closed.length },
    { id: 'pending', label: 'Chờ mốc 24h', count: pend.data ? pend.data.counts.wait + pend.data.counts.await_swap : undefined }, { id: 'mempool', label: 'Mempool' }]
  return (
    <div className="h-full min-h-0 flex flex-col gap-6">
      <div className="grid grid-cols-1 xl:grid-cols-[400px_1fr] gap-6 shrink-0">
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-1 gap-5">
          {pos.isLoading ? <><div className="kpi"><Loading /></div><div className="kpi"><Loading /></div></> :
            books.length ? books.slice(0, 2).map((b, i) => <Kpi key={b.key} b={b} hero={i === books.length - 1 || i === 1} />) :
              <div className="card sm:col-span-2 xl:col-span-1 row-span-2"><Empty title="Chưa có sổ lệnh" icon="$">Khởi động bot ở trang Điều khiển. Sổ $150 sẽ được tạo ở lần chạy đầu.</Empty></div>}
        </div>
        <EquityCard />
      </div>
      <section className="card overflow-hidden flex-1 min-h-[280px] flex flex-col">
        <Tabs tabs={tabs} value={tab} onChange={setTab} />
        <div className="flex-1 min-h-0 overflow-auto">
          {tab === 'open' && (pos.isLoading ? <Loading /> : pos.error ? <ErrorBox error={pos.error} onRetry={pos.refetch} /> : <Positions open={pos.data.open} />)}
          {tab === 'closed' && <Closed />}{tab === 'pending' && <Pending />}{tab === 'mempool' && <Mempool />}
        </div>
      </section>
    </div>
  )
}
