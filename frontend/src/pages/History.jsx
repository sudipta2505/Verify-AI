import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, when } from '../api'
import Result from '../Result.jsx'
import { AnswerChip, Icon, answerStyle } from '../ui.jsx'

const FILTERS = [['All', 'All'], ...Object.entries(answerStyle).map(([tone, s]) => [tone, s.label])]

export default function History() {
  const [params, setParams] = useSearchParams()
  const [rows, setRows] = useState(null)
  const [q, setQ] = useState(''), [filter, setFilter] = useState('All')
  const open = Number(params.get('open')) || null
  const setOpen = id => setParams(id ? { open: String(id) } : {}, { replace: true })

  const [more, setMore] = useState(false), [loading, setLoading] = useState(false)
  useEffect(() => { api('/history').then(r => { setRows(r); setMore(r.length === 50) }).catch(() => setRows([])) }, [])
  const loadMore = async () => {
    setLoading(true)
    try { const next = await api(`/history?offset=${rows.length}&limit=50`); setRows([...rows, ...next]); setMore(next.length === 50) }
    finally { setLoading(false) }
  }
  useEffect(() => {
    if (open && rows) document.getElementById(`check-${open}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [open, rows])

  const del = async id => {
    if (!confirm('Delete this check?')) return
    await api('/history/' + id, 'DELETE'); setRows(rows.filter(r => r.id !== id))
    if (open === id) setOpen(null)
  }
  const shown = useMemo(() => (rows || []).filter(r =>
    (filter === 'All' || r.answer_tone === filter) &&
    (!q.trim() || (r.text || '').toLowerCase().includes(q.trim().toLowerCase()))), [rows, q, filter])

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-display text-3xl font-extrabold sm:text-4xl">History</h1>
          <p className="mt-1 text-mut">Your saved checks{rows ? ` · ${rows.length}${more ? '+' : ''} shown` : ''}.</p>
        </div>
        <Link to="/verify" className="btn-primary"><Icon name="sparkles" className="h-4 w-4" /> New check</Link>
      </div>

      <div className="glass mt-6 flex flex-wrap items-center gap-3 rounded-2xl p-3">
        <label className="relative min-w-56 flex-1">
          <Icon name="search" className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input className="field !py-2.5 pl-9" placeholder="Search your checks…" value={q} onChange={e => setQ(e.target.value)} aria-label="Search checks" />
        </label>
        <div className="flex flex-wrap gap-1.5">
          {FILTERS.map(([f, label]) => (
            <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f}
              className={`rounded-full px-3 py-1.5 text-xs font-semibold transition ${filter === f ? 'bg-ink text-white' : 'bg-white/80 text-slate-600 ring-1 ring-line hover:text-ink'}`}>
              {label}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-5 space-y-3">
        {!rows ? [0, 1, 2, 3].map(i => <div key={i} className="h-[72px] rounded-2xl skeleton" />)
          : rows.length === 0 ? (
            <div className="glass rounded-2xl p-10 text-center">
              <span className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-indigo-50 text-brand"><Icon name="history" /></span>
              <p className="mt-3 font-semibold">Nothing here yet</p>
              <p className="text-sm text-mut">Checks you run will be saved here.</p>
            </div>
          ) : shown.length === 0 ? (
            <p className="glass rounded-2xl p-6 text-center text-sm text-mut">No checks match your search.</p>
          ) : shown.map(c => (
            <div key={c.id} id={`check-${c.id}`} className={`glass scroll-mt-28 rounded-2xl transition ${open === c.id ? 'ring-2 ring-indigo-200' : 'hover:shadow-lg'}`}>
              <div className="flex items-center gap-3 p-4">
                <button onClick={() => setOpen(open === c.id ? null : c.id)} aria-expanded={open === c.id}
                  className="flex min-w-0 flex-1 items-center gap-3 text-left">
                  <span className={`grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-indigo-50 text-brand transition ${open === c.id ? 'rotate-180' : ''}`}>
                    <Icon name="chevron" className="h-4 w-4" />
                  </span>
                  <span className="min-w-0">
                    <span className="block truncate font-medium">{c.text}</span>
                    <span className="block text-xs text-mut">{when(c.created)}{c.claims ? ` · ${c.claims.length} ${c.claims.length === 1 ? 'claim' : 'claims'}` : ''}</span>
                  </span>
                </button>
                <span className="hidden sm:inline-flex"><AnswerChip answer={c.answer} tone={c.answer_tone} /></span>
                <Link to={`/check/${c.id}`} aria-label="Open this check on its own page"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-xl text-slate-400 transition hover:bg-indigo-50 hover:text-brand">
                  <Icon name="link" className="h-4 w-4" />
                </Link>
                <button onClick={() => del(c.id)} aria-label="Delete check"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-xl text-slate-400 transition hover:bg-rose-50 hover:text-rose-600">
                  <Icon name="trash" className="h-4 w-4" />
                </button>
              </div>
              {open === c.id && <div className="border-t border-white/80 px-4 pb-5"><Result r={c} /></div>}
            </div>
          ))}
      </div>
      {more && !q.trim() && filter === 'All' && (
        <div className="mt-5 text-center">
          <button onClick={loadMore} disabled={loading} className="btn-ghost">{loading ? 'Loading…' : 'Show older checks'}</button>
        </div>
      )}
    </div>
  )
}
