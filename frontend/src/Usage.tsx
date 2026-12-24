import { useEffect, useState } from 'react'
import { api, plural, seconds } from './api'

type Metrics = {
  models: { model: string; used_today: number; daily_limit: number; resets_at: string; blocked: { until: string; reason: string } | null }[]
  calls: { purpose: string; calls: number; tokens_in: number; tokens_out: number; avg_ms: number; failures: number; cached: number }[]
  stages: { stage: string; attempts: number; failures: number; avg_ms: number | null }[]
  queries: { id: string; question: string; outcome: string | null; status: string; ms: number | null; tokens: number; calls: number; failures: number }[]
}
const pct = (a: number, b: number) => (b ? `${((a / b) * 100).toFixed(1)}%` : '0%')
const PURPOSE: Record<string, string> = { plan: 'Understand question', write: 'Write answer', check: 'Check meaning', repair: 'Correct answer', profile: 'Identify document', vision: 'Read figures' }
const STAGE: Record<string, string> = { extract: 'Read page', structure: 'Build tables', embed: 'Index batch', profile: 'Identify document', vision: 'Read figures' }

export default function Usage() {
  const [m, setM] = useState<Metrics | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const load = () => api<Metrics>('/metrics').then((x) => { setM(x); setError('') }).catch((e) => setError(e.message))
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])
  const done = m?.queries.filter((q) => q.status === 'done') ?? []
  return (
    <main className="page">
      <div className="flex flex-wrap items-baseline gap-4"><h1>Usage</h1></div>
      {error && <p className="notice error" role="alert">{error}</p>}
      {!m ? !error && <p className="muted">Loading…</p> : <>
        <h2>AI quota today</h2>
        <div className="scroll-x"><table className="list"><thead><tr><th>Model</th><th>Requests used</th><th>State</th></tr></thead><tbody>{m.models.map((x) => <tr key={x.model}><td>{x.model.slice(x.model.indexOf(':') + 1).split('/').pop()}<small>Gemini{/@(\d)/.exec(x.model)?.[1] && `, key ${/@(\d)/.exec(x.model)![1]}`}</small></td>
          <td><div className="bar" aria-hidden="true"><i style={{ width: `${Math.min(100, (x.used_today / x.daily_limit) * 100)}%` }} /></div>{x.used_today} of {x.daily_limit} (our configured limit)</td>
          <td>{x.blocked ? `Paused until ${new Date(x.blocked.until).toLocaleTimeString()}: ${x.blocked.reason}` : x.used_today >= x.daily_limit ? `Limit reached. Resets ${new Date(x.resets_at).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' })}` : 'Available'}</td></tr>)}</tbody></table></div>
        <h2>AI calls by everyone, since the start</h2>
        <div className="scroll-x"><table className="list"><thead><tr><th>Purpose</th><th className="r">Calls</th><th className="r">Tokens in</th><th className="r">Tokens out</th><th className="r">Average time</th><th className="r">Failure rate</th><th className="r">From cache</th></tr></thead>
          <tbody>{m.calls.map((c) => <tr key={c.purpose}><td>{PURPOSE[c.purpose] ?? c.purpose}</td><td className="r">{c.calls}</td><td className="r">{c.tokens_in.toLocaleString()}</td><td className="r">{c.tokens_out.toLocaleString()}</td><td className="r">{seconds(c.avg_ms)}</td><td className="r">{pct(c.failures, c.calls)}</td><td className="r">{c.cached}</td></tr>)}</tbody></table></div>
        <h2>Ingestion</h2>
        <div className="scroll-x"><table className="list"><thead><tr><th>Step</th><th className="r">Attempts</th><th className="r">Average time</th><th className="r">Failed or delayed</th></tr></thead>
          <tbody>{m.stages.map((s) => <tr key={s.stage}><td>{STAGE[s.stage] ?? s.stage}</td><td className="r">{s.attempts}</td><td className="r">{s.avg_ms === null ? '' : seconds(s.avg_ms)}</td><td className="r">{pct(s.failures, s.attempts)}</td></tr>)}</tbody></table></div>
        <h2>Your questions</h2>
        {done.length > 0 && <p className="muted">Last {plural(done.length, 'question')}: {done.filter((q) => !q.calls).length} used no AI, {Math.round(done.reduce((n, q) => n + q.tokens, 0) / done.length).toLocaleString()} tokens on average.</p>}
        <div className="scroll-x"><table className="list"><thead><tr><th>Question</th><th>Outcome</th><th className="r">Time</th><th className="r">Tokens</th><th className="r">AI calls</th><th className="r">Failed calls</th></tr></thead>
          <tbody>{m.queries.map((q) => <tr key={q.id}><td><a href={`#/ask/${q.id}`}>{q.question}</a></td><td>{q.outcome ?? q.status}</td><td className="r">{q.ms ? seconds(q.ms) : ''}</td><td className="r">{q.tokens.toLocaleString()}</td><td className="r">{q.calls}</td><td className="r">{q.failures}</td></tr>)}</tbody></table></div>
      </>}
    </main>
  )
}
