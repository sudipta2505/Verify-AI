import { useEffect, useRef, useState } from 'react'
import { Link, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { useAuth } from './auth.jsx'
import Landing from './pages/Landing.jsx'
import Auth from './pages/Auth.jsx'
import Dashboard from './pages/Dashboard.jsx'
import Verify from './pages/Verify.jsx'
import History from './pages/History.jsx'
import Profile from './pages/Profile.jsx'
import Shared from './pages/Shared.jsx'
import Admin from './pages/Admin.jsx'
import CheckPage from './pages/CheckPage.jsx'
import Contact from './pages/Contact.jsx'
import { Forgot, Reset } from './pages/Reset.jsx'
import { Methodology, Privacy, Terms } from './pages/Info.jsx'
import { Footer, Icon, Logo, Navbar, ScrollTop } from './ui.jsx'

function UserMenu() {
  const { user, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  const { pathname } = useLocation()
  useEffect(() => { setOpen(false) }, [pathname])
  useEffect(() => {
    const close = e => { if (ref.current && !ref.current.contains(e.target)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])
  const initials = user.name.split(/\s+/).map(w => w[0]).join('').slice(0, 2).toUpperCase()
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="menu"
        className="flex items-center gap-2 rounded-xl bg-white/80 py-1.5 pr-2 pl-1.5 text-sm font-medium transition hover:bg-white">
        <span className="grid h-8 w-8 place-items-center rounded-lg bg-gradient-brand text-xs font-bold text-white">{initials}</span>
        <span className="max-w-32 truncate">{user.name.split(' ')[0]}</span>
        <Icon name="chevron" className={`h-4 w-4 transition ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div role="menu" className="glass absolute right-0 z-50 mt-2 w-64 animate-fade-up rounded-2xl p-2">
          <div className="px-3 py-2">
            <div className="truncate font-semibold">{user.name}</div>
            <div className="truncate text-xs text-mut">{user.email}</div>
          </div>
          <Link to="/profile" role="menuitem" className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm hover:bg-white">
            <Icon name="user" className="h-4 w-4" /> Profile & security
          </Link>
          {user.is_admin && <Link to="/admin" role="menuitem" className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm hover:bg-white">
            <Icon name="grid" className="h-4 w-4" /> Admin
          </Link>}
          <button onClick={logout} role="menuitem" className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-rose-600 hover:bg-rose-50">
            <Icon name="logout" className="h-4 w-4" /> Log out
          </button>
        </div>
      )}
    </div>
  )
}

function Layout({ guestOk = false }) {
  const { user } = useAuth()
  const { pathname } = useLocation()
  useEffect(() => { window.scrollTo(0, 0) }, [pathname])
  if (user === undefined) return (
    <div className="grid min-h-screen place-items-center">
      <div className="flex flex-col items-center gap-4"><Logo /><div className="h-1 w-40 overflow-hidden rounded-full skeleton" /></div>
    </div>
  )
  if (!user && !guestOk) return <Navigate to="/login" replace />
  return (
    <div className="flex min-h-screen flex-col">
      {user ? (
        <Navbar
          links={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Verify', to: '/verify' }, { label: 'History', to: '/history' }]}
          right={<><Link to="/verify" className="btn-primary !py-2 text-sm"><Icon name="sparkles" className="h-4 w-4" /> New check</Link><UserMenu /></>}
        />
      ) : (
        <Navbar
          links={[{ label: 'Home', to: '/' }, { label: 'Verify', to: '/verify' }]}
          right={<>
            <Link to="/login?next=/verify" className="rounded-lg px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-white">Log in</Link>
            <Link to="/signup?next=/verify" className="btn-primary !py-2 text-sm">Sign up free</Link>
          </>}
        />
      )}
      <main key={pathname} className="mx-auto w-full max-w-5xl flex-1 animate-fade-up px-5 pt-10 md:px-8"><Outlet /></main>
      <Footer />
      <ScrollTop />
    </div>
  )
}

const NotFound = () => (
  <div className="grid min-h-screen place-items-center px-6">
    <div className="glass max-w-md rounded-3xl p-10 text-center">
      <div className="font-display text-7xl font-extrabold text-gradient">404</div>
      <h1 className="mt-2 font-display text-2xl font-bold">Page not found</h1>
      <p className="mt-2 text-mut">The page you were looking for doesn’t exist or was moved.</p>
      <Link to="/" className="btn-primary mt-6">Back to home</Link>
    </div>
  </div>
)

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path="/login" element={<Auth mode="login" />} />
      <Route path="/signup" element={<Auth mode="signup" />} />
      <Route path="/forgot" element={<Forgot />} />
      <Route path="/reset" element={<Reset />} />
      <Route element={<Layout />}>
        <Route path="/dashboard" element={<Dashboard />} />
        <Route path="/history" element={<History />} />
        <Route path="/profile" element={<Profile />} />
        <Route path="/admin" element={<Admin />} />
        <Route path="/check/:id" element={<CheckPage />} />
      </Route>
      <Route element={<Layout guestOk />}>
        <Route path="/verify" element={<Verify />} />
        <Route path="/r/:token" element={<Shared />} />
        <Route path="/methodology" element={<Methodology />} />
        <Route path="/privacy" element={<Privacy />} />
        <Route path="/terms" element={<Terms />} />
        <Route path="/contact" element={<Contact />} />
      </Route>
      <Route path="*" element={<NotFound />} />
    </Routes>
  )
}
