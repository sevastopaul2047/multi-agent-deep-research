import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowRight, ChevronDown, History, LockKeyhole, X, Check } from 'lucide-react'
import { api, errorMessage, finished, stages } from './api'
import type { Config, Limits, Mode, Session } from './api'
import { Composer } from './Composer'
import { Workspace } from './Workspace'
import './styles.css'

function App() {
  const [config, setConfig] = useState<Config | null>(null)
  const [token, setToken] = useState('')
  const [local, setLocal] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [session, setSession] = useState<Session | null>(null)
  const [history, setHistory] = useState<Session[]>([])
  const [mode, setMode] = useState<Mode>('demo')
  const [menu, setMenu] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  const running = session && !finished(session.state)
  const shownMode = session?.mode ?? mode

  async function connect(key: string) {
    setBusy(true)
    setError('')
    try {
      const settings = await api<Config>(key, '/api/config')
      const sessions = await api<Session[]>(key, '/api/sessions')
      setToken(key)
      setConfig(settings)
      setHistory(sessions)
      setSession(sessions.find((s) => !finished(s.state)) ?? null)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  async function initialize() {
    setError('')
    setLoading(true)
    try {
      const health = await api<{ local_demo: boolean }>('', '/health')
      setLocal(health.local_demo)
      if (health.local_demo) {
        const data = await api<{ token: string }>('', '/api/local-demo', {})
        await connect(data.token)
      }
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setLoading(false)
    }
  }
  useEffect(() => {
    void initialize()
  }, [])
  function home() {
    setError('')
    setMenu(false)
    setSession(null)
    window.scrollTo(0, 0)
  }
  async function start(topic: string, limits: Limits) {
    setBusy(true)
    setError('')
    try {
      const next = await api<Session>(token, '/api/sessions', { mode, topic, limits })
      setSession(next)
      window.scrollTo(0, 0)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  async function showHistory() {
    setError('')
    try {
      setHistory(await api<Session[]>(token, '/api/sessions'))
      dialog.current?.showModal()
    } catch (err) {
      setError(errorMessage(err))
    }
  }
  return (
    <>
      <header>
        <div className="nav row">
          <div className="brand">
            <img src="/mark.svg" alt="" />
            Fieldnotes
          </div>
          {config && (
            <nav>
              <button
                className="text-btn history"
                aria-label="History"
                disabled={!!running}
                onClick={showHistory}
              >
                <History />
                <span>History</span>
              </button>
              <div className="divider" />
              <div
                className="switch"
                onKeyDown={(e) => {
                  if (e.key === 'Escape') setMenu(false)
                }}
                onBlur={(event) => {
                  if (!event.currentTarget.contains(event.relatedTarget)) setMenu(false)
                }}
              >
                <button
                  className={`mode ${shownMode}`}
                  aria-expanded={menu}
                  disabled={!!running}
                  onClick={() => setMenu(!menu)}
                >
                  <i />
                  {shownMode === 'demo' ? 'Offline demo' : 'Live research'}
                  <ChevronDown />
                </button>
                {menu && (
                  <div className="mode-list panel">
                    {(['demo', 'live'] as const).map((value) => (
                      <button
                        key={value}
                        disabled={value === 'live' && !config.live}
                        onClick={() => {
                          setMode(value)
                          home()
                        }}
                      >
                        <span>
                          {value === 'demo' ? 'Offline demo' : 'Live research'}
                          {value === shownMode && <Check />}
                        </span>
                        <small>
                          {value === 'demo'
                            ? 'Simulated models and web sources'
                            : config.live
                              ? 'Uses your server’s providers. May incur charges.'
                              : 'Unavailable · live providers not configured'}
                        </small>
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {!local && (
                <button
                  className="icon"
                  title="Lock workspace"
                  aria-label="Lock workspace"
                  onClick={() => {
                    home()
                    setConfig(null)
                    setToken('')
                    setHistory([])
                    setMode('demo')
                  }}
                >
                  <LockKeyhole />
                </button>
              )}
            </nav>
          )}
        </div>
      </header>
      {error && (
        <div role="alert" className="error">
          {error}{' '}
          {local && !config && (
            <button className="text-btn" onClick={initialize}>
              Retry
            </button>
          )}
        </div>
      )}
      {loading ? (
        <main className="loading" role="status">
          Opening workspace…
        </main>
      ) : !config ? (
        <main className="gate appear">
          <img className="login-art" src="/valley.webp" alt="" />
          <form
            className="panel"
            onSubmit={(e) => {
              e.preventDefault()
              const field = e.currentTarget.elements.namedItem('key') as HTMLInputElement
              void connect(field.value.trim())
              field.value = ''
            }}
          >
            <h1>Open your workspace</h1>
            <p>
              Enter your application access token. It stays in memory only until you lock or reload this
              page.
            </p>
            <label>
              Access token
              <input name="key" type="password" autoComplete="off" required />
            </label>
            <button className="primary" disabled={busy}>
              Continue <ArrowRight />
            </button>
          </form>
        </main>
      ) : session ? (
        <Workspace key={session.id} session={session} token={token} update={setSession} home={home} />
      ) : (
        <Composer key={mode} mode={mode} config={config} busy={busy} start={start} />
      )}
      <dialog ref={dialog} aria-labelledby="history-title" className="panel">
        <div className="row">
          <h2 id="history-title">Session history</h2>
          <button onClick={() => dialog.current?.close()} className="icon" aria-label="Close history">
            <X />
          </button>
        </div>
        {!history.length && <p>Your research sessions will appear here.</p>}
        {history.map((job) => (
          <button
            className="history-row"
            key={job.id}
            onClick={() => {
              dialog.current?.close()
              setSession(job)
              setMode(job.mode)
              window.scrollTo(0, 0)
            }}
          >
            <span>
              {job.topic}
              <small>
                {job.mode === 'demo' ? 'Demo' : 'Live'} · {stages[job.state]}
              </small>
            </span>
            <ArrowRight />
          </button>
        ))}
      </dialog>
    </>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
