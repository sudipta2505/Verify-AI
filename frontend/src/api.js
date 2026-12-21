export async function api(path, method = 'GET', body) {
  const r = await fetch('/api' + path, {
    method, credentials: 'same-origin',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  })
  const isJson = /application\/json|\+json/i.test(r.headers.get('content-type') || '')
  let d = {}
  let validJson = false
  if (isJson) {
    try { d = await r.json(); validJson = true } catch { /* malformed JSON falls back to the HTTP status */ }
  }
  if (!r.ok) {
    const m = Array.isArray(d.detail) ? d.detail[0].msg : d.detail
    const fallback = validJson ? 'Something went wrong.' : `Request failed with HTTP ${r.status}.`
    const e = new Error(m || fallback); e.status = r.status; throw e
  }
  return d
}
export const pct = x => Math.round(x * 100) + '%'
export const tone = p => (p >= 0.7 ? 'text-bad' : p <= 0.3 ? 'text-ok' : 'text-warn')
export const when = t => new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
