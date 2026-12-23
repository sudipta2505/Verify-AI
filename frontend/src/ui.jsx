import { useEffect, useRef, useState } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'

/* ---------- Icons (inline SVG, stroke = currentColor) ---------- */
const paths = {
  check: 'M5 12.5l4.5 4.5L19 7.5',
  shield: 'M12 3l7 3v6c0 4.5-3 7.7-7 9-4-1.3-7-4.5-7-9V6l7-3z M9 12l2 2 4-4',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z M20 20l-3.5-3.5',
  book: 'M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2V5z M8 7h7',
  news: 'M4 5h13v14H6a2 2 0 0 1-2-2V5z M17 9h3v8a2 2 0 0 1-2 2 M7 9h7 M7 13h7 M7 16h4',
  scale: 'M12 4v16 M6 20h12 M5 8h14 M5 8l-3 6a3 3 0 0 0 6 0L5 8z M19 8l-3 6a3 3 0 0 0 6 0l-3-6z',
  split: 'M4 6h16 M4 12h10 M4 18h6',
  sparkles: 'M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8L12 3z M19 15l.8 2.2 2.2.8-2.2.8L19 21l-.8-2.2-2.2-.8 2.2-.8L19 15z',
  arrow: 'M5 12h14 M13 6l6 6-6 6',
  menu: 'M4 7h16 M4 12h16 M4 17h16',
  close: 'M6 6l12 12 M18 6L6 18',
  history: 'M3 12a9 9 0 1 0 3-6.7L3 8 M3 3v5h5 M12 7v5l3 2',
  grid: 'M4 4h7v7H4z M13 4h7v7h-7z M4 13h7v7H4z M13 13h7v7h-7z',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M4 21a8 8 0 0 1 16 0',
  logout: 'M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3 M10 16l-4-4 4-4 M6 12h10',
  eye: 'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  eyeOff: 'M3 3l18 18 M10.6 5.1A10.7 10.7 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4.2 M6.6 6.6A17.6 17.6 0 0 0 2 12s3.5 7 10 7a9.7 9.7 0 0 0 5.4-1.6 M9.9 9.9a3 3 0 0 0 4.2 4.2',
  up: 'M12 19V5 M6 11l6-6 6 6',
  trash: 'M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13',
  link: 'M14 4h6v6 M20 4l-9 9 M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5',
  chevron: 'M8 10l4 4 4-4',
  alert: 'M12 3l10 18H2L12 3z M12 10v4 M12 17.5v.5',
  github: 'M9 19c-4 1.5-4-2-6-2.5m12 5v-3.5c0-1 .1-1.4-.5-2 2.8-.3 5.5-1.4 5.5-6a4.6 4.6 0 0 0-1.3-3.2 4.2 4.2 0 0 0-.1-3.2s-1.1-.3-3.5 1.3a12 12 0 0 0-6.2 0C6.5 2.8 5.4 3.1 5.4 3.1a4.2 4.2 0 0 0-.1 3.2A4.6 4.6 0 0 0 4 9.5c0 4.6 2.7 5.7 5.5 6-.6.6-.6 1.2-.5 2V21',
  keyboard: 'M3 6h18v12H3z M7 10h.01 M11 10h.01 M15 10h.01 M7 14h10',
  filter: 'M4 5h16l-6 8v5l-4 2v-7L4 5z',
  thumbUp: 'M7 11v9H4v-9h3z M7 11l4-8a2 2 0 0 1 2 2v4h5.5a2 2 0 0 1 2 2.3l-1.2 7a2 2 0 0 1-2 1.7H7',
  thumbDown: 'M7 13V4H4v9h3z M7 13l4 8a2 2 0 0 0 2-2v-4h5.5a2 2 0 0 0 2-2.3l-1.2-7A2 2 0 0 0 17.3 4H7',
  share: 'M18 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M6 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M18 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M8.6 13.5l6.8 4 M15.4 6.5l-6.8 4',
  copy: 'M9 9h11v11H9z M5 15H4V4h11v1',
  download: 'M12 3v12 M7 10l5 5 5-5 M5 21h14',
  image: 'M4 5h16v14H4z M4 16l5-5 4 4 3-3 4 4 M15.5 9.5h.01',
}
export function Icon({ name, className = 'h-5 w-5', strokeWidth = 2 }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={strokeWidth}
      strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      {paths[name].split(' M').map((d, i) => <path key={i} d={i ? 'M' + d : d} />)}
    </svg>
  )
}

