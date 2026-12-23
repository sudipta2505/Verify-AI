import { useState } from 'react'
import { api } from './api'
import { Icon } from './ui.jsx'

// Which result the server should rate or share: a saved check, or a guest's recent check.
const target = r => (r.id != null ? { check_id: r.id } : { result_key: r.result_key })

function Feedback({ r }) {
  const [vote, setVote] = useState(null)
  const [comment, setComment] = useState('')
  const [state, setState] = useState('idle')  // idle | sending | sent | error
  const [error, setError] = useState('')

  const send = async (v, note = '') => {
    setVote(v); setState('sending'); setError('')
    try {
      await api('/feedback', 'POST', { ...target(r), vote: v, comment: note || undefined })
      setState('sent')
    } catch (e) {
      setState('error'); setError(e.message)
    }
  }

  const button = (v, icon, label) => (
    <button type="button" onClick={() => (v === 'up' ? send('up') : (setVote('down'), setState('idle')))}
      aria-pressed={vote === v} disabled={state === 'sending'}
      className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-sm font-semibold ring-1 transition ${
        vote === v ? (v === 'up' ? 'bg-emerald-500 text-white ring-emerald-500' : 'bg-rose-500 text-white ring-rose-500')
          : 'bg-white text-slate-700 ring-line hover:ring-slate-300'}`}>
      <Icon name={icon} className="h-4 w-4" /> {label}
    </button>
  )

  return (
    <div className="min-w-0 flex-1">
      <div className="text-sm font-semibold">Was this answer right?</div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {button('up', 'thumbUp', 'Yes')}
        {button('down', 'thumbDown', 'No')}
        {state === 'sent' && <span className="text-sm text-emerald-700">Thanks! This helps us improve.</span>}
        {state === 'error' && <span className="text-sm text-rose-600">{error}</span>}
      </div>
      {vote === 'down' && state !== 'sent' && (
        <form className="mt-3" onSubmit={e => { e.preventDefault(); send('down', comment.trim()) }}>
          <label htmlFor="fb-note" className="text-sm text-mut">What was wrong? (optional)</label>
          <textarea id="fb-note" rows={2} maxLength={500} value={comment} onChange={e => setComment(e.target.value)}
            placeholder="For example: this is true, see the official website."
            className="mt-1 w-full rounded-xl border border-line bg-white p-3 text-sm outline-none focus:ring-2 focus:ring-brand/40" />
          <button type="submit" disabled={state === 'sending'} className="btn-primary mt-2 !py-2 text-sm">
            {state === 'sending' ? 'Sending…' : 'Send feedback'}
          </button>
        </form>
      )}
    </div>
  )
}

function Share({ r }) {
  const [link, setLink] = useState('')
  const [state, setState] = useState('idle')  // idle | working | copied | ready | error
  const [error, setError] = useState('')

  const share = async () => {
    setState('working'); setError('')
    try {
      const { path } = link ? { path: null } : await api('/share', 'POST', target(r))
      const url = link || window.location.origin + path
      setLink(url)
      const text = `${r.answer || 'Verify AI result'}: checked by Verify AI`
      if (navigator.share) {
        try { await navigator.share({ title: 'Verify AI', text, url }); setState('ready'); return } catch { /* closed: show the link */ }
      }
      try { await navigator.clipboard.writeText(url); setState('copied') } catch { setState('ready') }
    } catch (e) {
      setState('error'); setError(e.message)
    }
  }

  const whatsapp = link && `https://wa.me/?text=${encodeURIComponent(`${r.answer || 'Verify AI result'}: ${link}`)}`
  return (
    <div className="min-w-0 flex-1">
      <div className="text-sm font-semibold">Share this result</div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button type="button" onClick={share} disabled={state === 'working'}
          className="inline-flex items-center gap-1.5 rounded-xl bg-ink px-3 py-2 text-sm font-semibold text-white transition hover:opacity-90">
          <Icon name="share" className="h-4 w-4" /> {state === 'working' ? 'Creating link…' : link ? 'Share again' : 'Get share link'}
        </button>
        {whatsapp && (
          <a href={whatsapp} target="_blank" rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 px-3 py-2 text-sm font-semibold text-white hover:bg-emerald-600">
            WhatsApp
          </a>
        )}
        {state === 'copied' && <span className="text-sm text-emerald-700">Link copied.</span>}
        {state === 'error' && <span className="text-sm text-rose-600">{error}</span>}
      </div>
      {link && (
        <div className="mt-2 flex items-center gap-2">
          <input readOnly value={link} onFocus={e => e.target.select()} aria-label="Share link"
            className="min-w-0 flex-1 rounded-lg border border-line bg-white px-3 py-1.5 text-sm text-slate-600" />
          <button type="button" onClick={() => navigator.clipboard?.writeText(link).then(() => setState('copied'))}
            className="rounded-lg p-2 text-slate-600 ring-1 ring-line hover:bg-white" aria-label="Copy link">
            <Icon name="copy" className="h-4 w-4" />
          </button>
        </div>
      )}
      <p className="mt-2 text-xs text-mut">Anyone with the link can see the text you checked and this answer.</p>
    </div>
  )
}

function DownloadReport({ r }) {
  const [downloaded, setDownloaded] = useState(false)

  const download = () => {
    const report = {
      generated_at: new Date().toISOString(),
      product: 'Verify AI',
      overall_verdict: r.overall_verdict,
      answer: r.answer,
      summary: r.summary || r.verdict_summary,
      input: r.text,
      claims: (r.claims || []).map(({ claim, label, confidence, reason, evidence }) => ({
        claim, label, confidence, reason,
        evidence: (evidence || []).map(({ title, url, text, snippet, source }) => ({ title, url, text: text || snippet, source })),
      })),
      fact_checks: r.fact_checks || [],
    }
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `verify-ai-report-${new Date().toISOString().slice(0, 10)}.json`
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
    setDownloaded(true)
    window.setTimeout(() => setDownloaded(false), 2500)
  }

  return (
    <div className="min-w-0 flex-1">
      <div className="text-sm font-semibold">Keep a copy</div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button type="button" onClick={download}
          className="inline-flex items-center gap-1.5 rounded-xl bg-white px-3 py-2 text-sm font-semibold text-slate-700 ring-1 ring-line transition hover:ring-slate-300">
          <Icon name="download" className="h-4 w-4" /> Download report
        </button>
        {downloaded && <span className="text-sm text-emerald-700">Report downloaded.</span>}
      </div>
      <p className="mt-2 text-xs text-mut">Downloads a private JSON copy with the verdict, claims and evidence links.</p>
    </div>
  )
}

export default function ResultActions({ r }) {
  if (r.shared || (r.id == null && !r.result_key)) return null
  return (
    <div className="glass flex flex-col gap-6 rounded-2xl p-5 sm:flex-row sm:flex-wrap">
      <Feedback r={r} />
      <Share r={r} />
      <DownloadReport r={r} />
    </div>
  )
}
