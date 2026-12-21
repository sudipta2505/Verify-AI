import { useEffect, useState } from 'react'
import { api, when } from '../api'
import { useAuth } from '../auth.jsx'
import { Icon, Pill, answerStyle } from '../ui.jsx'

// Categorical slots 1 and 2 of the validated default palette (light surface).
const SERIES = [
  { key: 'users', label: 'Signed-in users', color: '#257de0' },
  { key: 'guests', label: 'Guests', color: '#f47230' },
]
const KIND_LABEL = { text: 'Text', url: 'News link', image: 'Image' }

function Tile({ icon, label, value, note }) {
  return (
    <div className="glass rounded-2xl p-5">
      <span className="grid h-10 w-10 place-items-center rounded-xl bg-gradient-brand text-white shadow-md"><Icon name={icon} className="h-5 w-5" /></span>
      <div className="mt-4 font-display text-3xl font-extrabold tabular-nums">{value ?? '–'}</div>
      <div className="text-sm text-mut">{label}</div>
      {note && <div className="mt-1 text-xs text-mut">{note}</div>}
    </div>
  )
}

function shortDay(day) {
  return new Date(day + 'T12:00:00').toLocaleDateString([], { day: 'numeric', month: 'short' })
}

// Stacked bars, one per day: signed-in checks below, guest checks on top.
function ChecksChart({ rows }) {
  const [hover, setHover] = useState(null), [table, setTable] = useState(false)
  const max = Math.max(1, ...rows.map(r => r.users + r.guests))
  const top = Math.max(1, Math.ceil(max / 5) * 5)
  const H = 180
  const every = Math.ceil(rows.length / 8)
  return (
    <div className="glass rounded-3xl p-5 sm:p-6">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
        <h2 className="mr-auto font-display text-lg font-bold">Checks per day</h2>
        {SERIES.map(s => (
          <span key={s.key} className="flex items-center gap-1.5 text-sm text-slate-600">
            <span className="h-3 w-3 rounded-sm" style={{ background: s.color }} />{s.label}
          </span>
        ))}
        <button onClick={() => setTable(!table)} className="rounded-lg px-2 py-1 text-sm font-semibold text-brand hover:bg-white">
          {table ? 'Show chart' : 'Show table'}
        </button>
      </div>
      {table ? (
        <div className="mt-4 max-h-72 overflow-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-mut"><tr><th className="py-1">Day</th><th>Signed-in</th><th>Guests</th><th>Errors</th></tr></thead>
            <tbody className="tabular-nums">{[...rows].reverse().map(r => (
              <tr key={r.day} className="border-t border-line"><td className="py-1">{shortDay(r.day)}</td><td>{r.users}</td><td>{r.guests}</td><td>{r.errors}</td></tr>
            ))}</tbody>
          </table>
        </div>
      ) : (
        <div className="relative mt-4">
          <div className="pointer-events-none absolute inset-x-0 top-0 flex items-start justify-between text-xs text-mut">
            <span>{top}</span>
          </div>
          <div className="absolute inset-x-0 border-t border-dashed border-slate-200" style={{ top: 0 }} />
          <div className="flex items-end gap-[2px] border-b border-slate-300" style={{ height: H }} onMouseLeave={() => setHover(null)}>
            {rows.map((r, i) => {
              const total = r.users + r.guests
              return (
                <div key={r.day} className="relative flex h-full flex-1 cursor-default flex-col justify-end"
                  onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={0}
                  aria-label={`${shortDay(r.day)}: ${r.users} signed-in, ${r.guests} guest checks, ${r.errors} errors`}>
                  {hover === i && <div className="absolute inset-0 rounded bg-slate-100/70" />}
                  {total > 0 && (
                    <div className="relative mx-auto flex w-full max-w-6 flex-col justify-end gap-[2px]" style={{ height: (total / top) * H }}>
                      {r.guests > 0 && <div className="rounded-t-[4px]" style={{ flex: r.guests, background: SERIES[1].color }} />}
                      {r.users > 0 && <div className={r.guests ? '' : 'rounded-t-[4px]'} style={{ flex: r.users, background: SERIES[0].color }} />}
                    </div>
                  )}
                  {r.errors > 0 && <span className="absolute -bottom-0.5 left-1/2 h-1.5 w-1.5 -translate-x-1/2 rounded-full bg-rose-600" />}
                </div>
              )
            })}
          </div>
          <div className="mt-1 flex gap-[2px] text-[11px] text-mut">
            {rows.map((r, i) => <span key={r.day} className="flex-1 text-center whitespace-nowrap">{(rows.length - 1 - i) % every === 0 ? shortDay(r.day) : ''}</span>)}
          </div>
          {hover !== null && rows[hover] && (
            <div className="pointer-events-none absolute top-4 z-10 rounded-xl bg-white px-3 py-2 text-xs shadow-lg ring-1 ring-line"
              style={{ left: `${Math.min(80, Math.max(0, (hover / rows.length) * 100 - 5))}%` }}>
              <div className="font-semibold">{shortDay(rows[hover].day)}</div>
              {SERIES.map(s => <div key={s.key} className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: s.color }} />{s.label}: <b className="tabular-nums">{rows[hover][s.key]}</b></div>)}
              <div className="text-mut">Errors: <b className="tabular-nums text-ink">{rows[hover].errors}</b></div>
            </div>
          )}
          <p className="mt-2 flex items-center gap-1.5 text-xs text-mut"><span className="h-1.5 w-1.5 rounded-full bg-rose-600" /> a red dot marks a day with failed checks</p>
        </div>
      )}
    </div>
  )
}

