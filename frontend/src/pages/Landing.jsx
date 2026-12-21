import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth.jsx'
import { Footer, Icon, LabelBadge, Navbar, Pill, Reveal, ScrollTop, useTypewriter } from '../ui.jsx'

const HEADLINE_WORDS = ['news article', 'viral post', 'headline', 'forwarded message']
const TRY_EXAMPLES = [
  'The Eiffel Tower is located in Paris.',
  'DNA was discovered by Watson and Crick in 1953.',
  'The Great Wall of China is visible from the Moon.',
]

// Illustrative walkthrough of a check, shown in the hero card.
const DEMO = [
  { claim: 'DNA carries the genetic instructions of all known organisms.', label: 'SUPPORTS', score: 0.97, source: 'Wikipedia: DNA' },
  { claim: 'DNA is composed of two chains that form a double helix.', label: 'SUPPORTS', score: 0.99, source: 'Wikipedia: DNA' },
  { claim: 'The Great Wall of China is visible from the Moon.', label: 'REFUTES', score: 0.91, source: 'Wikipedia: Great Wall of China' },
]

const STEPS = [
  { icon: 'split', title: 'Split into claims', text: 'Your text is broken into up to five atomic, checkable claims. Opinions and questions are skipped.',
    demo: ['“DNA, or deoxyribonucleic acid, is a molecule…”', '→ DNA is a molecule that carries genetic instructions.', '→ DNA is composed of two polynucleotide chains.'] },
  { icon: 'search', title: 'Gather evidence', text: 'Each claim is searched on Wikipedia, recent news (GDELT) and published fact-checks.',
    demo: ['Wikipedia: DNA', 'Wikipedia: Nucleic acid structure', 'GDELT: 3 recent headlines'] },
  { icon: 'scale', title: 'Weigh & decide', text: 'A DeBERTa NLI model scores every passage. The strongest evidence decides; neutral text never outvotes it.',
    demo: ['entailment 0.97 → Supported', 'contradiction 0.91 → Refuted', '4 of 5 claims supported → Mostly supported'] },
]

const FEATURES = [
  { icon: 'split', title: 'Claim-by-claim verdicts', text: 'See exactly which sentence is supported, refuted or unproven instead of one opaque score.' },
  { icon: 'book', title: 'Cited evidence', text: 'Every verdict shows the exact passage it was based on, with a link to the source.' },
  { icon: 'news', title: 'Fresh news signal', text: 'Extraordinary claims (deaths, disasters) are cross-checked against the last week of news coverage.' },
  { icon: 'shield', title: 'Conflict aware', text: 'When sources disagree you get “Conflicting”, not a coin flip.' },
  { icon: 'history', title: 'Private history', text: 'Every check is saved to your account. Reopen or delete it any time.' },
  { icon: 'sparkles', title: 'Explainable scores', text: 'Entailment and contradiction probabilities are shown for each passage.' },
]

function HeroDemo() {
  const [step, setStep] = useState(0)
  useEffect(() => {
    const t = setInterval(() => setStep(s => (s + 1) % (DEMO.length + 2)), 1500)
    return () => clearInterval(t)
  }, [])
  const shown = Math.min(step, DEMO.length)
  const done = step > DEMO.length
  return (
    <div className="relative">
      <div className="absolute -inset-6 -z-10 rounded-[2rem] bg-gradient-to-tr from-sky-300/40 via-indigo-300/40 to-fuchsia-300/40 blur-2xl" />
      <div className="glass rounded-3xl p-4 sm:p-5">
        <div className="mb-4 flex items-center gap-2">
          <span className="h-3 w-3 rounded-full bg-rose-400" /><span className="h-3 w-3 rounded-full bg-amber-400" /><span className="h-3 w-3 rounded-full bg-emerald-400" />
          <span className="ml-3 truncate rounded-lg bg-white/80 px-3 py-1 text-xs text-mut">verify-ai/verify</span>
          <span className="ml-auto text-[11px] font-medium text-mut">Example</span>
        </div>
        <div className="space-y-2.5">
          {DEMO.map((d, i) => (
            <div key={d.claim}
              className={`rounded-2xl border border-white bg-white/85 p-3.5 shadow-sm transition-all duration-500 ${i < shown ? 'translate-y-0 opacity-100' : 'translate-y-3 opacity-0'}`}>
              <div className="flex items-start justify-between gap-3">
                <p className="text-sm font-medium">{d.claim}</p>
                <LabelBadge label={d.label} />
              </div>
              <div className="mt-2 flex items-center gap-2 text-xs text-mut">
                <Icon name="book" className="h-3.5 w-3.5" />{d.source}
                <span className="ml-auto h-1.5 w-20 overflow-hidden rounded-full bg-slate-100">
                  <span className={`block h-full rounded-full transition-all duration-700 ${d.label === 'SUPPORTS' ? 'bg-emerald-500' : 'bg-rose-500'}`}
                    style={{ width: i < shown ? `${d.score * 100}%` : 0 }} />
                </span>
                <span className="tabular-nums">{Math.round(d.score * 100)}%</span>
              </div>
            </div>
          ))}
        </div>
        <div className={`mt-3 flex items-center justify-between rounded-2xl bg-gradient-brand px-4 py-3 text-white transition-all duration-500 ${done ? 'opacity-100' : 'opacity-0'}`}>
          <span className="font-display font-bold">Mixed</span>
          <span className="text-sm text-white/85">2 of 3 supported, 1 refuted</span>
        </div>
      </div>
      <div className="glass absolute -top-5 -left-4 hidden animate-float items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold sm:flex">
        <Icon name="book" className="h-4 w-4 text-sky" /> Cited evidence
      </div>
      <div className="glass absolute top-1/2 -right-5 hidden animate-float-slow items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold sm:flex">
        <Icon name="scale" className="h-4 w-4 text-brand-2" /> NLI scoring
      </div>
      <div className="glass absolute -bottom-5 left-8 hidden animate-float items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold sm:flex" style={{ animationDelay: '1.5s' }}>
        <Icon name="split" className="h-4 w-4 text-brand" /> Claim by claim
      </div>
    </div>
  )
}

