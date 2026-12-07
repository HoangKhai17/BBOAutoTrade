import React, { useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Tip, cx, Loading, ErrorBox, Toast, Spinner } from './ui.jsx'
import { api, useApi } from './api.js'

const isUrlList = it => it.unit === 'url' && it.type.startsWith('list')
const toDraft = (it, v) => it.type === 'bool' ? !!v : isUrlList(it) ? (v || []).join('\n') : Array.isArray(v) ? v.join(', ') : it.type === 'dict' ? JSON.stringify(v) : v == null ? '' : String(v)
const toValue = (it, d) => {
  if (it.type === 'bool') return d
  if (isUrlList(it)) return d.split('\n').map(s => s.trim()).filter(Boolean)
  if (it.type === 'dict') { try { return JSON.parse(d) } catch { return d } }
  if (it.type === 'str?') return d.trim() || null
  return d
}
const UNIT = { usd: 'USD', 'giây': 'giây', block: 'block' }
const SCOPE_CLS = { chung: 'bg-bg text-mute', paper: 'bg-accentbg text-accent', live: 'bg-downbg text-down' }
const defTxt = it => it.secret ? 'xem mã nguồn' : it.type === 'bool' ? (it.default ? 'bật' : 'tắt') : Array.isArray(it.default) ? it.default.join(', ') : it.unit === 'pct' ? `${it.default} (${+(it.default * 100).toFixed(2)}%)` : it.default == null ? 'trống' : typeof it.default === 'object' ? JSON.stringify(it.default) : String(it.default)

