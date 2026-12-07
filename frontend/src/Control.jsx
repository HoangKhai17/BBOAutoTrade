import React, { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Dot, cx, Modal, Toast, Spinner, Empty, fmtDur, fmtTime } from './ui.jsx'
import { api, useApi, useLogs } from './api.js'
import { STATE_TXT, STATE_DOT } from './App.jsx'

const lvlCls = l => /\bERROR\b|CRITICAL|Traceback/.test(l) ? 'text-down' : /\bWARNING\b/.test(l) ? 'text-amber-600' : 'text-sub'
const ACT = { start: 'Khởi động', stop: 'Dừng', 'restart:stop': 'Khởi động lại (dừng)', 'emergency-stop': 'Dừng khẩn cấp', config: 'Lưu cấu hình', report: 'Chạy báo cáo', mode: 'Đổi chế độ', autostart: 'Tự khởi động', reset_books: 'Tạo lại sổ', rebase_books: 'Dời vốn sổ', login: 'Đăng nhập', login_failed: 'Đăng nhập sai' }

function Logs() {
  const [paused, setPaused] = useState(false), [filter, setFilter] = useState('')
  const { lines, connected } = useLogs(paused)
  const box = useRef(null)
  useEffect(() => { if (!paused && box.current) box.current.scrollTop = box.current.scrollHeight }, [lines, paused])
  const shown = filter ? lines.filter(l => l.toLowerCase().includes(filter.toLowerCase())) : lines
  return (
    <section className="card overflow-hidden flex flex-col min-h-0 lg:col-span-2">
      <header className="flex flex-wrap items-center gap-2 md:gap-4 px-4 md:px-7 pt-4 md:pt-5 pb-3 shrink-0">
        <h3 className="text-base font-semibold">Nhật ký</h3>
        <span className="flex items-center gap-2 text-xs text-mute"><Dot c={connected ? (paused ? 'bg-amber-500' : 'bg-up') : 'bg-down'} />{connected ? (paused ? 'tạm dừng cuộn' : 'trực tiếp') : 'mất kết nối'}</span>
        <div className="flex items-center gap-2 w-full md:w-auto md:ml-auto">
          <input className="inp !py-1.5 flex-1 md:!w-56 md:flex-none" placeholder="Lọc nhật ký…" value={filter} onChange={e => setFilter(e.target.value)} />
          <button onClick={() => setPaused(!paused)} className="btn btn-ghost !py-1.5 shrink-0">{paused ? '▶ Tiếp tục' : '❚❚ Tạm dừng'}</button>
        </div>
      </header>
      <div ref={box} className="mx-4 md:mx-7 mb-4 md:mb-7 bg-bg rounded-xl border border-line px-4 md:px-5 py-4 font-mono text-xs leading-6 h-log md:h-auto md:flex-1 md:min-h-[240px] overflow-auto">
        {shown.length ? shown.map((l, i) => <div key={i} className={cx('whitespace-pre', lvlCls(l))}>{l}</div>) :
          <div className="text-mute">{lines.length ? 'Không có dòng nào khớp bộ lọc.' : 'Chưa có nhật ký (bot.log trống hoặc chưa tồn tại).'}</div>}
      </div>
    </section>
  )
}

function Audit() {
  const q = useApi('audit', '/api/audit', { refetchInterval: 15000 })
  const items = q.data?.items || []
  return (
    <section className="card flex flex-col min-h-0 overflow-hidden">
      <header className="px-6 pt-5 pb-3 shrink-0"><h3 className="text-base font-semibold">Thao tác gần đây</h3><p className="text-xs text-mute mt-0.5">Giờ UTC+7</p></header>
      <div className="h-log md:h-auto md:flex-1 md:min-h-0 overflow-auto px-3 pb-4">
        {!items.length ? <Empty title="Chưa có thao tác nào" icon="≡" /> : items.map((a, i) => (
          <div key={i} className="flex items-center gap-3 px-3 py-2 rounded-lg hover:bg-bg text-sm">
            <Dot c={a.ok ? 'bg-up' : 'bg-down'} />
            <span className="text-ink font-medium truncate">{ACT[a.action] || a.action}</span>
            <span className="ml-auto text-xs text-mute shrink-0">{a.user} · {fmtTime(a.t)}</span>
          </div>))}
      </div>
    </section>
  )
}

