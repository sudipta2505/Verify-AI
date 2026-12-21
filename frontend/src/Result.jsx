import { useState } from 'react'
import { pct, tone } from './api'
import { Icon, LabelBadge, styleFor, verdictStyle } from './ui.jsx'
import ResultActions from './Actions.jsx'

// "4 of 5 claims supported" from the API, or from the labels for older stored results.
const verdictSummary = r => {
  if (r.verdict_summary) return r.verdict_summary
  const claims = r.claims || []
  if (!claims.length) return null
  const supported = claims.filter(c => c.label === 'SUPPORTS').length
  return `${supported} of ${claims.length} claim${claims.length === 1 ? '' : 's'} supported`
}

// Plain-English answer; older stored results have no `plain`, so fall back to the verdict.
const plainAnswer = (r, v) => r.plain || {
  answer: v.plain, summary: 'Evidence-based verdict across the extracted claims.', breakdown: verdictSummary(r),
}

const FALLBACK_WHY = {
  SUPPORTS: 'A trusted source confirms this.',
  REFUTES: 'A trusted source says something different.',
  CONFLICTING: 'Trusted sources disagree about this, so treat it with caution.',
  UNCONFIRMED: 'We found no credible reports that this happened.',
}
const explanationOf = c => c.explanation || {
  result: c.label === 'SUPPORTS' ? 'true' : c.label === 'REFUTES' ? 'false' : 'unclear',
  why: FALLBACK_WHY[c.label] || "We couldn't find a trusted source that confirms or denies this.",
}
const REASON_STYLE = {
  false: { icon: 'close', badge: 'False', cls: 'bg-rose-500', ring: 'ring-rose-100', text: 'text-rose-700' },
  true: { icon: 'check', badge: 'True', cls: 'bg-emerald-500', ring: 'ring-emerald-100', text: 'text-emerald-700' },
  unclear: { icon: 'search', badge: 'Unclear', cls: 'bg-amber-400', ring: 'ring-amber-100', text: 'text-amber-700' },
}
const ORDER = { false: 0, true: 1, unclear: 2 }