function Sw({ on, set }) {
  return <button type="button" onClick={() => set(!on)} className={cx('w-11 h-6 rounded-full relative transition shrink-0', on ? 'bg-accent' : 'bg-[#d6dae2]')}><span className={cx('absolute top-0.5 w-5 h-5 rounded-full bg-white shadow transition-all', on ? 'left-[22px]' : 'left-0.5')} /></button>
}
function Field({ it, val, set, dirty, err }) {
  const ring = err ? '!border-down !ring-2 !ring-down/15' : dirty && '!border-accent !ring-2 !ring-accent/15'
  if (it.type === 'bool') return <Sw on={val} set={set} />
  if (isUrlList(it) || it.type === 'dict') return <textarea rows={Math.max(2, val.split('\n').length)} className={cx('inp font-mono !text-xs leading-5 resize-y', ring)} value={val} onChange={e => set(e.target.value)} spellCheck={false} />
  const unit = it.unit === 'pct' ? (val !== '' && !isNaN(val) ? `≈ ${+(Number(val) * 100).toFixed(2)}%` : '') : UNIT[it.unit] || ''
  return <div className="relative"><input className={cx('inp pr-20', it.unit === 'url' && 'font-mono !text-xs', ring)} value={val} onChange={e => set(e.target.value)} spellCheck={false} />{unit && <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-mute pointer-events-none">{unit}</span>}</div>
}

export default function Config() {
  const qc = useQueryClient()
  const q = useApi('config', '/api/config')
  const st = useApi('status', '/api/status')
  const [gi, setGi] = useState(0), [adv, setAdv] = useState(false)
  const [drafts, setDrafts] = useState({}), [errors, setErrors] = useState({}), [busy, setBusy] = useState(false), [toast, setToast] = useState(null)
  const items = q.data?.items || []
  const base = useMemo(() => Object.fromEntries(items.map(it => [it.key, toDraft(it, it.value)])), [q.data])
  useEffect(() => { setDrafts(base) }, [base])
  useEffect(() => { if (toast) { const t = setTimeout(() => setToast(null), 4000); return () => clearTimeout(t) } }, [toast])
  const deepDone = useRef(false)
  useEffect(() => {   // deep-link #/config/<scope|groupId> (e.g. #/config/live) selects the matching group once
    const gs = q.data?.groups
    if (deepDone.current || !gs) return
    deepDone.current = true
    const sub = location.hash.split('/')[2] || ''
    if (sub) { const i = gs.findIndex(x => x.scope === sub || x.id === sub); if (i >= 0) setGi(i) }
  }, [q.data])

  if (q.isLoading) return <div className="card h-full"><Loading label="Đang tải cấu hình…" /></div>
  if (q.error) return <div className="card h-full"><ErrorBox error={q.error} onRetry={q.refetch} /></div>

  const groups = q.data.groups
  const g = groups[gi]
  const dirtyKeys = items.filter(it => drafts[it.key] !== undefined && drafts[it.key] !== base[it.key]).map(it => it.key)
  const gItems = items.filter(it => it.group === g.id)
  const shown = gItems.filter(it => adv || !it.advanced || dirtyKeys.includes(it.key) || errors[it.key])
  const hidden = gItems.length - shown.length
  const running = st.data?.supervisor_pid != null
  const set = (k, v) => { setDrafts(d => ({ ...d, [k]: v })); setErrors(e => { const n = { ...e }; delete n[k]; return n }) }

  const save = async restart => {
    setBusy(true); setErrors({})
    const changes = Object.fromEntries(dirtyKeys.map(k => [k, toValue(items.find(i => i.key === k), drafts[k])]))
    try {
      const r = await api('/api/config', { method: 'PUT', body: { changes, restart } })
      setToast({ msg: r.restarted != null ? (r.restarted ? 'Đã lưu và khởi động lại bot.' : 'Đã lưu, nhưng khởi động lại thất bại: ' + r.message) : 'Đã lưu. Thay đổi có hiệu lực sau khi khởi động lại bot.', ok: r.restarted !== false })
      await qc.invalidateQueries({ queryKey: ['config'] }); qc.invalidateQueries({ queryKey: ['status'] })
    } catch (e) {
      if (e.status === 422 && e.data?.errors) {
        setErrors(e.data.errors)
        const bad = Object.keys(e.data.errors)[0], it = items.find(i => i.key === bad)
        if (it) { setGi(groups.findIndex(x => x.id === it.group)); if (it.advanced) setAdv(true) }
      }
      setToast({ msg: e.message, ok: false })
    } finally { setBusy(false) }
  }
  const pendingRestart = st.data?.config_pending_restart && !dirtyKeys.length

  return (
    <div className="md:h-full md:min-h-0 flex flex-col">
      {pendingRestart && <div className="shrink-0 mb-5 card !rounded-xl px-6 py-3 flex items-center justify-between gap-3 flex-wrap text-sm border-amber-200 !bg-amber-50">
        <span className="text-amber-800">Cấu hình đã thay đổi sau lần khởi động gần nhất. Bot vẫn đang chạy với thông số cũ.</span>
        <button onClick={async () => { setBusy(true); try { const r = await api('/api/bot/restart', { method: 'POST' }); setToast({ msg: r.ok ? 'Đã khởi động lại bot.' : r.message, ok: r.ok }) } catch (e) { setToast({ msg: e.message, ok: false }) } finally { setBusy(false); qc.invalidateQueries({ queryKey: ['status'] }) } }} className="btn btn-ghost !py-1.5">Khởi động lại ngay</button>
      </div>}
      <div className="md:flex-1 md:min-h-0 grid grid-cols-1 md:grid-cols-cfg 3xl:grid-cols-cfg-wide gap-4 md:gap-6 md:items-stretch">
        <nav className="card p-2 self-start flex md:block gap-1 overflow-x-auto">
          {groups.map((x, i) => {
            const n = items.filter(it => it.group === x.id && dirtyKeys.includes(it.key)).length
            const ov = items.filter(it => it.group === x.id && it.overridden).length
            return <button key={x.id} onClick={() => setGi(i)} className={cx('shrink-0 md:w-full text-left px-4 py-3 rounded-xl text-sm font-medium transition flex items-center gap-2 md:justify-between whitespace-nowrap', i === gi ? 'bg-accentbg text-accent shadow-[0_1px_2px_rgba(79,70,229,.2)]' : 'text-sub hover:bg-bg')}>
              <span className="truncate">{x.short}</span>
              <span className="flex items-center gap-1.5 shrink-0">
                {x.scope && <span className={cx('text-[9px] leading-none px-1 py-0.5 rounded font-normal', SCOPE_CLS[x.scope] || 'bg-bg text-mute')}>{x.scope}</span>}
                {n ? <span className="w-2 h-2 rounded-full bg-accent" title={`${n} thay đổi chưa lưu`} /> : ov ? <span className="text-[11px] text-mute font-normal" title="Số thông số đang khác mặc định">{ov}</span> : null}
              </span></button>
          })}
        </nav>
        <section className="card flex flex-col md:min-h-0 md:overflow-hidden">
          <header className="flex items-start justify-between gap-3 px-4 md:px-8 pt-5 md:pt-7 pb-4 md:pb-5 border-b border-line shrink-0">
            <div><h2 className="text-lg font-semibold">{g.title}</h2><p className="text-sm text-mute mt-1">{g.desc}</p></div>
            <label className="flex items-center gap-3 text-sm text-sub cursor-pointer shrink-0 mt-1"><Sw on={adv} set={setAdv} />Nâng cao</label>
          </header>
          <div className="divide-y divide-line/80 md:flex-1 md:overflow-auto">
            {shown.map(it => {
              const dirty = dirtyKeys.includes(it.key), defD = toDraft(it, it.default)
              return (
                <div key={it.key} className="grid grid-cols-1 md:grid-cols-cfg-row gap-3 md:gap-10 px-4 md:px-8 py-4 md:py-5 md:items-center">
                  <div>
                    <div className="flex items-center text-sm font-medium text-ink">{it.label}{it.help && <Tip>{it.help}</Tip>}
                      {it.overridden && !dirty && <span className="ml-2 text-[11px] font-normal text-accent bg-accentbg rounded px-1.5 py-px">đã chỉnh</span>}
                      {dirty && <span className="ml-2 text-[11px] font-normal text-mute border border-line rounded px-1.5 py-px">chưa lưu · cần khởi động lại</span>}</div>
                    <div className="text-xs text-mute mt-1"><code className="font-mono">{it.key}</code> · mặc định {defTxt(it)}
                      {dirty && <button className="ml-2 text-accent" onClick={() => set(it.key, base[it.key])}>hoàn tác</button>}
                      {!dirty && it.overridden && !it.secret && drafts[it.key] !== defD && <button className="ml-2 text-accent" onClick={() => set(it.key, defD)}>về mặc định</button>}</div>
                    {errors[it.key] && <div className="text-xs text-down mt-1">{errors[it.key]}</div>}
                  </div>
                  <Field it={it} val={drafts[it.key] ?? base[it.key]} set={v => set(it.key, v)} dirty={dirty} err={errors[it.key]} />
                </div>)
            })}
          </div>
          <footer className="px-4 md:px-8 py-3 md:py-4 border-t border-line flex items-center justify-between gap-3 text-sm shrink-0">
            <span className="text-mute">{hidden > 0 ? `${hidden} thông số khác nằm trong "Nâng cao"` : ''}</span>
            <button className="text-sub hover:text-ink" onClick={() => gItems.forEach(it => !it.secret && set(it.key, toDraft(it, it.default)))}>Khôi phục mặc định nhóm này</button>
          </footer>
        </section>
        <aside className="card p-6 hidden 3xl:block self-start">
          <div className="text-xs font-medium text-mute uppercase tracking-wider">Hướng dẫn nhóm</div>
          <h3 className="text-base font-semibold mt-2">{g.short}</h3>
          <p className="text-sm text-sub mt-2 leading-6">{g.desc}</p>
          <ul className="mt-5 space-y-2 text-sm text-sub list-disc pl-4">
            <li>{shown.length} thông số đang hiện{hidden > 0 ? `, ${hidden} ẩn trong Nâng cao` : ''}.</li>
            <li>Di chuột vào dấu <b>?</b> để xem giải thích.</li>
            <li>Bot chỉ đọc cấu hình khi khởi động. Mọi thay đổi cần khởi động lại.</li>
            <li>API key trong URL được che. Giữ nguyên dòng bị che thì key cũ được giữ.</li>
          </ul>
          <div className="mt-6 pt-5 border-t border-line text-xs text-mute leading-5">Lưu vào <code className="font-mono">bot/config.json</code> (ghi đè CFG trong bot.py). Mỗi lần lưu có bản sao lưu trong <code className="font-mono">config_backups/</code>.</div>
        </aside>
      </div>
      <div className="shrink-0 flex justify-center pt-5">
        <div className="float flex flex-wrap items-center justify-center gap-2 md:gap-4 pl-4 md:pl-6 pr-3 py-2.5 max-w-full !bg-ink/90 text-white !border-white/10">
          <span className="text-xs md:text-sm w-full md:w-auto text-center md:text-left">{dirtyKeys.length ? <><b>{dirtyKeys.length}</b> thay đổi chưa lưu · cần khởi động lại</> : 'Chưa có thay đổi'}</span>
          <button disabled={!dirtyKeys.length || busy} onClick={() => { setDrafts(base); setErrors({}) }} className="text-sm text-white/70 hover:text-white px-2 disabled:opacity-40">Hoàn tác</button>
          <button disabled={!dirtyKeys.length || busy} onClick={() => save(false)} className="btn btn-ghost !py-2 disabled:opacity-50">Lưu</button>
          <button disabled={!dirtyKeys.length || busy || !running} title={running ? '' : 'Bot đang dừng'} onClick={() => save(true)} className="btn btn-primary !py-2 disabled:opacity-50">{busy && <Spinner className="!border-white/40 !border-t-white" />}Lưu & khởi động lại</button>
        </div>
      </div>
      <Toast toast={toast} />
    </div>
  )
}