export default function Landing() {
  const { user } = useAuth()
  const word = useTypewriter(HEADLINE_WORDS)
  const tryText = useTypewriter(TRY_EXAMPLES, { speed: 40, pause: 2200 })
  const [active, setActive] = useState(0)
  const start = '/verify'  // visitors get free checks without an account
  const right = user
    ? <Link to="/dashboard" className="btn-primary !py-2 text-sm">Open dashboard <Icon name="arrow" className="h-4 w-4" /></Link>
    : <><Link to="/login" className="rounded-lg px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-white">Log in</Link>
      <Link to="/signup" className="btn-primary !py-2 text-sm">Sign up</Link></>

  return (
    <div className="overflow-x-clip">
      <Navbar links={[{ label: 'How it works', href: '#how' }, { label: 'Features', href: '#features' }, { label: 'Verify', to: '/verify' }]} right={right} />

      {/* Hero */}
      <section className="mx-auto grid max-w-6xl items-center gap-14 px-6 pt-14 pb-16 md:grid-cols-[1.1fr_1fr] md:pt-20">
        <div className="animate-fade-up">
          <Pill><Icon name="sparkles" className="h-3.5 w-3.5" /> Evidence-based fact checking</Pill>
          <h1 className="mt-5 font-display text-4xl leading-[1.1] font-extrabold tracking-tight sm:text-5xl lg:text-[3.6rem]">
            Check any
            <span className="block min-h-[1.15em] whitespace-nowrap"><span className="text-gradient">{word}</span><span className="animate-blink text-indigo-400">|</span></span>
            against real evidence
          </h1>
          <p className="mt-5 max-w-xl text-lg leading-8 text-mut">
            Paste text and Verify AI splits it into claims, finds passages on <b className="text-ink">Wikipedia</b> and in the <b className="text-ink">news</b>,
            and tells you which claims are <span className="font-semibold text-emerald-600">supported</span>, <span className="font-semibold text-rose-600">refuted</span> or unproven.
          </p>
          <div className="mt-6 inline-flex max-w-full items-center gap-2 rounded-xl bg-white/70 px-4 py-2.5 text-sm ring-1 ring-white">
            <span className="text-mut">Try:</span>
            <span className="truncate font-medium text-brand">{tryText}<span className="animate-blink">|</span></span>
          </div>
          <div className="mt-7 flex flex-wrap gap-3">
            <Link to={start} className="btn-primary">{user ? 'Start verifying' : 'Try it free'} <Icon name="arrow" className="h-4 w-4" /></Link>
            <a href="#how" className="btn-ghost">See how it works</a>
          </div>
          {!user && <p className="mt-3 text-sm text-mut">2 free checks, no account needed.</p>}
        </div>
        <Reveal delay={150}><HeroDemo /></Reveal>
      </section>

      {/* Stats strip */}
      <Reveal className="mx-auto max-w-6xl px-6">
        <div className="glass grid grid-cols-2 gap-y-6 rounded-3xl p-6 sm:grid-cols-4">
          {[['5', 'claims checked per text'], ['3', 'evidence sources'], ['1–3', 'cited sentences per page'], ['0.6', 'confidence needed to decide']].map(([n, l]) => (
            <div key={l} className="text-center">
              <div className="font-display text-3xl font-extrabold text-gradient">{n}</div>
              <div className="mt-1 text-xs text-mut sm:text-sm">{l}</div>
            </div>
          ))}
        </div>
      </Reveal>

      {/* How it works */}
      <section id="how" className="mx-auto max-w-6xl scroll-mt-28 px-6 pt-24">
        <Reveal className="glass rounded-[2rem] p-6 sm:p-10">
          <div className="text-center">
            <Pill>Simple process</Pill>
            <h2 className="mt-4 font-display text-3xl font-extrabold sm:text-4xl">How it <span className="text-gradient">works</span></h2>
            <p className="mt-2 text-mut">Three steps from raw text to a verdict you can audit.</p>
          </div>
          <div className="mt-10 grid items-start gap-8 md:grid-cols-[1fr_1.1fr]">
            <ol className="relative space-y-3">
              <span className="absolute top-6 bottom-6 left-[1.85rem] w-px bg-gradient-to-b from-sky-300 via-indigo-300 to-fuchsia-300" aria-hidden="true" />
              {STEPS.map((s, i) => (
                <li key={s.title}>
                  <button onClick={() => setActive(i)} onMouseEnter={() => setActive(i)}
                    className={`relative flex w-full items-start gap-4 rounded-2xl border p-4 text-left transition ${active === i ? 'border-indigo-200 bg-white shadow-lg shadow-indigo-500/10' : 'border-transparent bg-white/50 hover:bg-white/80'}`}>
                    <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-lg text-white transition ${active === i ? 'bg-gradient-brand scale-110' : 'bg-slate-300'}`}>
                      <Icon name={s.icon} className="h-4 w-4" />
                    </span>
                    <span>
                      <span className="block text-[11px] font-semibold tracking-widest text-mut uppercase">Step {i + 1}</span>
                      <span className="block font-display text-lg font-bold">{s.title}</span>
                      <span className={`grid transition-all duration-300 ${active === i ? 'mt-1 grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0'}`}>
                        <span className="overflow-hidden text-sm leading-6 text-mut">{s.text}</span>
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ol>
            <div className="rounded-3xl border border-white bg-white/80 p-5 shadow-xl shadow-indigo-500/10">
              <div className="mb-4 flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full bg-rose-400" /><span className="h-2.5 w-2.5 rounded-full bg-amber-400" /><span className="h-2.5 w-2.5 rounded-full bg-emerald-400" />
                <span className="ml-2 text-xs text-mut">Step {active + 1} · {STEPS[active].title}</span>
              </div>
              <div key={active} className="space-y-2.5">
                {STEPS[active].demo.map((line, i) => (
                  <div key={line} className="animate-fade-up rounded-xl bg-gradient-to-r from-indigo-50 to-violet-50 px-4 py-3 text-sm font-medium text-slate-700"
                    style={{ animationDelay: `${i * 120}ms` }}>{line}</div>
                ))}
              </div>
            </div>
          </div>
        </Reveal>
      </section>

      {/* Features */}
      <section id="features" className="mx-auto max-w-6xl scroll-mt-28 px-6 pt-24">
        <Reveal className="text-center">
          <Pill>Why Verify AI</Pill>
          <h2 className="mt-4 font-display text-3xl font-extrabold sm:text-4xl">Verdicts you can <span className="text-gradient">trace</span></h2>
          <p className="mx-auto mt-2 max-w-xl text-mut">No black box: every label comes with the evidence and the score that produced it.</p>
        </Reveal>
        <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((f, i) => (
            <Reveal key={f.title} delay={i * 70}>
              <div className="glass group h-full rounded-2xl p-6 transition hover:-translate-y-1 hover:shadow-xl">
                <span className="grid h-11 w-11 place-items-center rounded-xl bg-gradient-brand text-white shadow-md shadow-indigo-500/30 transition group-hover:scale-110 group-hover:rotate-3">
                  <Icon name={f.icon} />
                </span>
                <h3 className="mt-4 font-display text-lg font-bold">{f.title}</h3>
                <p className="mt-1.5 text-sm leading-6 text-mut">{f.text}</p>
              </div>
            </Reveal>
          ))}
        </div>
      </section>

      {/* CTA */}
      <section className="mx-auto max-w-6xl px-6 pt-24">
        <Reveal>
          <div className="relative overflow-hidden rounded-[2rem] bg-gradient-brand px-6 py-14 text-center text-white shadow-2xl shadow-indigo-500/30">
            <div className="absolute -top-16 -right-16 h-56 w-56 rounded-full bg-white/10" />
            <div className="absolute -bottom-20 -left-10 h-64 w-64 rounded-full bg-white/10" />
            <h2 className="relative font-display text-3xl font-extrabold sm:text-4xl">Ready to check your first claim?</h2>
            <p className="relative mt-3 text-white/85">Paste a paragraph and get a claim-by-claim verdict in seconds.</p>
            <div className="relative mt-7 flex flex-wrap justify-center gap-3">
              <Link to={start} className="inline-flex items-center gap-2 rounded-xl bg-white px-6 py-3 font-semibold text-brand shadow-lg transition hover:-translate-y-0.5">
                Get started <Icon name="arrow" className="h-4 w-4" />
              </Link>
              {!user && <Link to="/login" className="inline-flex items-center rounded-xl border border-white/60 px-6 py-3 font-semibold transition hover:bg-white/10">I have an account</Link>}
            </div>
          </div>
        </Reveal>
      </section>

      <Footer />
      <ScrollTop />
    </div>
  )
}