function Breakdown({ title, items }) {
  const total = items.reduce((n, i) => n + i.value, 0)
  return (
    <div className="glass rounded-3xl p-5 sm:p-6">
      <h2 className="font-display text-lg font-bold">{title}</h2>
      {total === 0 ? <p className="mt-3 text-sm text-mut">No checks in this period.</p> : (
        <ul className="mt-4 space-y-3">{items.map(i => (
          <li key={i.label}>
            <div className="flex justify-between text-sm"><span>{i.label}</span><span className="tabular-nums text-mut">{i.value} · {Math.round(i.value / total * 100)}%</span></div>
            <div className="mt-1 h-2 overflow-hidden rounded-full bg-slate-100"><div className={`h-full rounded-full ${i.bar || 'bg-gradient-brand'}`} style={{ width: `${i.value / total * 100}%` }} /></div>
          </li>
        ))}</ul>
      )}
    </div>
  )
}

const ago = t => {
  if (!t) return 'never'
  const h = (Date.now() / 1000 - t) / 3600
  return h < 1 ? 'less than an hour ago' : h < 48 ? `${Math.round(h)} hours ago` : `${Math.round(h / 24)} days ago`
}

function Switch({ on, onChange, label, help, busy }) {
  return (
    <div className="flex items-start gap-4 py-3">
      <div className="min-w-0 flex-1"><div className="font-semibold">{label}</div><div className="text-sm text-mut">{help}</div></div>
      <button role="switch" aria-checked={on} aria-label={label} disabled={busy} onClick={() => onChange(!on)}
        className={`relative mt-1 h-7 w-12 shrink-0 rounded-full transition disabled:opacity-50 ${on ? 'bg-emerald-500' : 'bg-slate-300'}`}>
        <span className={`absolute top-1 h-5 w-5 rounded-full bg-white shadow transition-all ${on ? 'left-6' : 'left-1'}`} />
      </button>
    </div>
  )
}