/* ---------- Brand ---------- */
export function Logo({ to = '/', dark = false }) {
  return (
    <Link to={to} className="group flex items-center gap-2.5" aria-label="Verify AI home">
      <span className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-brand text-white shadow-md shadow-indigo-500/30 transition group-hover:rotate-6">
        <Icon name="check" className="h-5 w-5" strokeWidth={3} />
      </span>
      <span className={`font-display text-lg font-bold tracking-tight ${dark ? 'text-white' : 'text-ink'}`}>
        Verify <span className="text-gradient">AI</span>
      </span>
    </Link>
  )
}

/* ---------- Floating pill navbar ---------- */
export function Navbar({ links, right }) {
  const [open, setOpen] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const { pathname, hash } = useLocation()
  useEffect(() => { setOpen(false) }, [pathname, hash])
  useEffect(() => {
    const on = () => setScrolled(window.scrollY > 8)
    on(); window.addEventListener('scroll', on, { passive: true })
    return () => window.removeEventListener('scroll', on)
  }, [])
  const item = ({ isActive }) =>
    `rounded-lg px-3 py-2 text-sm font-medium transition ${isActive ? 'bg-indigo-50 text-brand' : 'text-slate-600 hover:bg-white hover:text-ink'}`
  return (
    <header className="sticky top-3 z-40 px-3 sm:top-4 sm:px-5">
      <nav className={`glass mx-auto flex max-w-6xl items-center gap-2 rounded-2xl px-3 py-2.5 transition sm:px-4 ${scrolled ? 'shadow-lg' : ''}`}>
        <Logo />
        <div className="ml-6 hidden items-center gap-1 md:flex">
          {links.map(l => l.href
            ? <a key={l.label} href={l.href} className={item({})}>{l.label}</a>
            : <NavLink key={l.label} to={l.to} className={item}>{l.label}</NavLink>)}
        </div>
        <div className="ml-auto hidden items-center gap-2 md:flex">{right}</div>
        <button onClick={() => setOpen(!open)} className="ml-auto grid h-10 w-10 place-items-center rounded-xl bg-white/80 md:hidden"
          aria-label="Toggle menu" aria-expanded={open}>
          <Icon name={open ? 'close' : 'menu'} />
        </button>
      </nav>
      {open && (
        <div className="glass mx-auto mt-2 max-w-6xl animate-fade-up rounded-2xl p-3 md:hidden">
          <div className="flex flex-col gap-1">
            {links.map(l => l.href
              ? <a key={l.label} href={l.href} className={item({})}>{l.label}</a>
              : <NavLink key={l.label} to={l.to} className={item}>{l.label}</NavLink>)}
          </div>
          <div className="mt-3 flex flex-wrap gap-2 border-t border-line pt-3">{right}</div>
        </div>
      )}
    </header>
  )
}

