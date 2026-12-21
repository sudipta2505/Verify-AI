import { useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth.jsx'
import { Icon } from '../ui.jsx'

const Msg = ({ m }) => m && (
  <p role="status" className={`flex items-center gap-2 rounded-xl px-3 py-2 text-sm ring-1 ${m.ok ? 'bg-emerald-50 text-emerald-700 ring-emerald-200' : 'bg-rose-50 text-rose-700 ring-rose-200'}`}>
    <Icon name={m.ok ? 'check' : 'alert'} className="h-4 w-4 shrink-0" />{m.t}
  </p>
)

function Card({ icon, title, text, children, danger }) {
  return (
    <section className={`glass rounded-3xl p-6 ${danger ? 'ring-1 ring-rose-200' : ''}`}>
      <div className="flex items-start gap-3">
        <span className={`grid h-10 w-10 shrink-0 place-items-center rounded-xl text-white shadow-md ${danger ? 'bg-gradient-to-br from-rose-500 to-pink-500' : 'bg-gradient-brand'}`}>
          <Icon name={icon} className="h-5 w-5" />
        </span>
        <div>
          <h2 className={`font-display text-lg font-bold ${danger ? 'text-rose-600' : ''}`}>{title}</h2>
          {text && <p className="text-sm text-mut">{text}</p>}
        </div>
      </div>
      <div className="mt-5">{children}</div>
    </section>
  )
}

export default function Profile() {
  const { user, setUser } = useAuth()
  const [name, setName] = useState(user.name), [pw, setPw] = useState({ current: '', new: '' }), [del, setDel] = useState('')
  const [m1, setM1] = useState(null), [m2, setM2] = useState(null), [m3, setM3] = useState(null)
  const act = (set, fn) => async e => { e.preventDefault(); try { set({ ok: true, t: await fn() }) } catch (x) { set({ ok: false, t: x.message }) } }
  const initials = user.name.split(/\s+/).map(w => w[0]).join('').slice(0, 2).toUpperCase()

  return (
    <div className="mx-auto max-w-2xl">
      <div className="glass flex items-center gap-4 rounded-3xl p-6">
        <span className="grid h-16 w-16 place-items-center rounded-2xl bg-gradient-brand font-display text-2xl font-extrabold text-white shadow-lg shadow-indigo-500/30">{initials}</span>
        <div className="min-w-0">
          <h1 className="truncate font-display text-2xl font-extrabold">{user.name}</h1>
          <p className="truncate text-mut">{user.email}</p>
        </div>
      </div>

      <div className="mt-5 space-y-5">
        <Card icon="user" title="Display name" text="This is how you are greeted on your dashboard.">
          <form onSubmit={act(setM1, async () => { setUser(await api('/me', 'PATCH', { name })); return 'Name updated.' })} className="space-y-3">
            <input className="field" value={name} onChange={e => setName(e.target.value)} required aria-label="Name" />
            <button className="btn-primary">Save name</button><Msg m={m1} />
          </form>
        </Card>

        <Card icon="shield" title="Change password" text="Use at least 8 characters.">
          <form onSubmit={act(setM2, async () => { await api('/me/password', 'POST', pw); setPw({ current: '', new: '' }); return 'Password changed.' })} className="space-y-3">
            <input className="field" type="password" placeholder="Current password" value={pw.current} onChange={e => setPw({ ...pw, current: e.target.value })} autoComplete="current-password" required />
            <input className="field" type="password" placeholder="New password (8+ characters)" value={pw.new} onChange={e => setPw({ ...pw, new: e.target.value })} autoComplete="new-password" required />
            <button className="btn-primary">Update password</button><Msg m={m2} />
          </form>
        </Card>

        <Card icon="trash" title="Delete account" text="This removes your account and every saved check. It cannot be undone." danger>
          <form onSubmit={act(setM3, async () => {
            if (!confirm('Permanently delete your account and all history?')) return 'Cancelled.'
            await api('/me/delete', 'POST', { password: del }); setUser(null); return 'Deleted.' })} className="space-y-3">
            <input className="field" type="password" placeholder="Confirm with your password" value={del} onChange={e => setDel(e.target.value)} required />
            <button className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-br from-rose-500 to-pink-600 px-5 py-3 font-semibold text-white shadow-lg shadow-rose-500/30 transition hover:-translate-y-0.5">
              <Icon name="trash" className="h-4 w-4" /> Delete my account
            </button><Msg m={m3} />
          </form>
        </Card>
      </div>
    </div>
  )
}
