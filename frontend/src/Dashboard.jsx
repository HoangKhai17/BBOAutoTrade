import React, { useState, useMemo } from 'react'
import { Tabs, Empty, Loading, ErrorBox, cx, usd, pct, clr, px, short, fmtTime, fmtDur } from './ui.jsx'
import Chart, { seriesColor } from './Chart.jsx'
import { useApi } from './api.js'

const cd = s => { const a = Math.abs(s), m = Math.floor(a / 60), ss = a % 60, h = Math.floor(m / 60); return (s < 0 ? '−' : '') + (h ? `${h}:${String(m % 60).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${m}:${String(ss).padStart(2, '0')}`) }

// ---------- copy helpers ----------
function copyText(text) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text).catch(() => legacyCopy(text))
  return Promise.resolve(legacyCopy(text))   // HTTP (no secure context): fall back to execCommand
}
function legacyCopy(text) {
  try {
    const ta = document.createElement('textarea'); ta.value = text
    ta.style.position = 'fixed'; ta.style.opacity = '0'; document.body.appendChild(ta)
    ta.focus(); ta.select(); document.execCommand('copy'); document.body.removeChild(ta)
  } catch { /* ignore */ }
}
function Copyable({ text, children, title = 'Sao chép' }) {
  const [ok, setOk] = useState(false)
  const copy = e => { e.stopPropagation(); if (!text) return; copyText(text).then(() => { setOk(true); setTimeout(() => setOk(false), 1200) }) }
  return (
    <button onClick={copy} title={title} className="inline-flex items-center gap-1 hover:text-accent transition">
      {children}<span className={cx('text-[10px]', ok ? 'text-up' : 'text-mute')}>{ok ? '✓' : '⧉'}</span>
    </button>
  )
}
const Addr = ({ a }) => a ? <Copyable text={a} title={a}><span className="font-mono text-xs text-sub">{short(a)}</span></Copyable> : <span className="text-mute">—</span>

