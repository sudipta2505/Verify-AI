import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth.jsx'
import { Icon, Logo } from '../ui.jsx'

function Card({ icon, title, subtitle, children }) {
  return (
    <div className="flex min-h-screen flex-col">
      <header className="px-3 pt-4 sm:px-5">
        <div className="glass mx-auto flex max-w-6xl items-center rounded-2xl px-4 py-2.5">
          <Logo />
          <Link to="/login" className="ml-auto rounded-lg px-3 py-2 text-sm font-semibold text-brand hover:bg-white">Log in</Link>
        </div>
      </header>
      <main className="grid flex-1 place-items-center px-5 py-12">
        <div className="glass w-full max-w-md animate-fade-up rounded-3xl p-7 sm:p-9">
          <div className="text-center">
            <span className="mx-auto grid h-14 w-14 place-items-center rounded-2xl bg-gradient-brand text-white shadow-lg shadow-indigo-500/30">
              <Icon name={icon} className="h-7 w-7" />
            </span>
            <h1 className="mt-4 font-display text-2xl font-extrabold">{title}</h1>
            <p className="mt-1 text-sm text-mut">{subtitle}</p>
          </div>
          {children}
        </div>
      </main>
    </div>
  )
}

const Alert = ({ children }) => (
  <p role="alert" className="flex items-center gap-2 rounded-xl bg-rose-50 px-3 py-2.5 text-sm text-rose-700 ring-1 ring-rose-200">
    <Icon name="alert" className="h-4 w-4 shrink-0" />{children}</p>
)

export function Forgot() {
  const [email, setEmail] = useState(''), [sent, setSent] = useState(false)
  const [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const submit = async e => {
    e.preventDefault(); setBusy(true); setErr('')
    try { await api('/password/forgot', 'POST', { email: email.trim() }); setSent(true) }
    catch (x) { setErr(x.message) }
    setBusy(false)
  }
  return (
    <Card icon="shield" title="Forgot your password?" subtitle="Enter your account's email and we'll send you a link to choose a new one.">
      {sent ? (
        <div className="mt-6 space-y-4 text-center">
          <p className="rounded-xl bg-emerald-50 px-4 py-3 text-sm text-emerald-800 ring-1 ring-emerald-200">
            If an account uses <b>{email.trim()}</b>, a reset link is on its way. It works for 30 minutes.
            Check your spam folder if you don't see it.</p>
          <Link to="/login" className="btn-primary w-full justify-center">Back to log in</Link>
        </div>
      ) : (
        <form onSubmit={submit} className="mt-6 space-y-4">
          <label className="block text-sm font-semibold">Email
            <input className="field mt-1.5" type="email" value={email} onChange={e => setEmail(e.target.value)}
              autoComplete="email" placeholder="you@example.com" required /></label>
          {err && <Alert>{err}</Alert>}
          <button disabled={busy} className="btn-primary w-full">
            {busy ? <span className="h-5 w-5 animate-spin rounded-full border-2 border-white/40 border-t-white" /> : 'Send reset link'}
          </button>
          <p className="text-center text-sm text-mut">Remembered it? <Link className="font-semibold text-brand hover:underline" to="/login">Log in</Link></p>
        </form>
      )}
    </Card>
  )
}

export function Reset() {
  const { setUser } = useAuth()
  const nav = useNavigate()
  // The token is after # in the link, so it is never sent to the server in page requests.
  const [token] = useState(() => window.location.hash.slice(1))
  const [pw, setPw] = useState(''), [pw2, setPw2] = useState(''), [show, setShow] = useState(false)
  const [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const submit = async e => {
    e.preventDefault(); setErr('')
    if (pw.length < 8) return setErr('Please use at least 8 characters.')
    if (pw !== pw2) return setErr("The two passwords don't match.")
    setBusy(true)
    try {
      const user = await api('/password/reset', 'POST', { token, password: pw })
      window.history.replaceState(null, '', '/reset')
      setUser(user); nav('/dashboard')
    } catch (x) { setErr(x.message); setBusy(false) }
  }
  if (token.length < 20) return (
    <Card icon="alert" title="This link isn't complete" subtitle="Open the whole link from the email, or ask for a new one.">
      <Link to="/forgot" className="btn-primary mt-6 w-full justify-center">Ask for a new link</Link>
    </Card>
  )
  return (
    <Card icon="shield" title="Choose a new password" subtitle="You'll be logged out on your other devices.">
      <form onSubmit={submit} className="mt-6 space-y-4">
        <label className="block text-sm font-semibold">New password
          <span className="relative mt-1.5 block">
            <input className="field pr-11" type={show ? 'text' : 'password'} value={pw} onChange={e => setPw(e.target.value)}
              autoComplete="new-password" placeholder="At least 8 characters" required />
            <button type="button" onClick={() => setShow(!show)} aria-label={show ? 'Hide password' : 'Show password'}
              className="absolute top-1/2 right-2 grid h-8 w-8 -translate-y-1/2 place-items-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-ink">
              <Icon name={show ? 'eyeOff' : 'eye'} className="h-4 w-4" />
            </button>
          </span>
        </label>
        <label className="block text-sm font-semibold">Repeat new password
          <input className="field mt-1.5" type={show ? 'text' : 'password'} value={pw2} onChange={e => setPw2(e.target.value)}
            autoComplete="new-password" required /></label>
        {err && <Alert>{err} {/expired|used/.test(err) && <Link to="/forgot" className="font-semibold underline">New link</Link>}</Alert>}
        <button disabled={busy} className="btn-primary w-full">
          {busy ? <span className="h-5 w-5 animate-spin rounded-full border-2 border-white/40 border-t-white" /> : 'Save new password'}
        </button>
      </form>
    </Card>
  )
}
