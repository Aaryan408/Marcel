import { Check, Circle, Eye, EyeOff, Moon, Sun } from 'lucide-react'
import { AnimatePresence, motion, MotionConfig } from 'motion/react'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { api, ApiError, type User } from './api'
import Logo from './Logo'
import { useTheme } from './hooks'

type Field = 'name' | 'email' | 'password' | 'confirm'
type Mode = 'login' | 'signup' | 'forgot' | 'reset'
const EMPTY = { name: '', email: '', password: '', confirm: '' }
const EMAIL = /^[a-z0-9._%+'-]+@([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$/i
const RULES: [string, (p: string) => boolean][] = [
  ['8 characters or more', (p) => p.length >= 8 && p.length <= 128],
  ['A letter', (p) => /\p{L}/u.test(p)],
  ['A number', (p) => /\d/.test(p)],
]
const ORDER: Record<Mode, Field[]> = { login: ['email', 'password'], signup: ['name', 'email', 'password', 'confirm'], forgot: ['email'], reset: ['password', 'confirm'] }
const TITLE: Record<Mode, string> = { login: 'Log in to Marcel', signup: 'Create your account', forgot: 'Reset your password', reset: 'Choose a new password' }
const GO: Record<Mode, [string, string]> = { login: ['Log in', 'Logging in…'], signup: ['Create account', 'Creating your account…'], forgot: ['Email me a link', 'Sending the email…'], reset: ['Save the new password', 'Saving…'] }
const post = <T,>(path: string, body: unknown) => api<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

/** The same rules run again on the server. */
function check(mode: Mode, f: Field, v: typeof EMPTY): string {
  const x = v[f]
  if (f === 'name') return !x.trim() ? 'Enter your name.' : x.trim().length < 2 || x.trim().length > 60 ? 'Use 2 to 60 characters.' : ''
  if (f === 'email') return !x.trim() ? 'Enter your email address.' : !EMAIL.test(x.trim()) || x.includes('..') || x.trim().length > 254 ? 'Enter a valid email address, such as name@company.com.' : ''
  if (f === 'confirm') return !x ? 'Enter the password again.' : x !== v.password ? 'The two passwords do not match.' : ''
  if (!x) return 'Enter your password.'
  if (mode === 'login') return ''
  if (x.length > 128) return 'Use 128 characters or fewer.'
  if (x.toLowerCase() === v.email.trim().toLowerCase()) return 'The password cannot be your email address.'
  return RULES.every(([, ok]) => ok(x)) ? '' : 'The password does not meet every rule below.'
}

export default function Auth({ onDone, notice, onContinue }: { onDone: (u: User) => void; notice: string; onContinue?: () => void }) {
  const [token] = useState(() => /^#\/reset\/(.+)$/.exec(location.hash)?.[1] ?? '')
  const [mode, setMode] = useState<Mode>(token ? 'reset' : location.hash === '#/signup' ? 'signup' : 'login')
  const [v, setV] = useState(EMPTY)
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({})
  const [failed, setFailed] = useState('')
  const [told, setTold] = useState<ReactNode>(null)
  const [busy, setBusy] = useState(false)
  const [shown, setShown] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const theme = useTheme()
  const signup = mode === 'signup'
  const newPassword = signup || mode === 'reset'

  // Links from an email. The secret part leaves the address bar at once, and each link works once.
  useEffect(() => {
    const verify = /^#\/verify\/(.+)$/.exec(location.hash)?.[1]
    if (verify || token) history.replaceState(null, '', '#/login')
    if (verify) post<{ email: string }>('/auth/verify', { token: verify }).then((r) => { setTold('Your email is confirmed.'); setV({ ...EMPTY, email: r.email }) }).catch((e) => setFailed(e.message))
  }, [token])

  const change = (f: Field, x: string) => {
    const next = { ...v, [f]: x }
    setV(next)
    setFailed('')
    // An error disappears as soon as it is fixed, but a new one waits until the field is left.
    setErrors((e) => ({ ...e, ...(e[f] && { [f]: check(mode, f, next) }), ...(f === 'password' && e.confirm && { confirm: check(mode, 'confirm', next) }) }))
  }
  const leave = (f: Field) => { if (v[f]) setErrors((e) => ({ ...e, [f]: check(mode, f, v) })) }
  const focus = (f: Field) => (form.current?.elements.namedItem(f) as HTMLInputElement | null)?.focus()
  const swap = (m: Mode) => { setMode(m); setTold(null); setErrors({}); setFailed(''); setV((x) => ({ ...x, password: '', confirm: '' })); setShown(false) }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    const found = Object.fromEntries(ORDER[mode].map((f) => [f, check(mode, f, v)]).filter(([, m]) => m)) as Partial<Record<Field, string>>
    setErrors(found)
    setFailed('')
    const first = ORDER[mode].find((f) => found[f])
    if (first) return focus(first)
    setBusy(true)
    try {
      if (mode === 'login') return onDone(await post<User>('/auth/login', { email: v.email, password: v.password }))
      if (mode === 'forgot') {
        const { mailbox } = await post<{ mailbox: string | null }>('/auth/forgot', { email: v.email })
        setTold(<>We sent a link to {v.email.trim()}. It works for 30 minutes.{mailbox && <> This copy of Marcel has no mail server, so <a href={mailbox} target="_blank" rel="noreferrer">open the test mailbox</a> to read it.</>}</>)
        return setBusy(false)
      }
      let email: string, text = 'Your password is changed. Log in with the new one.'
      if (mode === 'reset') email = (await post<{ email: string }>('/auth/reset', { token, password: v.password })).email
      else {
        const u = await post<User & { must_confirm: boolean; sent: boolean }>('/auth/signup', { name: v.name, email: v.email, password: v.password })
        email = u.email
        text = !u.must_confirm ? 'Your account is ready. Enter your password to log in.' : u.sent ? `Your account is ready. Open the link we sent to ${email}, then log in.` : 'Your account is ready, but the email could not be sent. Log in to get a new one.'
      }
      swap('login')
      setV({ ...EMPTY, email })
      setTold(text)
      setBusy(false)
      focus('password')
    } catch (x) {
      setBusy(false)
      const f = x instanceof ApiError ? (x.field as Field | undefined) : undefined
      if (f) { setErrors({ [f]: (x as Error).message }); focus(f) } else setFailed((x as Error).message)
    }
  }

  const input = (f: Field, label: string, type: string, autoComplete: string, extra?: string) => (
    <div className="field">
      <label htmlFor={f}>{label}</label>
      <div className="relative">
        <input id={f} name={f} type={type} value={v[f]} autoComplete={autoComplete} onChange={(e) => change(f, e.target.value)} onBlur={() => leave(f)}
          aria-invalid={!!errors[f]} aria-describedby={[errors[f] && `${f}-error`, extra].filter(Boolean).join(' ') || undefined} aria-required="true" autoCapitalize={f === 'name' ? 'words' : 'none'} spellCheck={false} />
        {f === 'password' && <button type="button" className="icon peek" onClick={() => setShown(!shown)} aria-pressed={shown} aria-label="Show the password">{shown ? <EyeOff size={17} aria-hidden /> : <Eye size={17} aria-hidden />}</button>}
      </div>
      {errors[f] && <p className="field-error" id={`${f}-error`}>{errors[f]}</p>}
    </div>
  )

  return (
    <MotionConfig reducedMotion="user">
      <div className="auth">
        <main className="auth-form">
          <div className="flex items-center justify-between">
            <span className="brand"><Logo size={44} busy={busy} />Marcel</span>
            <button className="icon" onClick={theme.toggle} aria-label={theme.dark ? 'Use the light theme' : 'Use the dark theme'}>{theme.dark ? <Sun size={18} /> : <Moon size={18} />}</button>
          </div>
          <div className="auth-body">
            <h1>{TITLE[mode]}</h1>
            {(mode === 'login' || signup) && <div className="auth-switch" role="group" aria-label="Log in or sign up">
              {(['login', 'signup'] as Mode[]).map((m) => <button key={m} type="button" aria-pressed={mode === m} onClick={() => mode !== m && swap(m)}>
                {mode === m && <motion.i layoutId="auth-here" transition={{ type: 'spring', bounce: 0.15, duration: 0.45 }} />}<span>{m === 'login' ? 'Log in' : 'Sign up'}</span></button>)}
            </div>}
            {mode === 'forgot' && !told && <p className="muted">Enter your email. We will send a link to choose a new password.</p>}
            {(told || notice && mode === 'login') && !failed && <p className="notice" role="status">{told || notice}</p>}
            {onContinue && !busy && mode !== 'reset' && <button type="button" className="btn" onClick={onContinue}>Continue to Marcel</button>}
            {failed && <p className="notice error" role="alert">{failed}</p>}
            <form ref={form} onSubmit={submit} noValidate>
              <AnimatePresence initial={false}>{signup && <motion.div key="name" className="reveal" initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.24 }}>{input('name', 'Name', 'text', 'name')}</motion.div>}</AnimatePresence>
              {mode !== 'reset' && input('email', 'Email', 'email', signup ? 'email' : 'username')}
              {mode !== 'forgot' && input('password', mode === 'reset' ? 'New password' : 'Password', shown ? 'text' : 'password', newPassword ? 'new-password' : 'current-password', newPassword ? 'rules' : undefined)}
              {mode === 'login' && <p className="forgot"><button type="button" className="link" onClick={() => swap('forgot')}>Forgot your password?</button></p>}
              <AnimatePresence initial={false}>{newPassword && <motion.div key="more" className="reveal" initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.24 }}>
                <ul className="rules" id="rules">{RULES.map(([label, ok]) => { const met = ok(v.password); return <li key={label} className={met ? 'met' : ''}>{met ? <Check size={15} aria-hidden /> : <Circle size={15} aria-hidden />}{label}<span className="sr">{met ? ', done' : ', still needed'}</span></li> })}</ul>
                {input('confirm', 'Password again', shown ? 'text' : 'password', 'new-password')}
              </motion.div>}</AnimatePresence>
              <button className="primary auth-go" disabled={busy}>{GO[mode][busy ? 1 : 0]}</button>
              {(mode === 'forgot' || mode === 'reset') && <p className="forgot"><button type="button" className="link" onClick={() => swap(mode === 'reset' ? 'forgot' : 'login')}>{mode === 'reset' ? 'Ask for a new link' : 'Back to log in'}</button></p>}
            </form>
          </div>
        </main>
        <Proof />
      </div>
    </MotionConfig>
  )
}