// ---------- reusable table: vertical borders, per-column filter, pagination ----------
function DataTable({ columns, rows, pageSize = 12, empty }) {
  const [filters, setFilters] = useState({})
  const [page, setPage] = useState(0)
  const filtered = useMemo(() => rows.filter(r => columns.every(c => {
    const f = (filters[c.key] || '').trim().toLowerCase()
    if (!f) return true
    const v = c.filterValue ? c.filterValue(r) : r[c.key]
    return String(v ?? '').toLowerCase().includes(f)
  })), [rows, columns, filters])
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize))
  const p = Math.min(page, pages - 1)
  const slice = filtered.slice(p * pageSize, p * pageSize + pageSize)
  const setF = (k, v) => { setFilters(f => ({ ...f, [k]: v })); setPage(0) }
  return (
    <div className="flex flex-col md:h-full md:min-h-0">
      <div className="overflow-x-auto md:flex-1 md:min-h-0 md:overflow-auto">
        <table className="w-full border-collapse text-sm">
          <thead className="sticky top-0 z-10">
            <tr className="bg-[#f3f5fb]">
              {columns.map(c => <th key={c.key} className={cx('th border border-line !bg-transparent', c.align === 'right' && 'text-right')}>{c.header}</th>)}
            </tr>
            <tr className="bg-[#f7f8fc]">
              {columns.map(c => (
                <th key={c.key} className="border border-line border-t-0 px-2 py-1.5">
                  {c.filter === false ? null :
                    <input value={filters[c.key] || ''} onChange={e => setF(c.key, e.target.value)} placeholder="Lọc…"
                      className="w-full bg-white border border-line rounded px-2 py-1 text-xs font-normal focus:outline-none focus:border-accent" />}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {slice.length ? slice.map((r, i) => (
              <tr key={i} className="hover:bg-bg/70">
                {columns.map(c => <td key={c.key} className={cx('border border-line/70 px-4 py-3 whitespace-nowrap', c.align === 'right' && 'text-right', c.tdClass)}>{c.render ? c.render(r) : r[c.key]}</td>)}
              </tr>
            )) : <tr><td colSpan={columns.length} className="border border-line/70 text-center text-mute py-12">{empty || 'Không có dòng nào khớp bộ lọc.'}</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-between px-4 py-2.5 border-t border-line text-xs text-mute shrink-0 bg-white">
        <span>{filtered.length} dòng{filtered.length !== rows.length ? ` · lọc từ ${rows.length}` : ''}</span>
        <div className="flex items-center gap-1.5">
          <button disabled={p <= 0} onClick={() => setPage(p - 1)} className="px-2.5 py-1 rounded-lg border border-line bg-white hover:bg-bg disabled:opacity-40">‹ Trước</button>
          <span className="px-2">Trang <b className="text-ink">{p + 1}</b>/{pages}</span>
          <button disabled={p >= pages - 1} onClick={() => setPage(p + 1)} className="px-2.5 py-1 rounded-lg border border-line bg-white hover:bg-bg disabled:opacity-40">Sau ›</button>
        </div>
      </div>
    </div>
  )
}

function Kpi({ b, hero }) {
  const L = hero ? 'text-white/70' : 'text-mute', V = hero ? 'text-white' : 'text-ink'
  const pos = hero ? 'text-[#9df5bf]' : null
  return (
    <div className="kpi-wrap h-full"><div className={cx('kpi', hero && 'accent')}>
      <div className={cx('flex items-center justify-between text-sm', hero ? 'text-white/80' : 'text-sub')}><span>Sổ lệnh ${b.size}</span><span className={cx('text-xs rounded-full px-2 py-0.5', hero ? 'bg-white/15' : 'bg-bg')}>vốn {usd(b.bank, 0)}</span></div>
      <div className="mt-1 flex items-baseline gap-3">
        <span className={cx('text-[26px] font-semibold tracking-tight leading-none', V)}>{usd(b.equity)}</span>
        <span className={cx('text-sm font-semibold', hero ? (b.return_pct < 0 ? 'text-[#ffb4bd]' : pos) : clr(b.return_pct))}>{pct(b.return_pct, 2)}</span>
      </div>
      <div className={cx('mt-2.5 grid grid-cols-3 gap-3 pt-2.5 border-t', hero ? 'border-white/20' : 'border-line')}>
        <div><div className={cx('text-xs', L)}>PnL</div><div className={cx('text-sm font-semibold mt-0.5', hero ? (b.pnl < 0 ? 'text-[#ffb4bd]' : pos) : clr(b.pnl))}>{usd(b.pnl)}</div></div>
        <div><div className={cx('text-xs', L)}>Tỷ lệ thắng</div><div className={cx('text-sm font-semibold mt-0.5', V)}>{b.win_rate == null ? '—' : `${(b.win_rate * 100).toFixed(0)}%`}</div></div>
        <div><div className={cx('text-xs', L)}>Đang mở</div><div className={cx('text-sm font-semibold mt-0.5', V)}>{b.n_open}</div></div>
      </div>
    </div></div>
  )
}

function EquityCard({ bank }) {
  const q = useApi('equity', '/api/equity', { refetchInterval: 20000 })
  const pts = q.data?.points || []
  const keys = [...new Set(pts.flatMap(p => Object.keys(p.eq)))].sort((a, b) => a - b)
  const last = pts[pts.length - 1]
  return (
    <section className="card flex flex-col h-full min-h-0 min-w-0">
      <div className="flex items-center justify-between px-6 pt-4 pb-1 flex-wrap gap-y-1">
        <h2 className="text-base font-semibold">Equity</h2>
        {last && <div className="flex items-center gap-4 text-xs text-sub">
          {keys.map((k, i) => <span key={k}><i className="inline-block w-3 h-0.5 mr-1.5 align-middle" style={{ background: seriesColor(i) }} />Sổ ${k} <b className="text-ink font-semibold ml-1">{usd(last.eq[k])}</b></span>)}
          <span className="text-mute">{fmtTime(last.t)} (UTC+7)</span>
        </div>}
      </div>
      <div className="px-4 pb-4 flex-1 min-h-[160px] min-w-0">
        {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} onRetry={q.refetch} /> :
          pts.length < 2 ? <Empty title="Chưa đủ dữ liệu equity" icon="↗">Bot ghi equity mỗi 10 phút. Đường biểu đồ sẽ hiện sau vài lần ghi.</Empty> :
            <Chart points={pts} keys={keys} bank={bank || 150} />}
      </div>
    </section>
  )
}

const sym = r => r.symbol || short(r.token)

function Positions({ open }) {
  const columns = [
    { key: 'symbol', header: 'Token', render: r => <span className="font-semibold text-ink">{sym(r)}</span>, filterValue: sym },
    { key: 'token', header: 'Địa chỉ token', render: r => <Addr a={r.token} /> },
    { key: 'pair', header: 'Cặp (pair)', render: r => <Addr a={r.pair} /> },
    { key: 'book', header: 'Sổ', render: r => <span className="text-sub">${r.book}</span> },
    { key: 'pnl_pct', header: 'PnL', align: 'right', filter: false, render: r => <span className={cx('font-semibold', clr(r.pnl_pct))}>{pct(r.pnl_pct)} <span className="text-xs font-normal text-mute">{usd(r.pnl_usd)}</span></span> },
    { key: 'price', header: 'Giá vào → hiện tại', filter: false, render: r => <span className="text-sub">{px(r.entry_price)} <span className="text-mute">→</span> <b className="text-ink">{px(r.current_price)}</b></span> },
    { key: 'exit', header: 'Mức thoát', filter: false, render: r => { const useTrail = r.trail_price > r.sl_price, lvl = useTrail ? r.trail_price : r.sl_price; return <span className="text-ink">{useTrail ? 'Trailing' : 'SL'} {px(lvl)}</span> } },
    { key: 'held_s', header: 'Đã giữ', align: 'right', filter: false, render: r => <span className="text-sub">{fmtDur(r.held_s)}</span> },
  ]
  if (!open.length) return <Empty title="Chưa có vị thế đang mở" icon="◎">Bot chỉ vào lệnh khi một cặp đạt đủ điều kiện R1 ở mốc 24 giờ.</Empty>
  return <DataTable columns={columns} rows={open} />
}

const REASON = { trail: 'Trailing', sl: 'SL', stop: 'SL', maxhold: 'Hết hạn giữ' }
function Closed() {
  const q = useApi('evals', '/api/evals', { refetchInterval: 20000 })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} onRetry={q.refetch} />
  const rows = q.data.closed
  if (!rows.length) return <Empty title="Chưa có lệnh nào đóng" icon="✓">Lệnh đóng khi chạm SL, trailing stop hoặc hết thời gian giữ.</Empty>
  const columns = [
    { key: 'exit_ts', header: 'Thoát lúc', render: r => <span className="text-sub">{fmtTime(r.exit_ts)}</span>, filterValue: r => fmtTime(r.exit_ts) },
    { key: 'symbol', header: 'Token', render: r => <span className="font-semibold text-ink">{sym(r)}</span>, filterValue: sym },
    { key: 'token', header: 'Địa chỉ token', render: r => <Addr a={r.token} /> },
    { key: 'pair', header: 'Cặp (pair)', render: r => <Addr a={r.pair} /> },
    { key: 'book', header: 'Sổ', render: r => <span className="text-sub">${r.book}</span> },
    { key: 'reason', header: 'Lý do', render: r => REASON[r.reason] || r.reason, filterValue: r => REASON[r.reason] || r.reason },
    { key: 'hold_h', header: 'Đã giữ', align: 'right', filter: false, render: r => <span className="text-sub">{r.hold_h} giờ</span> },
    { key: 'pnl_pct', header: 'PnL', align: 'right', filter: false, render: r => <span className={cx('font-semibold', clr(r.pnl_pct))}>{pct(r.pnl_pct)} <span className="text-xs font-normal text-mute">{usd(r.pnl_usd)}</span></span> },
  ]
  return <DataTable columns={columns} rows={rows} pageSize={12} />
}

function Pending() {
  const q = useApi('pending', '/api/pending', { refetchInterval: 15000 })
  const [, tick] = useState(0)
  React.useEffect(() => { const t = setInterval(() => tick(x => x + 1), 1000); return () => clearInterval(t) }, [])
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} onRetry={q.refetch} />
  const items = q.data.items
  if (!items.length) return <Empty title="Chưa có cặp nào đang chờ mốc 24h" icon="⏱">Cặp mới tìm được sẽ xuất hiện ở đây sau khi bot quét.</Empty>
  const now = Date.now() / 1000
  const ST = { wait: 'Chờ mốc 24h', await_swap: 'Chờ swap đầu sau 24h' }
  const c = q.data.counts
  const columns = [
    { key: 'token', header: 'Token', render: r => <span className="font-semibold text-ink">{short(r.token)}</span>, filterValue: r => r.token },
    { key: 'token_addr', header: 'Địa chỉ token', filterValue: r => r.token, render: r => <Addr a={r.token} /> },
    { key: 'pair', header: 'Cặp (pair)', render: r => <Addr a={r.pair} /> },
    { key: 'quote', header: 'Quote', render: r => <span className="text-sub">{r.quote || '—'}</span> },
    { key: 'state', header: 'Trạng thái', filterValue: r => (r.armed ? 'armed theo dõi ' : '') + (ST[r.state] || r.state), render: r => <span className="text-sub">{r.armed ? 'Đang theo dõi (armed)' : ST[r.state]}</span> },
    { key: 'arm_liq', header: 'Thanh khoản arm', align: 'right', filter: false, render: r => <span className="text-sub">{r.arm_liq ? usd(r.arm_liq, 0) : '—'}</span> },
    { key: 'left', header: 'Còn lại tới mốc 24h', align: 'right', filter: false, render: r => { const left = Math.round(r.birthday_ts - now); return <span className={cx('font-semibold', left < 0 ? 'text-mute' : left < 300 ? 'text-accent' : 'text-ink')}>{left < 0 ? `đã qua ${cd(-left)}` : cd(left)}</span> } },
  ]
  return (
    <div className="flex flex-col md:h-full md:min-h-0">
      <div className="px-6 py-2.5 text-xs text-mute border-b border-line shrink-0">Đang chờ {c.wait} cặp · chờ swap đầu {c.await_swap} · armed {c.armed} · tới mốc trong 1 giờ: <b className="text-ink">{c.next_1h}</b>.</div>
      <div className="md:flex-1 md:min-h-0"><DataTable columns={columns} rows={items} pageSize={12} /></div>
    </div>
  )
}

