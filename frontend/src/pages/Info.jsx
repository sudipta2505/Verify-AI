import { Link } from 'react-router-dom'
import { Icon, Pill } from '../ui.jsx'

const REPO = 'https://github.com/sudeep05-doc/Verify-AI'
const UPDATED = '20 December 2026'

function Page({ icon, label, title, intro, children }) {
  return (
    <article className="mx-auto max-w-3xl">
      <Pill><Icon name={icon} className="h-3.5 w-3.5" /> {label}</Pill>
      <h1 className="mt-3 font-display text-3xl font-extrabold sm:text-4xl">{title}</h1>
      <p className="mt-2 text-lg text-mut">{intro}</p>
      <div className="mt-8 space-y-6">{children}</div>
    </article>
  )
}

function Section({ title, children }) {
  return (
    <section className="glass rounded-3xl p-6 sm:p-7">
      <h2 className="font-display text-xl font-bold">{title}</h2>
      <div className="mt-3 space-y-3 leading-7 text-slate-700 [&_a]:font-semibold [&_a]:text-brand [&_a]:underline [&_li]:ml-5 [&_li]:list-disc">{children}</div>
    </section>
  )
}

const ext = (href, text) => <a href={href} target="_blank" rel="noopener noreferrer">{text}</a>

export function Methodology() {
  const steps = [
    ['split', 'Split into claims', 'Your text is broken into separate factual statements, so each one is checked on its own.'],
    ['search', 'Find evidence', 'For each claim we search a local copy of English Wikipedia (6.25 million articles), then live Wikipedia, Wikidata and news if needed.'],
    ['scale', 'Weigh the evidence', 'An AI model reads each passage next to the claim and scores whether it supports it, contradicts it, or says nothing about it.'],
    ['shield', 'Give an answer', 'The answer comes from the strongest evidence, and every answer links to the passages it came from.'],
  ]
  return (
    <Page icon="book" label="How we check" title="How Verify AI checks a claim"
      intro="Verify AI doesn't guess from writing style. It looks for real evidence and shows you what it found, so you can check the checker.">
      <div className="grid gap-4 sm:grid-cols-2">
        {steps.map(([icon, title, text], i) => (
          <div key={title} className="glass rounded-2xl p-5">
            <div className="flex items-center gap-3">
              <span className="grid h-10 w-10 place-items-center rounded-xl bg-gradient-brand text-white"><Icon name={icon} className="h-5 w-5" /></span>
              <span className="text-xs font-bold tracking-widest text-brand uppercase">Step {i + 1}</span>
            </div>
            <h3 className="mt-3 font-display text-lg font-bold">{title}</h3>
            <p className="mt-1 text-sm leading-6 text-slate-600">{text}</p>
          </div>
        ))}
      </div>

      <Section title="Where the evidence comes from">
        <ul>
          <li><b>Wikipedia</b>: a full local copy (snapshot of 1 December 2026), plus the live site for newer articles.</li>
          <li><b>Wikidata</b>: structured facts such as dates, capitals and populations, for things that change.</li>
          <li><b>News</b>: headlines from trusted outlets through Google News, for recent events.</li>
          <li><b>Fact-checkers</b>: we look for published fact-checks of the same claim (for example of viral forwards) and link them.</li>
        </ul>
        <p>For a news link, we never use the article's own website as evidence for itself: we cross-check it against other outlets.</p>
      </Section>

      <Section title="How the answer is decided">
        <p>The model is DeBERTa-v3, trained on the MNLI, FEVER and ANLI datasets. For Wikipedia passages we use our own version,
          fine-tuned on FEVER claims with the evidence our system actually finds.</p>
        <ul>
          <li>A claim is <b>supported</b> when at least one passage clearly supports it (60% or more) and none clearly contradicts it.</li>
          <li>It is <b>refuted</b> when a passage clearly contradicts it and none supports it. Both at once: <b>conflicting</b>.</li>
          <li>Passages that say nothing never outvote a passage that supports or refutes.</li>
          <li>Numbers, amounts and dates are also compared directly, because AI models often miss a wrong number.</li>
        </ul>
        <p>The overall answer: <b>Likely REAL</b> when most claims (60%+) are supported and none refuted, <b>Likely FAKE</b> when most are refuted,
          <b> Partly false</b> when there's both, and <b>Can't tell</b> when the evidence isn't strong enough. We prefer saying "Can't tell" to guessing.</p>
      </Section>

      <Section title="Links and images">
        <p><b>News links:</b> we read the article, check its claims (headline first), see whether the headline matches the article's own text,
          and note things like the website, the publication date, satire sites and existing fact-checks.</p>
        <p><b>Images:</b> we read the text in the image with the free Tesseract OCR program and check that text. We can't yet tell whether
          the picture itself is real, edited or AI-made.</p>
      </Section>

      <Section title="How accurate is it?">
        <p>On 500 held-out claims from the FEVER benchmark (never used for tuning), the overall score (macro-F1) is <b>0.66</b>.
          It gives a firm answer for about half of the claims, and when it does, it is right about <b>8 times in 10</b>.
          The rest get "Can't tell".</p>
        <p>Claims about statistics and numbers in politics (the QuanTemp benchmark) are much harder: the score there is <b>0.18</b>,
          mostly because the evidence that comes with those claims rarely settles them.</p>
      </Section>

      <Section title="Limits to keep in mind">
        <ul>
          <li>English works best. Other languages aren't supported yet.</li>
          <li>Very recent news may not be in Wikipedia yet; then we rely on news headlines, which carry less detail.</li>
          <li>Opinions, predictions and jokes can't be fact-checked.</li>
          <li>The answer is a helpful first check, not a final ruling. Always look at the linked evidence.</li>
        </ul>
        <p>See something wrong? Use the 👎 button under any result, or <Link to="/contact">write to us</Link>. The code is open on {ext(REPO, 'GitHub')}.</p>
      </Section>
      <div className="text-center"><Link to="/verify" className="btn-primary"><Icon name="sparkles" className="h-4 w-4" /> Try a check</Link></div>
    </Page>
  )
}