function SystemTab() {
  const [s, setS] = useState(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  useEffect(() => { api('/admin/system').then(setS).catch(x => setErr(x.message)) }, [])
  const change = async patch => {
    setBusy(true)
    try { const settings = await api('/admin/settings', 'POST', patch); setS(v => ({ ...v, settings, web_search: settings.web_search })) }
    catch (x) { setErr(x.message) }
    setBusy(false)
  }
  if (err) return <p className="mt-6 text-rose-700">{err}</p>
  if (!s) return <div className="mt-6 h-64 rounded-3xl skeleton" />
  const items = [
    ['Models loaded', s.models_loaded], ['Trained Wikipedia model', s.trained_wikipedia_model],
    ['Image reading (Tesseract)', s.image_reading], ['Live web search', s.web_search],
    ['Email for password resets', s.email],
  ]
  const backupOld = !s.last_backup || Date.now() / 1000 - s.last_backup > 2 * 86400
  return (
    <div className="mt-6 grid gap-6 md:grid-cols-2">
      <div className="glass rounded-3xl p-5 sm:p-6">
        <h2 className="font-display text-lg font-bold">Health</h2>
        <ul className="mt-4 space-y-2 text-sm">
          {items.map(([label, ok]) => (
            <li key={label} className="flex items-start gap-2">
              <span className={`mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full ${ok ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>
                <Icon name={ok ? 'check' : 'alert'} className="h-3 w-3" /></span>
              <span>{label}: <b>{ok ? 'on' : 'off'}</b></span>
            </li>
          ))}
          <li>Up for <b>{Math.floor(s.uptime_seconds / 3600)} h {Math.floor(s.uptime_seconds % 3600 / 60)} min</b></li>
          <li>Wikipedia copy: <b>{s.wikipedia_local ? `${(s.wikipedia_local.pages / 1e6).toFixed(2)}M pages (${s.wikipedia_local.snapshot})` : 'not found'}</b></li>
          <li>Free disk space: <b>{s.disk_free_gb} GB</b> · Database: <b>{s.database_mb ?? '–'} MB</b></li>
          <li className={backupOld ? 'font-semibold text-amber-700' : ''}>Last backup: <b>{ago(s.last_backup)}</b></li>
          <li className="break-all">Standard model: <b>{s.models.standard}</b></li>
          <li>Wikipedia model: <b>{s.models.wikipedia || 'standard model'}</b></li>
        </ul>
        {!s.email && <p className="mt-4 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800 ring-1 ring-amber-200">
          Email isn't set up, so reset links are written to <code>backend/logs/server.log</code> instead of being emailed. See “Password reset emails” in the README.</p>}
      </div>
      <div className="space-y-6">
        <div className="glass rounded-3xl p-5 sm:p-6">
          <h2 className="font-display text-lg font-bold">Switches</h2>
          <div className="mt-2 divide-y divide-line">
            <Switch on={s.settings.web_search} busy={busy} onChange={v => change({ web_search: v })} label="Live web search"
              help="Wikidata, news and fact-checker lookups. Turn off if those services are failing or slow; checks then use Wikipedia only." />
            <Switch on={s.settings.guest_checks} busy={busy} onChange={v => change({ guest_checks: v })} label="Free guest checks"
              help="Lets visitors try 2 checks without an account. Turn off during abuse or heavy load." />
          </div>
        </div>
        <div className="glass rounded-3xl p-5 sm:p-6">
          <h2 className="font-display text-lg font-bold">Recent failed checks</h2>
          {s.recent_failures.length === 0 ? <p className="mt-3 text-sm text-mut">None. 🎉</p> : (
            <ul className="mt-3 space-y-1.5 text-sm">{s.recent_failures.map((f, i) => (
              <li key={i} className="flex gap-2"><span className="tabular-nums text-mut">{when(f.created)}</span>
                <span>{KIND_LABEL[f.kind] || f.kind}</span><span className="text-mut">· {f.guest ? 'guest' : 'signed-in'}</span></li>
            ))}</ul>
          )}
          <p className="mt-3 text-xs text-mut">Details are in <code>backend/logs/server.log</code> on the server.</p>
        </div>
      </div>
    </div>
  )
}

function Overview() {
  const [days, setDays] = useState(30), [o, setO] = useState(null), [err, setErr] = useState('')
  useEffect(() => { setO(null); api(`/admin/overview?days=${days}`).then(setO).catch(x => setErr(x.message)) }, [days])
  if (err) return <p className="mt-6 text-rose-700">{err}</p>
  const c = o?.checks
  return (
    <div className="mt-6 space-y-6">
      <div className="flex gap-1" role="group" aria-label="Period">
        {[7, 30, 90].map(d => (
          <button key={d} onClick={() => setDays(d)} aria-pressed={days === d}
            className={`rounded-xl px-3 py-1.5 text-sm font-semibold ${days === d ? 'bg-ink text-white' : 'bg-white/70 text-slate-600 ring-1 ring-line hover:text-ink'}`}>
            Last {d} days</button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Tile icon="shield" label="Checks" value={c?.ok} note={c && `${c.users} signed-in · ${c.guests} guest`} />
        <Tile icon="alert" label="Failed checks" value={c?.errors} note={c && c.total ? `${Math.round(c.errors / c.total * 100)}% of all` : null} />
        <Tile icon="history" label="Average time" value={o?.seconds.average != null ? `${o.seconds.average} s` : '–'} note={o?.seconds.p90 != null ? `9 in 10 under ${o.seconds.p90} s` : null} />
        <Tile icon="user" label="Accounts" value={o?.users.total} note={o && `${o.users.new} new · ${c.active_users} active`} />
      </div>
      {o ? <ChecksChart rows={o.per_day} /> : <div className="h-64 rounded-3xl skeleton" />}
      {o && (
        <div className="grid gap-6 md:grid-cols-2">
          <Breakdown title="Answers shown" items={Object.entries(answerStyle).map(([tone, s]) => ({ label: s.label, value: o.answers[tone] || 0, bar: s.bar }))} />
          <Breakdown title="What people check" items={Object.entries(KIND_LABEL).map(([k, label]) => ({ label, value: o.kinds[k] || 0 }))} />
          <div className="glass rounded-3xl p-5 sm:p-6">
            <h2 className="font-display text-lg font-bold">Feedback and sharing</h2>
            <ul className="mt-4 space-y-2 text-sm">
              <li className="flex items-center gap-2"><Icon name="thumbUp" className="h-4 w-4 text-emerald-600" /> Helpful: <b>{o.feedback.up}</b></li>
              <li className="flex items-center gap-2"><Icon name="thumbDown" className="h-4 w-4 text-rose-600" /> Wrong: <b>{o.feedback.down}</b>
                {o.feedback.unreviewed_down > 0 && <span className="rounded-full bg-rose-50 px-2 py-0.5 text-xs font-semibold text-rose-700 ring-1 ring-rose-200">{o.feedback.unreviewed_down} to review</span>}</li>
              <li className="flex items-center gap-2"><Icon name="share" className="h-4 w-4 text-brand" /> Share links: <b>{o.shares.links}</b> · opened <b>{o.shares.views}</b> times</li>
              <li className="flex items-center gap-2"><Icon name="book" className="h-4 w-4 text-brand" /> Saved checks (all time): <b>{o.saved_checks}</b></li>
            </ul>
          </div>
        </div>
      )}
      <p className="text-xs text-mut">Counts start from when this page was added. They hold no text: only the kind of check, signed-in or guest, time taken and the answer shown.</p>
    </div>
  )
}

const LABEL = { SUPPORTS: 'Supported', REFUTES: 'Refuted', 'NOT ENOUGH INFO': 'Not enough info', CONFLICTING: 'Conflicting', UNCONFIRMED: 'Unconfirmed' }

function FeedbackInbox() {
  const [status, setStatus] = useState('unreviewed'), [vote, setVote] = useState('down')
  const [rows, setRows] = useState(null), [err, setErr] = useState('')
  useEffect(() => {
    setRows(null)
    api(`/admin/feedback?status=${status}&vote=${vote}&limit=100`).then(setRows).catch(x => setErr(x.message))
  }, [status, vote])
  const review = async (f, reviewed) => {
    await api(`/admin/feedback/${f.id}/review`, 'POST', { reviewed })
    setRows(rs => status === 'all' ? rs.map(r => r.id === f.id ? { ...r, reviewed: reviewed ? Date.now() / 1000 : null } : r) : rs.filter(r => r.id !== f.id))
  }
  const select = (value, set, options, label) => (
    <label className="flex items-center gap-2 text-sm text-mut">{label}
      <select value={value} onChange={e => set(e.target.value)} className="rounded-xl bg-white px-3 py-1.5 text-sm text-ink ring-1 ring-line">
        {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select></label>
  )
  return (
    <div className="mt-6">
      <div className="flex flex-wrap items-center gap-3">
        {select(vote, setVote, [['down', '👎 Wrong answers'], ['up', '👍 Helpful'], ['all', 'All votes']], 'Show')}
        {select(status, setStatus, [['unreviewed', 'Not reviewed'], ['reviewed', 'Reviewed'], ['all', 'All']], 'Status')}
        <a href={`/api/admin/feedback/export?vote=${vote}`} className="ml-auto inline-flex items-center gap-1.5 rounded-xl bg-white px-3 py-1.5 text-sm font-semibold text-brand ring-1 ring-line hover:bg-indigo-50">
          <Icon name="copy" className="h-4 w-4" /> Export as JSONL</a>
      </div>
      {err && <p className="mt-4 text-rose-700">{err}</p>}
      {!rows ? <div className="mt-4 space-y-3">{[0, 1].map(i => <div key={i} className="h-28 rounded-2xl skeleton" />)}</div>
        : rows.length === 0 ? <div className="glass mt-4 rounded-3xl p-8 text-center text-mut">Nothing here. 🎉</div>
          : <ul className="mt-4 space-y-3">{rows.map(f => (
            <li key={f.id} className="glass rounded-2xl p-5">
              <div className="flex flex-wrap items-center gap-2 text-xs text-mut">
                <Icon name={f.vote === 'down' ? 'thumbDown' : 'thumbUp'} className={`h-4 w-4 ${f.vote === 'down' ? 'text-rose-600' : 'text-emerald-600'}`} />
                <span>{when(f.created)}</span><span>·</span><span>{f.guest ? 'Guest' : 'Signed-in user'}</span>
                {f.kind && <><span>·</span><span>{KIND_LABEL[f.kind] || f.kind}</span></>}
                <span>·</span><span>We answered <b className="text-ink">{f.answer}</b></span>
                {f.reviewed && <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700 ring-1 ring-emerald-200">Reviewed</span>}
              </div>
              <p className="mt-2 line-clamp-4 text-[15px] leading-7 whitespace-pre-line">{f.text}</p>
              {f.comment && <p className="mt-2 rounded-xl bg-amber-50 px-3 py-2 text-sm text-amber-900 ring-1 ring-amber-200">“{f.comment}”</p>}
              {f.claims.length > 0 && (
                <ul className="mt-2 space-y-1 text-sm text-slate-600">{f.claims.map((c, i) => <li key={i}>• {c.claim} <span className="text-mut">({LABEL[c.label] || c.label})</span></li>)}</ul>
              )}
              <div className="mt-3 flex justify-end">
                <button onClick={() => review(f, !f.reviewed)} className="rounded-xl bg-white px-3 py-1.5 text-sm font-semibold ring-1 ring-line hover:text-brand">
                  {f.reviewed ? 'Mark as not reviewed' : 'Mark as reviewed'}</button>
              </div>
            </li>
          ))}</ul>}
    </div>
  )
}

const TOPIC_LABEL = { 'wrong-answer': 'Wrong answer', bug: 'Bug', privacy: 'Privacy', idea: 'Idea', other: 'Other' }

function Messages() {
  const [status, setStatus] = useState('open'), [rows, setRows] = useState(null), [err, setErr] = useState('')
  useEffect(() => { setRows(null); api(`/admin/messages?status=${status}`).then(setRows).catch(x => setErr(x.message)) }, [status])
  const mark = async (m, handled) => {
    await api(`/admin/messages/${m.id}/handled`, 'POST', { handled })
    setRows(rs => status === 'all' ? rs.map(r => r.id === m.id ? { ...r, handled: handled ? Date.now() / 1000 : null } : r) : rs.filter(r => r.id !== m.id))
  }
  const remove = async m => {
    if (!confirm('Delete this message for good?')) return
    await api(`/admin/messages/${m.id}`, 'DELETE'); setRows(rs => rs.filter(r => r.id !== m.id))
  }
  return (
    <div className="mt-6">
      <label className="flex items-center gap-2 text-sm text-mut">Show
        <select value={status} onChange={e => setStatus(e.target.value)} className="rounded-xl bg-white px-3 py-1.5 text-sm text-ink ring-1 ring-line">
          <option value="open">Not handled</option><option value="handled">Handled</option><option value="all">All</option>
        </select></label>
      {err && <p className="mt-4 text-rose-700">{err}</p>}
      {!rows ? <div className="mt-4 h-28 rounded-2xl skeleton" />
        : rows.length === 0 ? <div className="glass mt-4 rounded-3xl p-8 text-center text-mut">No messages here.</div>
          : <ul className="mt-4 space-y-3">{rows.map(m => (
            <li key={m.id} className="glass rounded-2xl p-5">
              <div className="flex flex-wrap items-center gap-2 text-xs text-mut">
                <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-semibold text-brand ring-1 ring-indigo-100">{TOPIC_LABEL[m.topic] || m.topic}</span>
                <span>{when(m.created)}</span><span>·</span><b className="text-ink">{m.name}</b>
                <a href={`mailto:${m.email}`} className="font-semibold text-brand underline">{m.email}</a>
                <span>{m.signed_in ? '· signed-in user' : '· not signed in'}</span>
                {m.handled && <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700 ring-1 ring-emerald-200">Handled</span>}
              </div>
              <p className="mt-2 text-[15px] leading-7 whitespace-pre-line">{m.message}</p>
              <div className="mt-3 flex justify-end gap-2">
                <button onClick={() => remove(m)} className="rounded-xl px-3 py-1.5 text-sm font-semibold text-rose-600 hover:bg-rose-50">Delete</button>
                <button onClick={() => mark(m, !m.handled)} className="rounded-xl bg-white px-3 py-1.5 text-sm font-semibold ring-1 ring-line hover:text-brand">
                  {m.handled ? 'Mark as not handled' : 'Mark as handled'}</button>
              </div>
            </li>
          ))}</ul>}
    </div>
  )
}

function Users() {
  const { user } = useAuth()
  const [q, setQ] = useState(''), [data, setData] = useState(null), [err, setErr] = useState('')
  const load = query => api(`/admin/users?q=${encodeURIComponent(query)}&limit=100`).then(setData).catch(x => setErr(x.message))
  useEffect(() => { const t = setTimeout(() => load(q), 250); return () => clearTimeout(t) }, [q])
  const act = async (u, action) => {
    setErr('')
    try {
      if (action === 'delete') {
        if (!confirm(`Delete ${u.email} and all their checks, feedback and share links? This can't be undone.`)) return
        await api(`/admin/users/${u.id}`, 'DELETE')
      } else {
        await api(`/admin/users/${u.id}/disable`, 'POST', { disabled: action === 'disable' })
      }
      load(q)
    } catch (x) { setErr(x.message) }
  }
  return (
    <div className="mt-6">
      <label className="relative block max-w-md">
        <Icon name="search" className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
        <input className="field !py-2.5 pl-9" placeholder="Search by name or email…" value={q} onChange={e => setQ(e.target.value)} aria-label="Search accounts" />
      </label>
      {err && <p role="alert" className="mt-4 rounded-xl bg-rose-50 px-3 py-2 text-sm text-rose-700 ring-1 ring-rose-200">{err}</p>}
      {!data ? <div className="mt-4 h-40 rounded-3xl skeleton" /> : (
        <div className="glass mt-4 overflow-x-auto rounded-3xl">
          <table className="w-full min-w-[640px] text-sm">
            <thead className="text-left text-xs tracking-wide text-mut uppercase">
              <tr><th className="px-4 py-3">Account</th><th>Joined</th><th>Checks</th><th>Last check</th><th className="pr-4 text-right">Actions</th></tr>
            </thead>
            <tbody>{data.users.map(u => (
              <tr key={u.id} className="border-t border-line">
                <td className="px-4 py-3">
                  <div className="font-semibold">{u.name} {u.is_admin && <span className="ml-1 rounded-full bg-indigo-50 px-2 py-0.5 text-xs text-brand ring-1 ring-indigo-100">admin</span>}
                    {u.disabled && <span className="ml-1 rounded-full bg-rose-50 px-2 py-0.5 text-xs text-rose-700 ring-1 ring-rose-200">disabled</span>}</div>
                  <div className="text-mut">{u.email}</div>
                </td>
                <td className="whitespace-nowrap">{new Date(u.created * 1000).toLocaleDateString()}</td>
                <td className="tabular-nums">{u.checks}</td>
                <td className="whitespace-nowrap">{u.last_check ? ago(u.last_check) : '–'}</td>
                <td className="pr-4 text-right whitespace-nowrap">
                  {u.id !== user.id && !u.is_admin && <>
                    <button onClick={() => act(u, u.disabled ? 'enable' : 'disable')} className="rounded-lg px-2 py-1 font-semibold text-slate-600 hover:bg-white">
                      {u.disabled ? 'Enable' : 'Disable'}</button>
                    <button onClick={() => act(u, 'delete')} className="rounded-lg px-2 py-1 font-semibold text-rose-600 hover:bg-rose-50">Delete</button>
                  </>}
                </td>
              </tr>
            ))}</tbody>
          </table>
          <p className="border-t border-line px-4 py-3 text-xs text-mut">{data.total} {data.total === 1 ? 'account' : 'accounts'}{data.total > data.users.length ? `, showing ${data.users.length}` : ''}. Disabling logs the person out and blocks logging in; delete removes everything of theirs.</p>
        </div>
      )}
    </div>
  )
}

function Shares() {
  const [rows, setRows] = useState(null), [err, setErr] = useState('')
  useEffect(() => { api('/admin/shares').then(setRows).catch(x => setErr(x.message)) }, [])
  const revoke = async s => {
    if (!confirm('Turn off this share link? Anyone opening it will see "not found".')) return
    await api(`/admin/shares/${s.token}`, 'DELETE'); setRows(rs => rs.filter(r => r.token !== s.token))
  }
  if (err) return <p className="mt-6 text-rose-700">{err}</p>
  if (!rows) return <div className="mt-6 h-40 rounded-3xl skeleton" />
  if (rows.length === 0) return <div className="glass mt-6 rounded-3xl p-8 text-center text-mut">No results have been shared yet.</div>
  return (
    <ul className="mt-6 space-y-3">{rows.map(s => (
      <li key={s.token} className="glass flex flex-wrap items-center gap-4 rounded-2xl p-4">
        <div className="min-w-0 flex-1">
          <p className="line-clamp-2 font-medium">{s.text || '(no text)'}</p>
          <p className="mt-1 text-xs text-mut">{when(s.created)} · {s.owner} · opened {s.views} {s.views === 1 ? 'time' : 'times'} · <b className="text-ink">{s.answer}</b></p>
        </div>
        <a href={`/r/${s.token}`} target="_blank" rel="noopener noreferrer" className="rounded-lg px-2 py-1 text-sm font-semibold text-brand hover:bg-white">Open</a>
        <button onClick={() => revoke(s)} className="rounded-lg px-2 py-1 text-sm font-semibold text-rose-600 hover:bg-rose-50">Turn off</button>
      </li>
    ))}</ul>
  )
}

const TABS = [['overview', 'grid', 'Overview'], ['feedback', 'thumbDown', 'Feedback'], ['messages', 'news', 'Messages'],
  ['users', 'user', 'Users'], ['shares', 'share', 'Share links'], ['system', 'shield', 'System']]

export default function Admin() {
  const { user } = useAuth()
  const [tab, setTab] = useState('overview')
  if (!user.is_admin) return (
    <div className="glass mx-auto max-w-md rounded-3xl p-8 text-center">
      <h1 className="font-display text-2xl font-bold">Admins only</h1>
      <p className="mt-2 text-mut">This page is only for the people who run Verify AI.</p>
    </div>
  )
  return (
    <div>
      <Pill><Icon name="grid" className="h-3.5 w-3.5" /> Admin</Pill>
      <h1 className="mt-3 font-display text-3xl font-extrabold sm:text-4xl">Admin</h1>
      <p className="mt-1 text-mut">How the site is being used, and the answers people marked as wrong.</p>
      <div className="mt-6 flex max-w-full gap-1 overflow-x-auto rounded-2xl bg-white/70 p-1 ring-1 ring-line sm:inline-flex" role="tablist">
        {TABS.map(([t, icon, label]) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`flex shrink-0 items-center gap-1.5 rounded-xl px-4 py-2 text-sm font-semibold whitespace-nowrap transition ${tab === t ? 'bg-ink text-white shadow' : 'text-slate-600 hover:text-ink'}`}>
            <Icon name={icon} className="h-4 w-4" /> {label}</button>
        ))}
      </div>
      {{ overview: <Overview />, feedback: <FeedbackInbox />, messages: <Messages />, users: <Users />, shares: <Shares />, system: <SystemTab /> }[tab]}
    </div>
  )
}