function Mempool() {
  const q = useApi('mempool', '/api/mempool', { refetchInterval: 20000 })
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

// ================= LIVE dashboard (separate view) =================
function LiveOpen({ rows }) {
  const columns = [
    { key: 'sym', header: 'Token', render: r => <span className="font-semibold text-ink">{r.sym || short(r.token)}</span>, filterValue: r => r.sym || r.token },
    { key: 'token', header: 'Địa chỉ token', render: r => <Addr a={r.token} /> },
    { key: 'pair', header: 'Cặp (pair)', render: r => <Addr a={r.pair} /> },
    { key: 'size_usd', header: 'Vốn', align: 'right', filter: false, render: r => <span className="text-ink">{usd(r.size_usd)}</span> },
    { key: 'entry_mid', header: 'Giá vào', filter: false, render: r => <span className="text-sub">{px(r.entry_mid)}</span> },
    { key: 'dry', header: 'Loại', filter: false, render: r => <span className={cx('text-[11px] px-1.5 py-0.5 rounded', r.dry ? 'bg-amber-50 text-amber-700' : 'bg-downbg text-down')}>{r.dry ? 'dry-run' : 'live'}</span> },
    { key: 't', header: 'Vào lúc', filter: false, render: r => <span className="text-sub">{r.t_entry_7?.slice(5, 16) || '—'}</span> },
  ]
  if (!rows.length) return <Empty title="Chưa có vị thế Live đang mở" icon="◎">Khi rule R1 kích hoạt và đủ điều kiện, lệnh live sẽ mở ở đây.</Empty>
  return <DataTable columns={columns} rows={rows} />
}

function LiveClosed() {
  const q = useApi('live-trades', '/api/live/trades', { refetchInterval: 20000 })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} onRetry={q.refetch} />
  const rows = q.data.closed || []
  if (!rows.length) return <Empty title="Chưa có lệnh Live đã đóng" icon="✓">Lệnh live đóng khi cặp tương ứng ở paper chạm SL / trailing / hết hạn giữ.</Empty>
  const columns = [
    { key: 't_exit_7', header: 'Thoát lúc', render: r => <span className="text-sub">{r.t_exit_7 || fmtTime(r.t_exit)}</span>, filterValue: r => r.t_exit_7 || '' },
    { key: 'sym', header: 'Token', render: r => <span className="font-semibold text-ink">{r.sym || short(r.token)}</span>, filterValue: r => r.sym || r.token },
    { key: 'token', header: 'Địa chỉ token', render: r => <Addr a={r.token} /> },
    { key: 'reason', header: 'Lý do', render: r => REASON[r.reason] || r.reason, filterValue: r => REASON[r.reason] || r.reason },
    { key: 'size_usd', header: 'Vốn', align: 'right', filter: false, render: r => <span className="text-sub">{usd(r.size_usd)}</span> },
    { key: 'pnl', header: 'PnL', align: 'right', filter: false, render: r => <span className={cx('font-semibold', clr(r.pnl))}>{usd(r.pnl)}</span> },
    { key: 'dry', header: 'Loại', filter: false, render: r => <span className={cx('text-[11px] px-1.5 py-0.5 rounded', r.dry ? 'bg-amber-50 text-amber-700' : 'bg-downbg text-down')}>{r.dry ? 'dry-run' : 'live'}</span> },
    { key: 'tx', header: 'Tx', filter: false, render: r => r.sell_hash ? <a href={`https://bscscan.com/tx/${r.sell_hash}`} target="_blank" rel="noreferrer" className="text-accent text-xs hover:underline">BscScan ↗</a> : <span className="text-mute text-xs">—</span> },
  ]
  return <DataTable columns={columns} rows={rows} pageSize={12} />
}