/* ---------- Footer ---------- */
export function Footer() {
  return (
    <footer className="relative mt-24 overflow-hidden bg-[#0b1024] text-slate-300">
      <div className="pointer-events-none absolute -top-40 left-1/2 h-80 w-[60rem] -translate-x-1/2 rounded-full bg-indigo-600/25 blur-3xl" />
      <div className="relative mx-auto grid max-w-6xl gap-10 px-6 py-14 md:grid-cols-[1.4fr_1fr_1fr_1fr]">
        <div>
          <Logo dark />
          <p className="mt-4 max-w-sm text-sm leading-6 text-slate-400">
            Evidence-based claim verification. Every verdict links to the passages it came from, so you can check the checker.
          </p>
        </div>
        <div>
          <h4 className="text-xs font-semibold tracking-widest text-indigo-300 uppercase">Product</h4>
          <ul className="mt-4 space-y-2.5 text-sm">
            <li><Link className="hover:text-white" to="/verify">Verify text</Link></li>
            <li><Link className="hover:text-white" to="/history">History</Link></li>
            <li><Link className="hover:text-white" to="/dashboard">Dashboard</Link></li>
          </ul>
        </div>
        <div>
          <h4 className="text-xs font-semibold tracking-widest text-indigo-300 uppercase">About</h4>
          <ul className="mt-4 space-y-2.5 text-sm">
            <li><Link className="hover:text-white" to="/methodology">How we check</Link></li>
            <li><Link className="hover:text-white" to="/privacy">Privacy policy</Link></li>
            <li><Link className="hover:text-white" to="/terms">Terms of use</Link></li>
            <li><Link className="hover:text-white" to="/contact">Contact us</Link></li>
          </ul>
        </div>
        <div>
          <h4 className="text-xs font-semibold tracking-widest text-indigo-300 uppercase">Evidence sources</h4>
          <ul className="mt-4 space-y-2.5 text-sm">
            <li><a className="hover:text-white" href="https://www.wikipedia.org/" target="_blank" rel="noopener noreferrer">Wikipedia</a></li>
            <li><a className="hover:text-white" href="https://www.wikidata.org/" target="_blank" rel="noopener noreferrer">Wikidata</a></li>
            <li><a className="hover:text-white" href="https://news.google.com/" target="_blank" rel="noopener noreferrer">Trusted news outlets</a></li>
            <li><a className="hover:text-white" href="https://toolbox.google.com/factcheck/explorer" target="_blank" rel="noopener noreferrer">Google Fact Check</a></li>
          </ul>
        </div>
      </div>
      <div className="relative border-t border-white/10">
        <p className="mx-auto max-w-6xl px-6 py-5 text-xs text-slate-500">
          © {new Date().getFullYear()} Verify AI · Automatic checks can make mistakes. Always look at the sources for important decisions.
        </p>
      </div>
    </footer>
  )
}

/* ---------- Motion helpers ---------- */
export function Reveal({ children, delay = 0, className = '', as: Tag = 'div' }) {
  const ref = useRef(null)
  const [shown, setShown] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!el || !('IntersectionObserver' in window)) { setShown(true); return }
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setShown(true); io.disconnect() } }, { threshold: 0.12 })
    io.observe(el)
    return () => io.disconnect()
  }, [])
  return (
    <Tag ref={ref} className={`${className} transition duration-700 ease-out ${shown ? 'translate-y-0 opacity-100' : 'translate-y-5 opacity-0'}`}
      style={{ transitionDelay: `${delay}ms` }}>
      {children}
    </Tag>
  )
}

export function useTypewriter(words, { speed = 55, pause = 1600 } = {}) {
  const [i, setI] = useState(0), [n, setN] = useState(0), [del, setDel] = useState(false)
  useEffect(() => {
    const word = words[i % words.length]
    const t = setTimeout(() => {
      if (!del && n < word.length) setN(n + 1)
      else if (!del) setDel(true)
      else if (n > 0) setN(n - 1)
      else { setDel(false); setI(i + 1) }
    }, !del && n === word.length ? pause : del ? speed / 2 : speed)
    return () => clearTimeout(t)
  }, [words, i, n, del, speed, pause])
  return words[i % words.length].slice(0, n)
}