function WhyList({ claims }) {
  const items = claims
    .map((claim, index) => ({ claim, index, e: explanationOf(claim) }))
    .sort((a, b) => ORDER[a.e.result] - ORDER[b.e.result] || a.index - b.index)
  return (
    <div className="glass animate-fade-up rounded-3xl p-5 sm:p-6">
      <h3 className="font-display text-xl font-bold">Why?</h3>
      <p className="mt-0.5 text-sm text-mut">Each statement in your text, checked against trusted sources.</p>
      <ul className="mt-4 space-y-3">
        {items.map(({ claim, index, e }) => {
          const st = REASON_STYLE[e.result] || REASON_STYLE.unclear
          return (
            <li key={index} className={`rounded-2xl bg-white/85 p-4 ring-1 ${st.ring}`}>
              <div className="flex items-start gap-3">
                <span className={`mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full text-white ${st.cls}`}>
                  <Icon name={st.icon} className="h-4 w-4" strokeWidth={3} />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-[15px] leading-6 text-slate-600">
                    <b className={`mr-1.5 ${st.text}`}>{st.badge}:</b>&ldquo;{claim.claim}&rdquo;
                  </p>
                  <p className="mt-1.5 font-semibold leading-6 text-ink">{e.why}</p>
                  {e.quote && (
                    <blockquote className="mt-2 border-l-4 border-slate-200 pl-3 text-sm leading-6 text-slate-600 italic">
                      &ldquo;{e.quote}&rdquo;
                      {e.url && <a className="ml-1.5 inline-flex items-center gap-1 font-semibold text-brand not-italic hover:underline"
                        href={e.url} target="_blank" rel="noopener noreferrer">{e.source} <Icon name="link" className="h-3.5 w-3.5" /></a>}
                    </blockquote>
                  )}
                </div>
              </div>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

const RING = [
  ['SUPPORTS', '#ffffff'], ['REFUTES', '#f43f5e'], ['CONFLICTING', '#fb923c'],
  ['UNCONFIRMED', '#8b5cf6'], ['NOT ENOUGH INFO', '#fbbf24'],
]

function ClaimRing({ claims }) {
  const total = claims.length || 1
  const r = 42, c = 2 * Math.PI * r
  let offset = 0
  const supported = claims.filter(x => x.label === 'SUPPORTS').length
  return (
    <div className="relative h-32 w-32 shrink-0">
      <svg viewBox="0 0 100 100" className="h-full w-full -rotate-90">
        <circle cx="50" cy="50" r={r} fill="none" stroke="rgb(255 255 255 / .25)" strokeWidth="10" />
        {RING.map(([label, color]) => {
          const n = claims.filter(x => (label === 'NOT ENOUGH INFO' ? !RING.slice(0, 4).some(([l]) => l === x.label) : x.label === label)).length
          if (!n) return null
          const len = (n / total) * c
          const seg = <circle key={label} cx="50" cy="50" r={r} fill="none" stroke={color} strokeWidth="10"
            strokeDasharray={`${len} ${c - len}`} strokeDashoffset={-offset} className="transition-all duration-700" />
          offset += len
          return seg
        })}
      </svg>
      <div className="absolute inset-0 grid place-items-center text-center">
        <div><div className="font-display text-3xl font-extrabold">{supported}<span className="text-lg text-white/70">/{claims.length}</span></div>
          <div className="text-[11px] font-medium tracking-wide text-white/80 uppercase">supported</div></div>
      </div>
    </div>
  )
}

function ScoreBar({ label, value, color }) {
  return (
    <div className="flex items-center gap-2 text-[11px] text-mut">
      <span className="w-20 shrink-0">{label}</span>
      <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100">
        <span className={`block h-full rounded-full ${color}`} style={{ width: `${Math.round(value * 100)}%` }} />
      </span>
      <span className="w-9 text-right tabular-nums">{Math.round(value * 100)}%</span>
    </div>
  )
}

function Evidence({ item }) {
  const news = item.source.startsWith('GDELT:')
  return (
    <div className="rounded-2xl border border-line bg-white/90 p-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-lg ${news ? 'bg-sky-50 text-sky-600' : 'bg-indigo-50 text-brand'}`}>
            <Icon name={news ? 'news' : 'book'} className="h-4 w-4" />
          </span>
          <b className="truncate">{item.source}</b>
        </div>
        <LabelBadge label={item.stance} />
      </div>
      <p className="mt-2.5 leading-6 whitespace-pre-wrap text-slate-700">{item.snippet}</p>
      {item.note && <p className="mt-2 flex items-center gap-1.5 rounded-lg bg-rose-50 px-2.5 py-1.5 text-xs font-medium text-rose-700">
        <Icon name="alert" className="h-3.5 w-3.5 shrink-0" />{item.note}</p>}
      {item.scores && (
        <div className="mt-3 space-y-1">
          <ScoreBar label="Entailment" value={item.scores.entailment} color="bg-emerald-500" />
          <ScoreBar label="Contradiction" value={item.scores.contradiction} color="bg-rose-500" />
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <a className="inline-flex items-center gap-1 font-semibold text-brand hover:underline" href={item.url} target="_blank" rel="noopener noreferrer">
          Open source <Icon name="link" className="h-3.5 w-3.5" />
        </a>
        {news && <span className="text-xs text-mut">via <a className="underline" href="https://www.gdeltproject.org/" target="_blank" rel="noopener noreferrer">GDELT Project</a></span>}
      </div>
    </div>
  )
}

function ClaimCard({ claim, index }) {
  const undecided = ['NOT ENOUGH INFO', 'UNCONFIRMED'].includes(claim.label)
  const [open, setOpen] = useState(undecided)
  const s = styleFor(claim.label)
  const note = claim.evidence_status === 'none' ? 'No evidence could be retrieved (source error or no match).'
    : claim.label === 'UNCONFIRMED' ? 'No credible event reports found; retrieved passages are shown below.'
    : claim.label === 'NOT ENOUGH INFO' ? 'Evidence was found, but none of it was strong enough to decide.'
    : claim.label === 'CONFLICTING' ? 'Sources disagree: some passages support this claim and others contradict it.'
    : null
  return (
    <article className="animate-fade-up overflow-hidden rounded-2xl border border-white bg-white/75 shadow-sm backdrop-blur transition hover:shadow-lg"
      style={{ animationDelay: `${index * 80}ms` }}>
      <div className="flex">
        <span className={`w-1.5 shrink-0 ${s.dot}`} />
        <div className="min-w-0 flex-1 p-4 sm:p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <p className="min-w-0 flex-1 font-medium leading-7">
              <span className="mr-2 inline-grid h-6 w-6 place-items-center rounded-md bg-slate-100 text-xs font-bold text-mut">{index + 1}</span>
              {claim.claim}
            </p>
            <LabelBadge label={claim.label} />
          </div>
          <div className="mt-2 space-y-1 text-xs text-mut">
            {note ? <p>{note}</p> : (
              <div className="flex max-w-xs items-center gap-2">
                <span>Confidence</span>
                <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100">
                  <span className={`block h-full rounded-full ${s.dot}`} style={{ width: pct(claim.confidence) }} />
                </span>
                <b className="tabular-nums text-ink">{pct(claim.confidence)}</b>
              </div>
            )}
            {claim.reason && <p>{claim.reason}</p>}
          </div>
          <button onClick={() => setOpen(!open)} aria-expanded={open}
            className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-slate-50 px-3 py-1.5 text-sm font-semibold text-slate-700 ring-1 ring-line transition hover:text-brand">
            Evidence ({claim.evidence.length}) <Icon name="chevron" className={`h-4 w-4 transition ${open ? 'rotate-180' : ''}`} />
          </button>
          <div className={`grid transition-all duration-300 ${open ? 'mt-3 grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0'}`}>
            <div className="overflow-hidden">
              {claim.evidence.length ? (
                <div className="space-y-2.5">{claim.evidence.map((item, i) => <Evidence key={`${item.url}-${i}`} item={item} />)}</div>
              ) : (
                <p className="rounded-xl bg-slate-50 p-3 text-sm text-mut">
                  {claim.evidence_status === 'none' ? 'No evidence could be retrieved (source error or no match).' : 'No supporting or contradicting evidence found.'}
                </p>
              )}
            </div>
          </div>
        </div>
      </div>
    </article>
  )
}

const SIGNAL_STYLE = {
  bad: ['alert', 'bg-rose-50 text-rose-800 ring-rose-200'],
  warn: ['alert', 'bg-amber-50 text-amber-900 ring-amber-200'],
  good: ['check', 'bg-emerald-50 text-emerald-800 ring-emerald-200'],
}

const longDate = iso => {
  const d = new Date(iso + 'T00:00:00')
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString([], { dateStyle: 'medium' })
}

function ImageTextCard({ s }) {
  return (
    <div className="glass animate-fade-up rounded-3xl p-5 sm:p-6">
      <div className="flex items-center gap-2 text-xs font-semibold tracking-wide text-mut uppercase">
        <Icon name="image" className="h-4 w-4" /> Text we read from the image
      </div>
      <p className="mt-3 max-h-48 overflow-auto rounded-2xl bg-white/70 p-4 text-[15px] leading-7 whitespace-pre-line text-slate-700 ring-1 ring-line">{s.text}</p>
      <p className="mt-3 flex items-start gap-2 text-xs text-mut"><Icon name="alert" className="mt-0.5 h-3.5 w-3.5 shrink-0" />{s.note} If a word was misread, paste the corrected text in the Text tab.</p>
    </div>
  )
}

function SourceCard({ s }) {
  const meta = [s.site, s.site && s.site !== s.domain ? s.domain : null, s.published ? `Published ${longDate(s.published)}` : null]
    .filter(Boolean)
  return (
    <div className="glass animate-fade-up rounded-3xl p-5 sm:p-6">
      <div className="flex items-center gap-2 text-xs font-semibold tracking-wide text-mut uppercase">
        <Icon name="news" className="h-4 w-4" /> Article we checked
      </div>
      <h3 className="mt-2 font-display text-xl leading-snug font-bold break-words">{s.title || s.domain}</h3>
      {meta.length > 0 && <p className="mt-1 text-sm text-mut">{meta.join(' · ')}</p>}
      <a href={s.final_url || s.url} target="_blank" rel="noopener noreferrer nofollow"
        className="mt-2 inline-flex items-center gap-1 text-sm font-semibold text-brand underline">
        Open the article <Icon name="link" className="h-3.5 w-3.5" />
      </a>
      {s.signals?.length > 0 && (
        <ul className="mt-4 space-y-2">
          {s.signals.map((sig, i) => {
            const [icon, cls] = SIGNAL_STYLE[sig.tone] || SIGNAL_STYLE.warn
            return (
              <li key={i} className={`flex items-start gap-2.5 rounded-xl px-3 py-2.5 text-sm ring-1 ${cls}`}>
                <Icon name={icon} className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{sig.text}</span>
              </li>
            )
          })}
        </ul>
      )}
      {s.cross_check?.reporting?.length > 0 && (
        <div className="mt-4">
          <p className="text-xs font-semibold tracking-wide text-mut uppercase">Other trusted outlets reporting this</p>
          <ul className="mt-2 space-y-1.5">
            {s.cross_check.reporting.slice(0, 5).map((o, i) => (
              <li key={i} className="text-sm">
                <a href={o.url} target="_blank" rel="noopener noreferrer nofollow" className="font-semibold text-brand underline">{o.name}</a>
                <span className="text-mut">: {o.title}</span>
                {o.quote && <p className="mt-1 border-l-2 border-line pl-3 text-mut">&ldquo;{o.quote}&rdquo;</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {s.headline?.result === 'contradicts' && s.headline.quote && (
        <p className="mt-3 border-l-2 border-line pl-3 text-sm text-mut">The article itself says: &ldquo;{s.headline.quote}&rdquo;</p>
      )}
    </div>
  )
}

const FACT_CHECK_VERDICT = {
  false: ['Found false', 'bg-rose-50 text-rose-700 ring-rose-200'],
  true: ['Found true', 'bg-emerald-50 text-emerald-700 ring-emerald-200'],
  unclear: ['Checked', 'bg-amber-50 text-amber-700 ring-amber-200'],
}

function FactChecks({ items }) {
  return (
    <div className="glass animate-fade-up rounded-3xl p-5 sm:p-6">
      <div className="flex items-center gap-2 text-xs font-semibold tracking-wide text-mut uppercase">
        <Icon name="shield" className="h-4 w-4" /> Fact-checkers on this claim
      </div>
      <ul className="mt-3 space-y-2.5">
        {items.slice(0, 4).map((f, i) => {
          const [label, cls] = FACT_CHECK_VERDICT[f.verdict] || FACT_CHECK_VERDICT.unclear
          return (
            <li key={i} className="flex flex-wrap items-start gap-2 text-sm">
              <span className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-bold ring-1 ${cls}`}>{label}</span>
              <span className="min-w-0 flex-1">
                <a href={f.url} target="_blank" rel="noopener noreferrer nofollow" className="font-semibold text-brand underline">
                  {f.name.replace(' Fact Check', '')}
                </a>
                <span className="text-mut">: {f.title}</span>
                {f.published && <span className="text-mut"> · {longDate(f.published)}</span>}
              </span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

const FILTERS = [
  ['All', () => true],
  ['Supported', c => c.label === 'SUPPORTS'],
  ['Refuted', c => c.label === 'REFUTES'],
  ['Undecided', c => !['SUPPORTS', 'REFUTES'].includes(c.label)],
]

export default function Result({ r }) {
  const [filter, setFilter] = useState('All')
  const wordCount = (r.text || '').trim().split(/\s+/).filter(Boolean).length
  const risk = wordCount >= 60 ? (r.style_risk ?? r.probability) : null
  const hasStyleRisk = Number.isFinite(risk)
  const pin = hasStyleRisk ? Math.min(98, Math.max(2, risk * 100)) : 0
  const claims = r.claims || []
  const v = verdictStyle[r.overall_verdict] || verdictStyle['Not enough evidence']
  const shown = claims.filter(FILTERS.find(([n]) => n === filter)[1])
  const plain = plainAnswer(r, v)

  return (
    <section className="mt-8 space-y-5">
      {r.source?.type === 'url' && <SourceCard s={r.source} />}
      {r.source?.type === 'image' && <ImageTextCard s={r.source} />}
      {r.overall_verdict && (
        <>
          <div className={`relative animate-fade-up overflow-hidden rounded-3xl bg-gradient-to-br ${v.cls} p-6 text-white shadow-xl sm:p-8`}>
            <div className="absolute -top-12 -right-12 h-48 w-48 rounded-full bg-white/10" />
            <div className="relative flex flex-wrap items-center gap-6">
              <ClaimRing claims={claims} />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 text-sm font-semibold text-white/85"><Icon name={v.icon} className="h-4 w-4" /> Our answer</div>
                <h2 className="mt-1 font-display text-4xl font-extrabold tracking-tight sm:text-5xl">{plain.answer}</h2>
                <p className="mt-2 text-lg font-semibold text-white">{plain.summary}</p>
                {plain.breakdown && <p className="mt-1 font-medium text-white/85">{plain.breakdown}</p>}
              </div>
            </div>
          </div>

          {r.fact_checks?.length > 0 && <FactChecks items={r.fact_checks} />}

          {claims.length > 0 && <WhyList claims={claims} />}

          <div className="pt-2">
            <h3 className="font-display text-lg font-bold">Full evidence</h3>
            <p className="text-sm text-mut">The source passages and model scores behind each answer, for anyone who wants the details.</p>
          </div>

          {claims.length > 1 && (
            <div className="flex flex-wrap gap-2" role="tablist" aria-label="Filter claims">
              {FILTERS.map(([name, fn]) => {
                const n = claims.filter(fn).length
                return (
                  <button key={name} role="tab" aria-selected={filter === name} onClick={() => setFilter(name)}
                    className={`rounded-full px-3.5 py-1.5 text-sm font-semibold transition ${filter === name ? 'bg-ink text-white shadow' : 'bg-white/80 text-slate-600 ring-1 ring-line hover:text-ink'}`}>
                    {name} <span className={filter === name ? 'text-white/70' : 'text-mut'}>{n}</span>
                  </button>
                )
              })}
            </div>
          )}

          <div className="space-y-3">
            {shown.map((claim, i) => <ClaimCard key={`${claim.claim}-${filter}-${i}`} claim={claim} index={claims.indexOf(claim)} />)}
            {shown.length === 0 && <p className="glass rounded-2xl p-6 text-center text-sm text-mut">No claims in this group.</p>}
          </div>
        </>
      )}

      {hasStyleRisk && (
        <details className="glass rounded-2xl p-5">
          <summary className="cursor-pointer text-sm font-semibold">
            Writing-style classifier details (experimental, not a factual verdict)
          </summary>
          <p className="mt-3 mb-4 text-sm text-mut">
            <span className={`font-semibold ${tone(risk)}`}>{r.verdict}</span>
            {' '}— writing-style risk {pct(risk)}. Experimental, not a factual verdict.
          </p>
          <div className="relative mt-5 mb-1 h-2.5 rounded-full"
            style={{ background: 'linear-gradient(90deg,#10b981,#fbbf24 50%,#f43f5e)' }}>
            <i className="absolute -top-1 h-5 w-1 -translate-x-0.5 rounded bg-ink" style={{ left: pin + '%' }} />
          </div>
          <div className="flex justify-between text-sm text-mut"><span>Low</span><span>Medium</span><span>High</span></div>
          <div className="my-5 rounded-2xl border border-line bg-white p-5 text-[15px] leading-8 break-words whitespace-pre-wrap">
            {(r.segments || []).map((s, i) => (
              <span key={i} title={s.s != null ? pct(s.s) + ' writing-style risk' : undefined}
                className={s.s >= 0.7 ? 'border-b-2 border-bad' : ''}
                style={s.s >= 0.5 ? { background: `rgba(255,225,77,${(0.25 + (s.s - 0.5) * 1.5).toFixed(2)})` } : undefined}>{s.t}</span>
            ))}
          </div>
          {r.fact_checks?.length > 0 && (
            <div className="mt-5">
              <h3 className="font-display text-lg font-bold">Related published fact-checks</h3>
              {r.fact_checks.map((c, i) => (
                <div key={i} className="border-t border-line py-2.5"><b>{c.publisher}:</b> {c.rating}
                  <div className="text-sm text-mut">{c.claim}</div>
                  <a className="font-semibold text-brand underline" href={c.url} target="_blank" rel="noopener noreferrer">Read the fact-check</a>
                </div>
              ))}
            </div>
          )}
        </details>
      )}
      {r.overall_verdict && <div className="no-print"><ResultActions key={r.id ?? r.result_key} r={r} /></div>}
      <p className="flex items-center gap-2 text-sm text-mut">
        <Icon name="alert" className="h-4 w-4 shrink-0" />
        Verify AI checks claims automatically and can make mistakes. For important decisions, open the sources above.
      </p>
    </section>
  )
}