const LiveStat = ({ label, value, sub, tone }) => (
  <div className="card p-5 h-full flex flex-col justify-center"><div className="text-sm text-sub">{label}</div><div className={cx('mt-1.5 text-2xl font-semibold', tone || 'text-ink')}>{value}</div>{sub && <div className="text-xs text-mute mt-1">{sub}</div>}</div>
)

function LiveEquityCard() {
  const q = useApi('live-equity', '/api/live/equity', { refetchInterval: 20000 })
  const pts = q.data?.points || []
  const last = pts[pts.length - 1]
  return (
    <section className="card flex flex-col h-full min-h-0 min-w-0">
      <div className="flex items-center justify-between px-6 pt-4 pb-1 flex-wrap gap-y-1">
        <h2 className="text-base font-semibold">Equity Live <span className="text-xs font-normal text-mute">· PnL luỹ kế</span></h2>
        {last && <div className="text-xs text-sub flex items-center gap-3">
          <span><i className="inline-block w-3 h-0.5 mr-1.5 align-middle" style={{ background: seriesColor(0) }} />PnL <b className={cx('ml-1', (last.eq.Live ?? 0) < 0 ? 'text-down' : 'text-up')}>{usd(last.eq.Live)}</b></span>
          <span className="text-mute">{fmtTime(last.t)} (UTC+7)</span>
        </div>}
      </div>
      <div className="px-4 pb-4 flex-1 min-h-[160px] min-w-0">
        {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} onRetry={q.refetch} /> :
          pts.length < 2 ? <Empty title="Chưa đủ dữ liệu equity Live" icon="↗">Bot ghi equity Live định kỳ khi Live bật. Đường sẽ hiện sau vài lần ghi.</Empty> :
            <Chart points={pts} keys={['Live']} bank={0} />}
      </div>
    </section>
  )
}

