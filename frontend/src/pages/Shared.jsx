import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, when } from '../api'
import Result from '../Result.jsx'
import { Icon } from '../ui.jsx'

export default function Shared() {
  const { token } = useParams()
  const [r, setR] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api(`/shared/${encodeURIComponent(token)}`).then(setR).catch(e => setError(e.message))
  }, [token])

  if (error) return (
    <div className="glass mx-auto max-w-lg rounded-3xl p-10 text-center">
      <h1 className="font-display text-2xl font-bold">Result not found</h1>
      <p className="mt-2 text-mut">{error}</p>
      <Link to="/verify" className="btn-primary mt-6">Check a claim yourself</Link>
    </div>
  )
  if (!r) return <div className="h-40 rounded-3xl skeleton" />

  return (
    <div className="pb-10">
      <div className="glass flex flex-wrap items-center gap-3 rounded-2xl p-4">
        <Icon name="share" className="h-5 w-5 text-brand" />
        <div className="min-w-0 flex-1 text-sm">
          <div className="font-semibold">Someone shared this Verify AI result with you</div>
          <div className="text-mut">Checked {when(r.created)}. Facts can change, so check again for the latest sources.</div>
        </div>
        <Link to="/verify" className="btn-primary !py-2 text-sm"><Icon name="sparkles" className="h-4 w-4" /> Check your own claim</Link>
      </div>
      {r.text && (
        <blockquote className="mt-6 rounded-2xl border border-line bg-white p-5 text-[15px] leading-7 break-words whitespace-pre-wrap">
          {r.text}
        </blockquote>
      )}
      <Result r={r} />
    </div>
  )
}