export default function Control() {
  const qc = useQueryClient()
  const { data: s } = useApi('status', '/api/status', { refetchInterval: 10000 })
  const { data: cfg } = useApi('config', '/api/config')
  const { data: lv } = useApi('live', '/api/live', { refetchInterval: 20000 })
  const bank = cfg?.items?.find(i => i.key === 'bank')?.value
  const [confirm, setConfirm] = useState(null), [busy, setBusy] = useState(null), [toast, setToast] = useState(null)
  const [typed, setTyped] = useState(''), [report, setReport] = useState(null)
  useEffect(() => { if (toast) { const t = setTimeout(() => setToast(null), 5000); return () => clearTimeout(t) } }, [toast])

  const run = async (key, path, body) => {
    setBusy(key); setConfirm(null)
    try {
      const r = await api(path, { method: 'POST', body: body || {} })
      if (key === 'report') setReport(r)
      else setToast({ msg: r.ok ? (DONE[key] || r.message) : (r.message || 'Thao tác thất bại'), ok: r.ok })
    } catch (e) {
      if (e.status === 409) setConfirm('force')
      else setToast({ msg: e.message, ok: false })
    } finally {
      setBusy(null); setTyped('')
      ;['status', 'audit', 'positions', 'dashboard', 'equity', 'evals', 'config'].forEach(k => qc.invalidateQueries({ queryKey: [k] }))
    }
  }
  const DONE = { start: 'Đã gửi lệnh khởi động bot.', stop: 'Đã dừng bot.', restart: 'Đã khởi động lại bot.', emergency: 'Đã dừng khẩn cấp. Bot bị khoá cho tới khi bạn gỡ khoá.', force: 'Đã gỡ khoá và khởi động bot.' }

  const setLive = async on => {
    setBusy('live'); setConfirm(null)
    try {
      const r = await api('/api/config', { method: 'PUT', body: { changes: { live_enabled: on }, restart: true } })
      setToast({ msg: on ? ('Đã bật Live.' + (r.restarted === false ? ' Khởi động lại bot để áp dụng.' : '')) : 'Đã tắt Live (chỉ còn Paper).', ok: r.restarted !== false })
    } catch (e) { setToast({ msg: e.message, ok: false }) }
    finally { setBusy(null);['status', 'audit', 'config', 'live'].forEach(k => qc.invalidateQueries({ queryKey: [k] })) }
  }

  const st = s?.state || 'stopped', up = st === 'running' || st === 'starting' || st === 'stale'
  const sub = !s ? 'Đang kiểm tra…' : st === 'stopped' ? (s.emergency ? `Bị khoá sau khi dừng khẩn cấp lúc ${fmtTime(s.emergency.t)} (UTC+7)` : s.stopped_by_user ? 'Đã dừng bởi người dùng' : 'Chưa chạy') :
    [s.uptime_s != null && `Chạy được ${fmtDur(s.uptime_s)}`, s.heartbeat_age_s != null && `heartbeat ${s.heartbeat_age_s} giây trước`, s.bot_pid && `PID ${s.bot_pid}`].filter(Boolean).join(' · ')
  const B = ({ k, children, primary, disabled, onClick }) => <button disabled={disabled || !!busy} onClick={onClick} className={cx('btn !py-3.5 md:!py-4 text-sm md:text-base disabled:opacity-40 disabled:cursor-not-allowed', primary ? 'btn-primary' : 'btn-ghost')}>{busy === k && <Spinner />}{children}</button>

  return (
    <div className="flex flex-col gap-6 lg:grid lg:grid-cols-3 lg:grid-rows-ctl-lg lg:h-full lg:min-h-0">
      <section className="card p-5 md:p-7 lg:col-span-2">
        <div className="flex items-center gap-3"><Dot c={STATE_DOT[st]} /><h2 className="text-xl font-semibold">{STATE_TXT[st]}</h2>
          {s?.config_pending_restart && up && <span className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-full px-2.5 py-0.5">Cấu hình mới chờ khởi động lại</span>}</div>
        <p className="text-sm text-mute mt-1.5">{sub}</p>
        {s?.emergency && <div className="mt-4 rounded-xl bg-downbg border border-down/20 px-4 py-3 text-sm text-down flex items-center justify-between">
          <span>Bot đang bị khoá do dừng khẩn cấp.</span><button onClick={() => setConfirm('force')} className="btn btn-ghost !py-1.5 !text-down">Gỡ khoá & khởi động</button></div>}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 md:gap-4 mt-6">
          <B k="start" disabled={up || !!s?.emergency} onClick={() => run('start', '/api/bot/start')}>▶ Khởi động</B>
          <B k="stop" disabled={!up} onClick={() => setConfirm('stop')}>■ Dừng</B>
          <B k="restart" primary disabled={!up} onClick={() => setConfirm('restart')}>⟳ Khởi động lại</B>
        </div>
        <div className="mt-6 pt-6 border-t border-line/70">
          <div className="flex items-baseline justify-between flex-wrap gap-x-3 gap-y-1">
            <h3 className="text-base font-semibold">Vốn &amp; sổ lệnh</h3>
            <span className="text-xs text-mute">Áp vốn đã cấu hình{bank != null ? ` ($${bank})` : ''} vào các sổ hiện có</span>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mt-4">
            <B k="rebase" onClick={() => setConfirm('rebase')}>Dời vốn sang cấu hình mới</B>
            <B k="reset" onClick={() => setConfirm('reset')}>Tạo lại sổ (bắt đầu lại)</B>
          </div>
        </div>
      </section>

      <div className="flex flex-col gap-6">
        <section className="card p-6 flex flex-col gap-4">
          <div><h3 className="text-base font-semibold">Chế độ giao dịch</h3><p className="text-sm text-mute mt-1">Paper: giao dịch giả. Live: tiền thật (đang phát triển — GĐ2: executor dry-run).</p></div>
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-2 text-sm">
              <span className="px-3 py-1.5 rounded-lg bg-white border border-line text-accent font-medium shadow-[0_1px_2px_rgba(20,26,46,.1)]">Paper</span>
              <span className="text-xs text-mute">luôn chạy song song</span>
            </div>
            <button disabled={!!busy} onClick={() => setConfirm(lv?.enabled ? 'live-off' : 'live-on')}
              className={cx('px-4 py-2 rounded-lg text-sm font-medium flex items-center gap-2 border transition disabled:opacity-50',
                lv?.enabled ? 'bg-downbg text-down border-down/30' : 'bg-white text-mute border-line hover:text-ink')}>
              {busy === 'live' ? <Spinner /> : <span className={cx('w-2 h-2 rounded-full', lv?.enabled ? 'bg-down' : 'bg-mute/40')} />}
              Live {lv?.enabled ? (lv?.dry_run ? '· DRY-RUN' : '· TX THẬT') : '· đang tắt'}
            </button>
          </div>
          <a href="#/config/live" className="text-xs text-accent hover:underline self-start -mt-1">Cấu hình Live →</a>
          <div className="rounded-xl border border-line bg-bg/60 p-3 text-sm">
            <div className="flex items-center justify-between"><span className="font-medium">Ví Live</span><span className="text-[11px] text-mute">{lv?.phase || '—'}</span></div>
            {!lv?.configured ? <div className="mt-1 text-xs text-mute">{lv?.reason || 'Chưa cấu hình ví live (R1_LIVE_PRIVATE_KEY trong .env).'}</div> :
              lv.ok ? <>
                <div className="mt-1 font-mono text-xs break-all text-sub">{lv.address}</div>
                <div className="mt-1 text-sub">BNB <b className="text-ink">{lv.bnb}</b> · {lv.quote_symbol} <b className="text-ink">{lv.quote_balance}</b></div>
                <div className="mt-2"><span className={cx('text-[11px] px-1.5 py-0.5 rounded', lv.dry_run ? 'bg-amber-50 text-amber-700 border border-amber-200' : 'bg-downbg text-down border border-down/30')}>{lv.dry_run ? 'DRY-RUN (chưa gửi tx)' : 'GỬI TX THẬT'}</span></div>
              </> : <div className="mt-1 text-xs text-down">{lv.reason}</div>}
          </div>
          {lv?.book && (
            <div className="rounded-xl border border-line bg-bg/60 p-3 text-sm">
              <div className="flex items-center justify-between">
                <span className="font-medium">Sổ Live</span>
                {lv.book.locked
                  ? <span className="text-[11px] px-1.5 py-0.5 rounded bg-downbg text-down border border-down/30">ĐÃ KHOÁ</span>
                  : lv.book.kill
                    ? <span className="text-[11px] px-1.5 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200">KILL-SWITCH</span>
                    : <span className="text-[11px] text-mute">đang hoạt động</span>}
              </div>
              {lv.book.locked && lv.book.lock_reason && <div className="mt-1 text-xs text-down">{lv.book.lock_reason} — xoá file .live_off để bật lại</div>}
              <div className="mt-2 grid grid-cols-3 gap-2 text-center">
                <div><div className="text-[11px] text-mute">Đang mở</div><div className="font-semibold text-ink">{lv.book.open}</div></div>
                <div><div className="text-[11px] text-mute">Đã đóng</div><div className="font-semibold text-ink">{lv.book.n_closed}</div></div>
                <div><div className="text-[11px] text-mute">PnL</div><div className={cx('font-semibold', lv.book.realized_pnl >= 0 ? 'text-up' : 'text-down')}>{lv.book.realized_pnl >= 0 ? '+' : ''}{lv.book.realized_pnl}$</div></div>
              </div>
              <div className="mt-1 text-[11px] text-mute text-center">Lỗ hôm nay {lv.book.day_loss}$ · thua liên tiếp {lv.book.consec_losses}</div>
              {lv.book.open_positions?.length > 0 && (
                <div className="mt-2 border-t border-line pt-2 space-y-1">
                  {lv.book.open_positions.map((o, i) => (
                    <div key={i} className="flex items-center justify-between text-xs">
                      <span className="font-medium text-sub">{o.sym} <span className="text-mute">{o.size_usd}$</span></span>
                      <span className="text-mute">{o.dry ? 'dry' : 'live'} · {o.t_entry_7?.slice(5, 16)}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </section>
        <section className="card p-6 flex items-center justify-between gap-4">
          <div><h3 className="text-base font-semibold">Báo cáo hằng ngày</h3><p className="text-sm text-mute mt-1">Tóm tắt 24 giờ qua của các sổ lệnh.</p></div>
          <button disabled={!!busy} onClick={() => run('report', '/api/report', { hours: 24 })} className="btn btn-ghost shrink-0 disabled:opacity-50">{busy === 'report' && <Spinner />}Chạy báo cáo</button>
        </section>
      </div>

      <div className="lg:col-span-3 grid grid-cols-1 lg:grid-cols-3 gap-6 min-h-0"><Logs /><Audit /></div>

      <section className="lg:col-span-3 rounded-2xl border border-down/30 bg-gradient-to-b from-white to-[#fff5f5] px-5 md:px-7 py-5 flex flex-wrap items-center justify-between gap-4 md:gap-8" style={{ boxShadow: '0 1px 2px rgba(20,26,46,.05),0 12px 24px -8px rgba(217,45,58,.18)' }}>
        <div><h3 className="text-base font-semibold text-down">Vùng nguy hiểm</h3>
          <p className="text-sm text-sub mt-1">Dừng bot ngay lập tức và khoá, không tự bật lại. Cần xác nhận trước khi thực hiện.</p></div>
        <button disabled={!!busy} onClick={() => setConfirm('emergency')} className="btn border-down text-down bg-white hover:bg-downbg shrink-0">{busy === 'emergency' && <Spinner />}Dừng khẩn cấp</button>
      </section>

      <Modal open={confirm === 'stop'} title="Dừng bot?" onClose={() => setConfirm(null)} footer={<><button className="btn btn-ghost" onClick={() => setConfirm(null)}>Huỷ</button><button className="btn btn-primary" onClick={() => run('stop', '/api/bot/stop')}>Dừng bot</button></>}>
        Bot sẽ dừng quét và theo dõi vị thế. Vị thế paper đang mở được giữ nguyên trong state.json và tiếp tục khi bot chạy lại.</Modal>
      <Modal open={confirm === 'restart'} title="Khởi động lại bot?" onClose={() => setConfirm(null)} footer={<><button className="btn btn-ghost" onClick={() => setConfirm(null)}>Huỷ</button><button className="btn btn-primary" onClick={() => run('restart', '/api/bot/restart')}>Khởi động lại</button></>}>
        Bot dừng rồi chạy lại ngay, đọc lại config.json. Mất vài giây theo dõi.</Modal>
      <Modal open={confirm === 'emergency'} title="Dừng khẩn cấp" onClose={() => { setConfirm(null); setTyped('') }} footer={<><button className="btn btn-ghost" onClick={() => setConfirm(null)}>Huỷ</button><button disabled={typed !== 'DỪNG'} className="btn bg-down text-white border-down disabled:opacity-40" onClick={() => run('emergency', '/api/bot/emergency-stop')}>Dừng khẩn cấp</button></>}>
        <p>Bot và supervisor bị dừng ngay, sau đó bị khoá: không tự khởi động lại kể cả khi server khởi động lại.</p>
        <p className="mt-3">Gõ <b className="text-ink">DỪNG</b> để xác nhận:</p>
        <input className="inp mt-2" value={typed} onChange={e => setTyped(e.target.value)} autoFocus /></Modal>
      <Modal open={confirm === 'force'} title="Gỡ khoá dừng khẩn cấp?" onClose={() => setConfirm(null)} footer={<><button className="btn btn-ghost" onClick={() => setConfirm(null)}>Huỷ</button><button className="btn btn-primary" onClick={() => run('force', '/api/bot/start', { force: true })}>Gỡ khoá & khởi động</button></>}>
        Bot đã bị dừng khẩn cấp. Chỉ gỡ khoá khi bạn đã kiểm tra nguyên nhân.</Modal>
      <Modal open={confirm === 'rebase'} title="Dời vốn sang cấu hình mới?" onClose={() => setConfirm(null)} footer={<><button className="btn btn-ghost" onClick={() => setConfirm(null)}>Huỷ</button><button className="btn btn-primary" onClick={() => run('rebase', '/api/bot/rebase-books')}>Dời vốn</button></>}>
        Giữ nguyên toàn bộ lệnh (đã đóng &amp; đang mở), chỉ nạp thêm phần chênh vốn vào mỗi sổ cho khớp vốn đã cấu hình{bank != null ? ` ($${bank})` : ''}. Bot sẽ dừng rồi chạy lại trong vài giây.</Modal>
      <Modal open={confirm === 'reset'} title="Tạo lại sổ?" onClose={() => setConfirm(null)} footer={<><button className="btn btn-ghost" onClick={() => setConfirm(null)}>Huỷ</button><button className="btn btn-primary" onClick={() => run('reset', '/api/bot/reset-books')}>Tạo lại sổ</button></>}>
        Sổ hiện tại (lệnh đã đóng, đường equity) sẽ được <b className="text-ink">sao lưu</b> rồi tạo sổ mới từ vốn đã cấu hình{bank != null ? ` ($${bank})` : ''}. Lịch sử cũ lưu ở các file <span className="font-mono text-xs">.bak</span> trong thư mục bot.</Modal>
      <Modal open={confirm === 'live-on'} title="Bật chế độ Live?" onClose={() => setConfirm(null)} footer={<><button className="btn btn-ghost" onClick={() => setConfirm(null)}>Huỷ</button><button className={cx('btn', lv?.dry_run ? 'btn-primary' : 'bg-down text-white border-down')} onClick={() => setLive(true)}>Bật Live</button></>}>
        {lv?.dry_run
          ? <>Live chạy <b>song song</b> với Paper (Paper vẫn tiếp tục). Hiện đang <b className="text-ink">DRY-RUN</b>: bot chỉ tính &amp; ghi log lệnh, <b>chưa gửi giao dịch thật</b> — an toàn để thử.</>
          : <span className="text-down"><b>Cảnh báo:</b> live_dry_run đang TẮT — bot sẽ <b>gửi giao dịch bằng tiền thật</b>. Chỉ bật khi bạn thực sự chắc chắn.</span>}
        <p className="mt-3 text-sm text-mute">Cần có <span className="font-mono text-xs">R1_LIVE_PRIVATE_KEY</span> trong .env. Bot sẽ khởi động lại để áp dụng. Chỉnh chi tiết ở tab <b>Cấu hình</b> (các nhóm nhãn <span className="text-down">live</span>).</p></Modal>
      <Modal open={confirm === 'live-off'} title="Tắt chế độ Live?" onClose={() => setConfirm(null)} footer={<><button className="btn btn-ghost" onClick={() => setConfirm(null)}>Huỷ</button><button className="btn btn-primary" onClick={() => setLive(false)}>Tắt Live</button></>}>
        Bot ngừng mọi hành vi live (kể cả tính/ghi log). Paper vẫn chạy bình thường. Bot sẽ khởi động lại để áp dụng.</Modal>
      <Modal wide open={!!report} title="Báo cáo 24 giờ" onClose={() => setReport(null)} footer={<button className="btn btn-primary" onClick={() => setReport(null)}>Đóng</button>}>
        <pre className={cx('bg-bg border border-line rounded-xl p-4 text-xs leading-5 font-mono max-h-[60vh] overflow-auto whitespace-pre-wrap', report?.ok ? 'text-ink' : 'text-down')}>{report?.output || '(không có nội dung)'}</pre></Modal>
      <Toast toast={toast} />
    </div>
  )
}