export function CountUp({ to, duration = 900 }) {
  const [v, setV] = useState(0)
  useEffect(() => {
    let raf, start
    const step = t => {
      start ??= t
      const p = Math.min(1, (t - start) / duration)
      setV(Math.round(to * (1 - Math.pow(1 - p, 3))))
      if (p < 1) raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [to, duration])
  return v
}

export function ScrollTop() {
  const [show, setShow] = useState(false)
  useEffect(() => {
    const on = () => setShow(window.scrollY > 600)
    window.addEventListener('scroll', on, { passive: true })
    return () => window.removeEventListener('scroll', on)
  }, [])
  return (
    <button onClick={() => window.scrollTo({ top: 0 })} aria-label="Back to top"
      className={`fixed right-5 bottom-5 z-40 grid h-11 w-11 place-items-center rounded-full bg-gradient-brand text-white shadow-lg shadow-indigo-500/40 transition hover:-translate-y-1 ${show ? 'opacity-100' : 'pointer-events-none opacity-0'}`}>
      <Icon name="up" />
    </button>
  )
}

export function Pill({ children, className = '' }) {
  return <span className={`inline-flex items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1 text-xs font-semibold text-brand ring-1 ring-indigo-100 ${className}`}>{children}</span>
}

/* ---------- Verdict / label styling shared by pages ---------- */
export const labelStyle = {
  SUPPORTS: { cls: 'bg-emerald-50 text-emerald-700 ring-emerald-200', dot: 'bg-emerald-500', text: 'Supported' },
  REFUTES: { cls: 'bg-rose-50 text-rose-700 ring-rose-200', dot: 'bg-rose-500', text: 'Refuted' },
  CONFLICTING: { cls: 'bg-orange-50 text-orange-700 ring-orange-200', dot: 'bg-orange-500', text: 'Conflicting' },
  UNCONFIRMED: { cls: 'bg-violet-50 text-violet-700 ring-violet-200', dot: 'bg-violet-500', text: 'Unconfirmed' },
  'NOT ENOUGH INFO': { cls: 'bg-amber-50 text-amber-700 ring-amber-200', dot: 'bg-amber-400', text: 'Not enough info' },
}
export const styleFor = label => labelStyle[label] || labelStyle['NOT ENOUGH INFO']

export function LabelBadge({ label, className = '' }) {
  const s = styleFor(label)
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${s.cls} ${className}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${s.dot}`} />{s.text}
    </span>
  )
}

export const verdictStyle = {
  'Mostly supported': { plain: "Likely real", cls: 'from-emerald-500 to-teal-500', chip: 'bg-emerald-50 text-emerald-700 ring-emerald-200', icon: 'shield' },
  'Mostly refuted': { plain: "Likely fake", cls: 'from-rose-500 to-pink-500', chip: 'bg-rose-50 text-rose-700 ring-rose-200', icon: 'alert' },
  Mixed: { plain: "Partly false", cls: 'from-orange-500 to-amber-500', chip: 'bg-orange-50 text-orange-700 ring-orange-200', icon: 'scale' },
  'Partly unproven': { plain: "Partly unproven", cls: 'from-orange-500 to-amber-500', chip: 'bg-orange-50 text-orange-700 ring-orange-200', icon: 'scale' },
  'Not enough evidence': { plain: "Can't verify", cls: 'from-slate-500 to-indigo-400', chip: 'bg-slate-100 text-slate-700 ring-slate-200', icon: 'search' },
}
// The answer the user saw (Likely REAL, Can't tell, SATIRE…), coloured by its tone.
export const answerStyle = {
  real: { label: 'Real', bar: 'bg-emerald-500', chip: 'bg-emerald-50 text-emerald-700 ring-emerald-200', icon: 'shield' },
  fake: { label: 'Fake', bar: 'bg-rose-500', chip: 'bg-rose-50 text-rose-700 ring-rose-200', icon: 'alert' },
  mixed: { label: 'Partly false', bar: 'bg-orange-400', chip: 'bg-orange-50 text-orange-700 ring-orange-200', icon: 'scale' },
  unclear: { label: "Can't tell", bar: 'bg-slate-300', chip: 'bg-slate-100 text-slate-700 ring-slate-200', icon: 'search' },
}
export function AnswerChip({ answer, tone }) {
  if (!answer) return <span className="text-sm text-mut">Open to view</span>
  const s = answerStyle[tone] || answerStyle.unclear
  return <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${s.chip}`}>
    <Icon name={s.icon} className="h-3.5 w-3.5" />{answer}
  </span>
}