function LiveDashboard({ tab0 = 'open' }) {
  const lvq = useApi('live', '/api/live', { refetchInterval: 15000 })
  const pend = useApi('pending', '/api/pending', { refetchInterval: 15000 })
  const [tab, setTab] = useState(tab0)
  if (lvq.isLoading) return <div className="card h-full"><Loading label="Đang tải dữ liệu Live…" /></div>
  if (lvq.error) return <div className="card h-full"><ErrorBox error={lvq.error} onRetry={lvq.refetch} /></div>
  const lv = lvq.data || {}
  const book = lv.book
  const pnl = book?.realized_pnl ?? 0
  const tabs = [
    { id: 'open', label: 'Vị thế Live đang mở', count: book?.open },
    { id: 'closed', label: 'Lệnh Live đã đóng', count: book?.n_closed },
    { id: 'pending', label: 'Chờ mốc 24h', count: pend.data ? pend.data.counts.wait + pend.data.counts.await_swap : undefined },
    { id: 'mempool', label: 'Mempool' },
  ]
  return (
    <div className="md:h-full md:min-h-0 flex flex-col gap-5 min-w-0 overflow-x-hidden">
      <section className={cx('card px-5 py-3 flex flex-wrap items-center gap-x-6 gap-y-2 shrink-0', !lv.dry_run && lv.enabled && 'border-down/40')}>
        <div className="flex items-center gap-2 flex-wrap">
          <span className={cx('text-[11px] px-2 py-1 rounded-lg font-medium border', lv.dry_run ? 'bg-amber-50 text-amber-700 border-amber-200' : 'bg-downbg text-down border-down/30')}>{lv.dry_run ? 'DRY-RUN · chưa gửi tx thật' : 'GỬI TX THẬT'}</span>
          {book?.locked && <span className="text-[11px] px-2 py-1 rounded-lg bg-downbg text-down border border-down/30">ĐÃ KHOÁ: {book.lock_reason}</span>}
          {book?.kill && !book?.locked && <span className="text-[11px] px-2 py-1 rounded-lg bg-amber-50 text-amber-700 border border-amber-200">KILL-SWITCH (.live_off)</span>}
        </div>
        {lv.configured ? (lv.ok ? (
          <div className="text-sm text-sub flex items-center gap-x-6 gap-y-1 flex-wrap ml-auto">
            <span>Ví <Addr a={lv.address} /></span>
            <span>BNB <b className="text-ink">{lv.bnb}</b></span>
            <span>{lv.quote_symbol} <b className="text-ink">{lv.quote_balance}</b></span>
          </div>
        ) : <span className="text-sm text-down ml-auto">{lv.reason}</span>) :
          <span className="text-sm text-mute ml-auto">Chưa gắn ví — đặt <span className="font-mono text-xs">R1_LIVE_PRIVATE_KEY</span> trong .env để xem số dư & giao dịch.</span>}
      </section>
      <div className="grid grid-cols-1 xl:grid-cols-dash gap-5 shrink-0 xl:h-dash min-w-0">
        <div className="grid grid-cols-2 xl:grid-rows-2 gap-4 min-h-0 min-w-0">
          <LiveStat label="PnL đã chốt" value={usd(pnl)} tone={pnl < 0 ? 'text-down' : 'text-up'} sub={`${book?.n_closed ?? 0} lệnh đã đóng`} />
          <LiveStat label="Đang mở" value={book?.open ?? 0} sub="vị thế live" />
          <LiveStat label="Lỗ hôm nay" value={usd(book?.day_loss ?? 0)} tone={(book?.day_loss ?? 0) > 0 ? 'text-down' : 'text-ink'} sub={book?.day || '—'} />
          <LiveStat label="Thua liên tiếp" value={book?.consec_losses ?? 0} tone={(book?.consec_losses ?? 0) > 0 ? 'text-down' : 'text-ink'} sub="tự khoá khi chạm ngưỡng" />
        </div>
        <LiveEquityCard />
      </div>
      <section className="card overflow-hidden flex flex-col min-h-[300px] md:flex-1 min-w-0">
        <Tabs tabs={tabs} value={tab} onChange={setTab} />
        <div className="md:flex-1 md:min-h-0 flex flex-col">
          {tab === 'open' && <LiveOpen rows={book?.open_positions || []} />}
          {tab === 'closed' && <LiveClosed />}
          {tab === 'pending' && <Pending />}
          {tab === 'mempool' && <Mempool />}
        </div>
      </section>
    </div>
  )
}

