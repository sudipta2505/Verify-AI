import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { api, when } from '../api'
import Result from '../Result.jsx'
import { AnswerChip, Icon } from '../ui.jsx'

const KIND = { text: ['split', 'Text'], url: ['link', 'News link'], image: ['image', 'Image'] }

export default function CheckPage() {
  const { id } = useParams()
  const nav = useNavigate()
  const location = useLocation()
  const [c, setC] = useState(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  useEffect(() => {
    setC(null); setErr('')
    api(`/history/${id}`).then(setC).catch(x => setErr(x.status === 404 ? 'This check was not found. It may have been deleted.' : x.message))
  }, [id])

  const recheck = async () => {
    setBusy(true); setErr('')
    try { const fresh = await api(`/history/${id}/recheck`, 'POST'); nav(`/check/${fresh.id}`, { state: { rechecked: c.answer } }) }
    catch (x) { setErr(x.message) }
    setBusy(false)
  }
  const del = async () => {
    if (!confirm('Delete this check?')) return
    await api(`/history/${id}`, 'DELETE'); nav('/history')
  }
  const previous = location.state?.rechecked

  if (err && !c) return (
    <div className="glass mx-auto max-w-md rounded-3xl p-8 text-center">
      <p>{err}</p><Link to="/history" className="btn-primary mt-5">Back to history</Link>
    </div>
  )
  if (!c) return <div className="space-y-4"><div className="h-10 w-2/3 rounded-xl skeleton" /><div className="h-64 rounded-3xl skeleton" /></div>
  const [icon, kind] = KIND[c.input_type] || KIND.text
  return (
    <div>
      <div className="no-print flex flex-wrap items-center gap-2">
        <Link to="/history" className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-sm font-semibold text-brand hover:bg-white">
          <Icon name="arrow" className="h-4 w-4 rotate-180" /> History</Link>
        <div className="ml-auto flex flex-wrap gap-2">
          <button onClick={recheck} disabled={busy} className="btn-ghost !px-4 !py-2 text-sm">
            {busy ? <><span className="h-4 w-4 animate-spin rounded-full border-2 border-indigo-200 border-t-brand" /> Checking again…</>
              : <><Icon name="history" className="h-4 w-4" /> Check again</>}</button>
          <button onClick={() => window.print()} className="btn-ghost !px-4 !py-2 text-sm"><Icon name="copy" className="h-4 w-4" /> Download PDF</button>
          <button onClick={del} aria-label="Delete check" className="grid h-10 w-10 place-items-center rounded-xl text-slate-400 hover:bg-rose-50 hover:text-rose-600">
            <Icon name="trash" className="h-4 w-4" /></button>
        </div>
      </div>

      <div className="print-only mb-4 text-sm text-slate-500">Verify AI · evidence-based claim verification · {window.location.origin}</div>
      <div className="mt-4 flex flex-wrap items-center gap-2 text-sm text-mut">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-white/80 px-2.5 py-1 font-semibold text-slate-600 ring-1 ring-line"><Icon name={icon} className="h-3.5 w-3.5" /> {kind}</span>
        <span>Checked {when(c.created)}</span>
        <AnswerChip answer={c.answer} tone={c.answer_tone} />
      </div>
      <h1 className="mt-3 font-display text-2xl leading-snug font-extrabold break-words sm:text-3xl">{c.text}</h1>
      {c.link && <a href={c.link} target="_blank" rel="noopener noreferrer nofollow" className="mt-1 inline-block text-sm break-all text-brand underline">{c.link}</a>}
      {previous && previous !== c.answer && <p className="no-print mt-3 rounded-xl bg-indigo-50 px-3 py-2 text-sm text-indigo-800 ring-1 ring-indigo-100">
        The answer changed since the last check: it was <b>{previous}</b>, now <b>{c.answer}</b>.</p>}
      {previous && previous === c.answer && <p className="no-print mt-3 rounded-xl bg-emerald-50 px-3 py-2 text-sm text-emerald-800 ring-1 ring-emerald-100">
        Checked again: the answer is still <b>{c.answer}</b>.</p>}
      {err && <p role="alert" className="no-print mt-3 rounded-xl bg-rose-50 px-3 py-2 text-sm text-rose-700 ring-1 ring-rose-200">{err}</p>}
      <div className="mt-6"><Result r={c} /></div>
    </div>
  )
}
