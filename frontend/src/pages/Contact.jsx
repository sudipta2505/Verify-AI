import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth.jsx'
import { Icon, Pill } from '../ui.jsx'

const TOPICS = [
  ['wrong-answer', 'A wrong answer'],
  ['bug', 'Something is broken'],
  ['privacy', 'Privacy or my data'],
  ['idea', 'An idea or request'],
  ['other', 'Something else'],
]

export default function Contact() {
  const { user } = useAuth()
  const [f, setF] = useState({ name: user?.name || '', email: user?.email || '', topic: 'wrong-answer', message: '', website: '' })
  const [sent, setSent] = useState(false), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const set = k => e => setF({ ...f, [k]: e.target.value })
  const submit = async e => {
    e.preventDefault(); setErr('')
    if (f.message.trim().length < 10) return setErr('Please write a little more (at least 10 characters).')
    setBusy(true)
    try { await api('/contact', 'POST', { ...f, name: f.name.trim(), email: f.email.trim() }); setSent(true) }
    catch (x) { setErr(x.status === 422 ? 'Please check your email address and message.' : x.message) }
    setBusy(false)
  }
  return (
    <div className="mx-auto max-w-2xl">
      <Pill><Icon name="sparkles" className="h-3.5 w-3.5" /> Contact</Pill>
      <h1 className="mt-3 font-display text-3xl font-extrabold sm:text-4xl">Contact us</h1>
      <p className="mt-2 text-mut">Found a wrong answer, a bug, or have a question about your data? Tell us here. The project team reads every message.</p>
      {sent ? (
        <div className="glass mt-8 rounded-3xl p-8 text-center">
          <span className="mx-auto grid h-14 w-14 place-items-center rounded-2xl bg-emerald-500 text-white"><Icon name="check" className="h-7 w-7" /></span>
          <h2 className="mt-4 font-display text-xl font-bold">Thanks, your message was sent</h2>
          <p className="mt-1 text-mut">If it needs a reply, we'll write to {f.email.trim()}.</p>
          <Link to="/verify" className="btn-primary mt-6">Back to checking</Link>
        </div>
      ) : (
        <form onSubmit={submit} className="glass mt-8 space-y-4 rounded-3xl p-6 sm:p-7">
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="block text-sm font-semibold">Name
              <input className="field mt-1.5" value={f.name} onChange={set('name')} maxLength={60} autoComplete="name" required /></label>
            <label className="block text-sm font-semibold">Email
              <input className="field mt-1.5" type="email" value={f.email} onChange={set('email')} maxLength={120} autoComplete="email" required /></label>
          </div>
          <label className="block text-sm font-semibold">What is it about?
            <select className="field mt-1.5" value={f.topic} onChange={set('topic')}>
              {TOPICS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select></label>
          <label className="block text-sm font-semibold">Message
            <textarea className="field mt-1.5 min-h-40 resize-y" value={f.message} onChange={set('message')} maxLength={3000} required
              placeholder={f.topic === 'wrong-answer' ? 'Which claim did you check, what did we answer, and what is right? A link to a source helps.' : 'Tell us what happened…'} />
            <span className="mt-1 block text-right text-xs font-normal text-mut tabular-nums">{f.message.length} / 3000</span></label>
          {/* Hidden from people; bots that fill every field give themselves away. */}
          <label className="hidden" aria-hidden="true">Website<input tabIndex={-1} autoComplete="off" value={f.website} onChange={set('website')} /></label>
          {err && <p role="alert" className="flex items-center gap-2 rounded-xl bg-rose-50 px-3 py-2.5 text-sm text-rose-700 ring-1 ring-rose-200">
            <Icon name="alert" className="h-4 w-4 shrink-0" />{err}</p>}
          <div className="flex flex-wrap items-center gap-3">
            <p className="min-w-0 flex-1 text-xs text-mut">We use your email only to reply. See our <Link to="/privacy" className="font-semibold text-brand underline">privacy policy</Link>.</p>
            <button disabled={busy} className="btn-primary">{busy ? 'Sending…' : <><Icon name="arrow" className="h-4 w-4" /> Send message</>}</button>
          </div>
        </form>
      )}
    </div>
  )
}