export default function Dashboard({ tab0 = 'open', view = 'paper' }) {
  if (view === 'live') return <LiveDashboard tab0={tab0} />
  const [tab, setTab] = useState(tab0)
  const pos = useApi('positions', '/api/positions', { refetchInterval: 10000 })
  const pend = useApi('pending', '/api/pending', { refetchInterval: 15000 })
  const ev = useApi('evals', '/api/evals', { refetchInterval: 20000 })
  const books = pos.data?.books || []
  const bank = books[0]?.bank
  const tabs = [{ id: 'open', label: 'Vị thế đang mở', count: pos.data?.open.length }, { id: 'closed', label: 'Lệnh đã đóng', count: ev.data?.closed.length },
    { id: 'pending', label: 'Chờ mốc 24h', count: pend.data ? pend.data.counts.wait + pend.data.counts.await_swap : undefined }, { id: 'mempool', label: 'Mempool' }]
  return (
    <div className="md:h-full md:min-h-0 flex flex-col gap-5 min-w-0 overflow-x-hidden">
      <div className="grid grid-cols-1 xl:grid-cols-dash gap-5 shrink-0 xl:h-dash min-w-0">
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-1 gap-4 min-h-0 min-w-0">
          {pos.isLoading ? <><div className="kpi"><Loading /></div><div className="kpi"><Loading /></div></> :
            books.length ? books.slice(0, 2).map((b, i) => <Kpi key={b.key} b={b} hero={i === books.length - 1 || i === 1} />) :
              <div className="card sm:col-span-2 xl:col-span-1 row-span-2"><Empty title="Chưa có sổ lệnh" icon="$">Khởi động bot ở trang Điều khiển. Sổ sẽ được tạo ở lần chạy đầu.</Empty></div>}
        </div>
        <EquityCard bank={bank} />
      </div>
      <section className="card overflow-hidden flex flex-col min-h-[300px] md:flex-1 min-w-0">
        <Tabs tabs={tabs} value={tab} onChange={setTab} />
        <div className="md:flex-1 md:min-h-0 flex flex-col">
          {tab === 'open' && (pos.isLoading ? <Loading /> : pos.error ? <ErrorBox error={pos.error} onRetry={pos.refetch} /> : <Positions open={pos.data.open} />)}
          {tab === 'closed' && <Closed />}{tab === 'pending' && <Pending />}{tab === 'mempool' && <Mempool />}
        </div>
      </section>
    </div>
  )
}
