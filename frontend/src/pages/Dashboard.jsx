import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, when } from '../api'
import { useAuth } from '../auth.jsx'
import { AnswerChip, CountUp, Icon, Reveal, answerStyle } from '../ui.jsx'

// Breakdown by the answer users saw, counted over all saved checks by the server.
const VERDICTS = Object.entries(answerStyle).map(([tone, s]) => [tone, s.label, s.bar])

function greeting() {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening'
}

export default function Dashboard() {
  const { user } = useAuth()
  const [s, setS] = useState(null), [rows, setRows] = useState(null)
  useEffect(() => {
    api('/stats').then(setS).catch(() => setS({ total: 0, recent: [] }))
    api('/history').then(setRows).catch(() => setRows([]))
  }, [])
  const counts = Object.fromEntries(VERDICTS.map(([v]) => [v, s?.answers?.[v] ?? 0]))
  const withVerdict = VERDICTS.reduce((n, [v]) => n + counts[v], 0)
  const claims = (rows || []).reduce((n, r) => n + (r.claims?.length || 0), 0)
  const supportedClaims = (rows || []).reduce((n, r) => n + (r.claims || []).filter(c => c.label === 'SUPPORTS').length, 0)

  const tiles = [
    { label: 'Total checks', value: s?.total ?? 0, icon: 'shield', tint: 'from-sky-500 to-indigo-500' },
    { label: 'Claims analysed', value: claims, icon: 'split', tint: 'from-indigo-500 to-violet-500', note: rows && rows.length === 50 ? 'last 50 checks' : null },
    { label: 'Claims supported', value: supportedClaims, icon: 'check', tint: 'from-emerald-500 to-teal-500' },
    { label: 'Checks answered Real', value: counts.real, icon: 'book', tint: 'from-violet-500 to-fuchsia-500' },
  ]

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-semibold text-brand">{greeting()}</p>
          <h1 className="font-display text-3xl font-extrabold sm:text-4xl">Hello, {user.name.split(' ')[0]} 👋</h1>
          <p className="mt-1 text-mut">Here is your verification activity at a glance.</p>
        </div>
        <Link to="/verify" className="btn-primary"><Icon name="sparkles" className="h-4 w-4" /> Verify new text</Link>
      </div>

      <div className="mt-8 grid grid-cols-2 gap-4 lg:grid-cols-4">
        {tiles.map((t, i) => (
          <Reveal key={t.label} delay={i * 60}>
            <div className="glass group h-full rounded-2xl p-5 transition hover:-translate-y-1 hover:shadow-xl">
              <span className={`grid h-10 w-10 place-items-center rounded-xl bg-gradient-to-br ${t.tint} text-white shadow-md transition group-hover:scale-110`}>
                <Icon name={t.icon} className="h-5 w-5" />
              </span>
              <div className="mt-4 font-display text-3xl font-extrabold tabular-nums">
                {s && rows ? <CountUp to={t.value} /> : <span className="inline-block h-8 w-12 rounded-lg skeleton" />}
              </div>
              <div className="text-sm text-mut">{t.label}{t.note && <span className="block text-xs">({t.note})</span>}</div>
            </div>
          </Reveal>
        ))}
      </div>

      <Reveal className="glass mt-6 rounded-2xl p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-display text-lg font-bold">Verdict breakdown</h2>
          <span className="text-sm text-mut">{withVerdict} {withVerdict === 1 ? 'check' : 'checks'}</span>
        </div>
        <div className="mt-4 flex h-3 overflow-hidden rounded-full bg-slate-100">
          {withVerdict > 0 && VERDICTS.map(([v, label, c]) => counts[v] > 0 && (
            <span key={v} className={`${c} h-full transition-all duration-700 first:rounded-l-full last:rounded-r-full`}
              style={{ width: `${(counts[v] / withVerdict) * 100}%` }} title={`${label}: ${counts[v]}`} />
          ))}
        </div>
        <div className="mt-4 flex flex-wrap gap-x-6 gap-y-2 text-sm">
          {VERDICTS.map(([v, label, c]) => (
            <span key={v} className="flex items-center gap-2"><span className={`h-2.5 w-2.5 rounded-full ${c}`} />{label}<b className="tabular-nums">{counts[v]}</b></span>
          ))}
        </div>
      </Reveal>

      <Reveal className="mt-10">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="font-display text-xl font-bold">Recent checks</h2>
          {s?.recent.length > 0 && <Link to="/history" className="flex items-center gap-1 text-sm font-semibold text-brand hover:underline">See all <Icon name="arrow" className="h-4 w-4" /></Link>}
        </div>
        {!s ? (
          <div className="space-y-3">{[0, 1, 2].map(i => <div key={i} className="h-16 rounded-2xl skeleton" />)}</div>
        ) : s.recent.length === 0 ? (
          <div className="glass rounded-2xl p-10 text-center">
            <span className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-indigo-50 text-brand"><Icon name="search" /></span>
            <p className="mt-3 font-semibold">No checks yet</p>
            <p className="text-sm text-mut">Run your first check to see it here.</p>
            <Link to="/verify" className="btn-primary mt-5">Verify text</Link>
          </div>
        ) : (
          <div className="space-y-3">
            {s.recent.map(c => (
              <Link key={c.id} to={`/check/${c.id}`}
                className="glass flex items-center gap-4 rounded-2xl p-4 transition hover:-translate-y-0.5 hover:shadow-lg">
                <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-indigo-50 text-brand"><Icon name="news" className="h-5 w-5" /></span>
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium">{c.text}</div>
                  <div className="text-xs text-mut">{when(c.created)}{c.claims ? ` · ${c.claims.length} ${c.claims.length === 1 ? 'claim' : 'claims'}` : ''}</div>
                </div>
                <AnswerChip answer={c.answer} tone={c.answer_tone} />
              </Link>
            ))}
          </div>
        )}
      </Reveal>
    </div>
  )
}