/** What the product does, shown with a real answer from Alphabet's 10-K for 2022, page 74. */
function Proof() {
  const rows = [['Goodwill', '22,956', '28,960'], ['Other non-current assets', '5,361', '6,623'], ['Total assets', '$ 359,268', '$ 365,264']]
  return (
    <aside className="proof" aria-label="Example of an answer with its source">
      <div className="proof-in">
        <p className="proof-q">What were Alphabet’s total assets in 2022?</p>
        <p className="proof-a">Alphabet Inc. reported total assets of $365,264 million as of December 31, 2022. <b>1</b></p>
        <div className="proof-page">
          <p>Alphabet Inc.<br />CONSOLIDATED BALANCE SHEETS<br /><small>(in millions)</small></p>
          <table><thead><tr><th><span className="sr">Item</span></th><th>2021</th><th>2022</th></tr></thead><tbody>{rows.map(([a, b, c], i) => <tr key={a} className={i === 2 ? 'hit' : ''}><td>{a}</td><td>{b}</td><td>{i === 2 ? <motion.span initial={{ backgroundSize: '0% 100%' }} animate={{ backgroundSize: '100% 100%' }} transition={{ delay: 0.5, duration: 0.6, ease: 'easeOut' }}>{c}</motion.span> : c}</td></tr>)}</tbody></table>
        </div>
        <p className="proof-note">Every number in an answer links to the cell it came from.</p>
      </div>
    </aside>
  )
}
