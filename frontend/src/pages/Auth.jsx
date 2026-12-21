import { useState } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth.jsx'
import { Icon, Logo } from '../ui.jsx'

export const field = 'field'

function strength(pw) {
  let s = 0
  if (pw.length >= 8) s++
  if (/[A-Z]/.test(pw) && /[a-z]/.test(pw)) s++
  if (/\d/.test(pw)) s++
  if (/[^A-Za-z0-9]/.test(pw) || pw.length >= 14) s++
  return s
}
const STRENGTH = [['Too short', 'bg-rose-400'], ['Weak', 'bg-rose-400'], ['Fair', 'bg-amber-400'], ['Good', 'bg-emerald-400'], ['Strong', 'bg-emerald-500']]

export default function Auth({ mode }) {
  const su = mode === 'signup'
  const { user, login, signup } = useAuth()
  const nav = useNavigate()
  const [params] = useSearchParams()
  // Where to go after logging in (only paths on this site).
  const nextParam = params.get('next') || ''
  const next = /^\/(?!\/)/.test(nextParam) ? nextParam : '/dashboard'
  const keep = next !== '/dashboard' ? `?next=${encodeURIComponent(next)}` : ''
  const [f, setF] = useState({ name: '', email: '', password: '' })
  const [err, setErr] = useState(''), [busy, setBusy] = useState(false), [show, setShow] = useState(false)
  if (user) return <Navigate to={next} replace />
  const set = k => e => setF({ ...f, [k]: e.target.value })
  const submit = async e => {
    e.preventDefault(); setBusy(true); setErr('')
    try { await (su ? signup(f) : login({ email: f.email, password: f.password })); nav(next) }
    catch (x) { setErr(x.message); setBusy(false) }
  }
  const s = strength(f.password)
  return (
    <div className="flex min-h-screen flex-col">
      <header className="px-3 pt-4 sm:px-5">
        <div className="glass mx-auto flex max-w-6xl items-center rounded-2xl px-4 py-2.5">
          <Logo />
          <Link to={(su ? '/login' : '/signup') + keep} className="ml-auto rounded-lg px-3 py-2 text-sm font-semibold text-brand hover:bg-white">
            {su ? 'Log in' : 'Create account'}
          </Link>
        </div>
      </header>
      <main className="grid flex-1 place-items-center px-5 py-12">
        <div className="glass w-full max-w-md animate-fade-up rounded-3xl p-7 sm:p-9">
          <div className="text-center">
            <span className="mx-auto grid h-14 w-14 place-items-center rounded-2xl bg-gradient-brand text-white shadow-lg shadow-indigo-500/30">
              <Icon name={su ? 'sparkles' : 'shield'} className="h-7 w-7" />
            </span>
            <h1 className="mt-4 font-display text-2xl font-extrabold">{su ? 'Create your account' : 'Welcome back'}</h1>
            <p className="mt-1 text-sm text-mut">{su ? 'Start checking claims against real evidence.' : 'Log in to continue to Verify AI'}</p>
          </div>

          <div className="mt-6 grid grid-cols-2 rounded-xl bg-slate-100/80 p-1 text-sm font-semibold">
            <Link to={"/login" + keep} className={`rounded-lg py-2 text-center transition ${!su ? 'bg-white text-brand shadow-sm' : 'text-mut hover:text-ink'}`}>Log in</Link>
            <Link to={"/signup" + keep} className={`rounded-lg py-2 text-center transition ${su ? 'bg-white text-brand shadow-sm' : 'text-mut hover:text-ink'}`}>Sign up</Link>
          </div>

          <form onSubmit={submit} className="mt-6 space-y-4">
            {su && <label className="block text-sm font-semibold">Name
              <input className="field mt-1.5" value={f.name} onChange={set('name')} autoComplete="name" placeholder="Your name" required /></label>}
            <label className="block text-sm font-semibold">Email
              <input className="field mt-1.5" type="email" value={f.email} onChange={set('email')} autoComplete="email" placeholder="you@example.com" required /></label>
            <label className="block text-sm font-semibold">Password
              <span className="relative mt-1.5 block">
                <input className="field pr-11" type={show ? 'text' : 'password'} value={f.password} onChange={set('password')}
                  autoComplete={su ? 'new-password' : 'current-password'} placeholder={su ? 'At least 8 characters' : '••••••••'} required />
                <button type="button" onClick={() => setShow(!show)} aria-label={show ? 'Hide password' : 'Show password'}
                  className="absolute top-1/2 right-2 grid h-8 w-8 -translate-y-1/2 place-items-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-ink">
                  <Icon name={show ? 'eyeOff' : 'eye'} className="h-4 w-4" />
                </button>
              </span>
            </label>
            {!su && <p className="-mt-2 text-right text-sm"><Link to="/forgot" className="font-semibold text-brand hover:underline">Forgot password?</Link></p>}
            {su && f.password && (
              <div aria-live="polite">
                <div className="flex gap-1">{[0, 1, 2, 3].map(i => <span key={i} className={`h-1.5 flex-1 rounded-full transition ${i < s ? STRENGTH[s][1] : 'bg-slate-200'}`} />)}</div>
                <p className="mt-1 text-xs text-mut">Password strength: {STRENGTH[s][0]}</p>
              </div>
            )}
            {err && <p role="alert" className="flex items-center gap-2 rounded-xl bg-rose-50 px-3 py-2.5 text-sm text-rose-700 ring-1 ring-rose-200">
              <Icon name="alert" className="h-4 w-4 shrink-0" />{err}</p>}
            <button disabled={busy} className="btn-primary w-full">
              {busy ? <span className="h-5 w-5 animate-spin rounded-full border-2 border-white/40 border-t-white" /> : su ? 'Create account' : 'Log in'}
            </button>
          </form>
          <p className="mt-5 text-center text-sm text-mut">
            {su ? <>Already registered? <Link className="font-semibold text-brand hover:underline" to={"/login" + keep}>Log in</Link></>
              : <>New here? <Link className="font-semibold text-brand hover:underline" to={"/signup" + keep}>Create an account</Link></>}
          </p>
        </div>
      </main>
    </div>
  )
}