export function Privacy() {
  return (
    <Page icon="shield" label="Privacy" title="Privacy policy" intro={`What Verify AI stores, why, and how to delete it. Last updated ${UPDATED}.`}>
      <Section title="Who runs this site">
        <p>Verify AI is a final-year student project at Brainware University, run by its project team. It is not a company and does not sell data or show ads.</p>
      </Section>
      <Section title="What we store">
        <ul>
          <li><b>Your account</b>: name, email and your password, stored only as a salted scrypt hash (we can never see it).</li>
          <li><b>Your saved checks</b>: the text or link you checked and the result, so you can see them in History. They stay until you delete them or your account.</li>
          <li><b>Images</b>: never stored. Only the text we read from the image is saved with the result.</li>
          <li><b>Feedback</b>: your 👍/👎, any comment, and the text of that check, so we can find and fix wrong answers.</li>
          <li><b>Share links</b>: if you share a result, a copy of that result is public to anyone with the link.</li>
          <li><b>Contact messages</b>: your name, email and message, used only to answer you.</li>
          <li><b>Usage counts</b>: for each check, its kind, time taken and the answer shown, with no text, to keep the site running well.</li>
        </ul>
      </Section>
      <Section title="If you don't have an account">
        <p>Guest checks are not saved to any history. The server keeps a temporary copy for 3 hours so you can rate or share it.
          To limit free checks, we set a guest cookie and count checks per browser and per day per network address (stored only as a one-way hash).</p>
      </Section>
      <Section title="Cookies">
        <ul>
          <li><code>sid</code>: keeps you logged in (14 days).</li>
          <li><code>gid</code>: counts your free guest checks.</li>
        </ul>
        <p>No advertising or tracking cookies, and no analytics services.</p>
      </Section>
      <Section title="Services we contact">
        <p>When our local Wikipedia copy isn't enough, short search phrases taken from your claims are sent to Wikipedia, Wikidata and Google News
          to find evidence. For news links, we fetch the article from its website. Your name and email are never sent to these services.</p>
      </Section>
      <Section title="Keeping data safe and deleting it">
        <ul>
          <li>The site is served over HTTPS. Logins are rate-limited, and password reset links expire after 30 minutes.</li>
          <li>Delete any check from History, or your whole account under Profile &amp; security. Deleting your account removes your checks, feedback and share links.</li>
          <li>Daily backups are kept for 14 days, so deleted data disappears from backups within 14 days.</li>
        </ul>
      </Section>
      <Section title="Questions">
        <p>Use our <Link to="/contact">contact form</Link>, or open an issue on our {ext(`${REPO}/issues`, 'GitHub page')} (please don't post personal details there).</p>
      </Section>
    </Page>
  )
}

export function Terms() {
  return (
    <Page icon="book" label="Terms" title="Terms of use" intro={`The simple rules for using Verify AI. Last updated ${UPDATED}.`}>
      <Section title="What Verify AI is">
        <p>Verify AI is a free student project that checks claims against public evidence using automated methods.
          Its answers are a helpful first check, not professional, legal, medical or financial advice. They can be wrong: always look at the linked evidence.</p>
      </Section>
      <Section title="Using the site">
        <ul>
          <li>Guests get 2 free checks. A free account gives unlimited checks within fair-use limits.</li>
          <li>Don't submit other people's private information, or anything illegal or abusive.</li>
          <li>Don't try to overload, break into or scrape the site. Automated heavy use may be blocked.</li>
          <li>Keep your password to yourself. You're responsible for what happens under your account.</li>
        </ul>
      </Section>
      <Section title="Your content">
        <p>You keep the rights to what you submit. You let us process it to give you an answer and, for feedback you send, to improve the system.
          If you create a share link, you choose to make that result public.</p>
      </Section>
      <Section title="No guarantees">
        <p>The site is provided as it is, without any warranty. It may be unavailable at times (it runs on the project team's own computer)
          and we may change or end it. We're not responsible for decisions made based on its answers.</p>
      </Section>
      <Section title="Changes">
        <p>We may update these terms; the date above shows the latest version. See also our <Link to="/privacy">privacy policy</Link>.</p>
      </Section>
    </Page>
  )
}
