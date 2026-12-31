import { Fragment, useEffect, useState } from 'react'
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Clock3,
  Download,
  FileText,
  LoaderCircle,
  PencilLine,
  X,
} from 'lucide-react'
import { api, clock, downloadReport, errorMessage, finished, hasReport, stages } from './api'
import type { Events, RecordEvent, Session } from './api'
import { Markdown } from './Markdown'

const notes: Record<string, string> = {
  planning: 'Preparing a focused web research plan for your approval.',
  researching: 'Collecting and checking sources within the remaining budget.',
  reviewing_evidence: 'Looking for gaps in the evidence before writing.',
  synthesizing: 'Drafting the report and checking its citations.',
}
const explanations: Record<string, string> = {
  time_limit: 'The session reached its time limit.',
  timeout: 'A request or plan review timed out.',
  no_evidence: 'No usable evidence was found. Review the activity and try a narrower question.',
  invalid_citations: 'The draft cited unknown or missing sources. No report was published.',
  authentication: 'The provider rejected the server credentials.',
  invalid_request: 'The provider did not accept this request. Check model and tool compatibility.',
  output_limit: 'The model ran out of output tokens. Check the server token limits.',
  reasoning_only: 'The model returned no visible answer. Check the model and token limits.',
  missing_executable: 'The server could not start Firecrawl. Check the Node installation.',
}
function activity(e: RecordEvent) {
  const names: Record<string, string> = {
    planner: 'Planning',
    splitter: 'Question breakdown',
    researcher: 'Researcher',
    coordinator: 'Evidence review',
    synthesis: 'Synthesis',
    firecrawl_search: 'Web search',
    firecrawl_scrape: 'Page read',
    mcp: 'Firecrawl',
  }
  const label = names[e.stage] ?? e.stage
  if (e.status === 'retry') return `${label} · retrying`
  if (e.status === 'cache_hit') return `${label} · cached`
  if (e.status === 'error' || e.status === 'failed' || e.status === 'stopped')
    return `${label} · ${e.error?.replaceAll('_', ' ')}`
  if (e.stage === 'task' && e.status === 'started')
    return e.round ? `Follow-up · round ${e.round}` : 'Research started'
  if (e.stage === 'task' && e.status === 'completed') return 'Finding validated'
  if (e.status === 'final_turn') return 'Final answer · tools off'
  if (e.status === 'recovered') return 'Source excerpts recovered'
  if (e.stage === 'decision') return e.status === 'more' ? 'Follow-up requested' : 'Review complete'
  if (e.stage === 'approval') return `Plan ${e.status}`
  if (e.stage === 'session' && e.status !== 'started') return `Session ${e.status}`
  if (names[e.stage] && ['started', 'completed', 'ready'].includes(e.status) && e.stage !== 'researcher')
    return `${label} · ${e.status}`
  return ''
}

function Activity({ session, events }: { session: Session; events: RecordEvent[] }) {
  const [all, setAll] = useState(false)
  const summary = events.at(-1)?.summary
  const rows = events
    .map((e) => ({ e, text: activity(e) }))
    .filter((x) => x.text)
    .reverse()
  const count = (stage: string) =>
    events.filter((e) => e.status === 'started' && e.stage === stage).length
  return (
    <aside className="activity panel">
      <div className="row">
        <h2>Activity</h2>
        <span className="clock">
          <Clock3 />
          {clock(session.elapsed)}
        </span>
      </div>
      <dl className="counts">
        <dt>Model calls</dt>
        <dd>
          {session.model_calls} / {session.limits.model_calls}
        </dd>
        <dt>Tool calls</dt>
        <dd>
          {session.tool_calls} / {session.limits.tool_calls}
        </dd>
        <dt>Searches · Scrapes</dt>
        <dd>
          {count('firecrawl_search')} · {count('firecrawl_scrape')}
        </dd>
        <dt>Follow-up rounds</dt>
        <dd>
          {session.rounds} / {session.limits.additional_rounds}
        </dd>
      </dl>
      <ul className="timeline">
        {(all ? rows : rows.slice(0, 6)).map(({ e, text }, i) => (
          <li key={i} className={e.error ? 'warn' : ''}>
            <span>{text}</span>
            {e.task_id && <small>{e.task_id.toUpperCase()}</small>}
          </li>
        ))}
      </ul>
      {rows.length > 6 && (
        <button className="text-btn" onClick={() => setAll(!all)}>
          {all ? 'Show less' : 'Show all activity'}
        </button>
      )}
      {summary && (
        <details className="stats">
          <summary>Session summary</summary>
          <dl className="counts">
            <dt>Cache hits / misses</dt>
            <dd>
              {summary.cache_hits} / {summary.cache_misses}
            </dd>
            <dt>Retries</dt>
            <dd>{summary.retries}</dd>
            {summary.usage_samples > 0 && (
              <>
                <dt>Reported input tokens</dt>
                <dd>{summary.input_tokens?.toLocaleString() ?? '—'}</dd>
                <dt>Reported output tokens</dt>
                <dd>{summary.output_tokens?.toLocaleString() ?? '—'}</dd>
              </>
            )}
          </dl>
          <small>
            {summary.usage_samples
              ? `Usage returned for ${summary.usage_samples} of ${session.model_calls} model attempts.`
              : 'No token usage reported.'}
          </small>
          <h3>Time by stage</h3>
          <dl className="counts">
            {Object.entries(summary.stage_ms).map(([key, ms]) => (
              <Fragment key={key}>
                <dt>{key.replace('firecrawl_', 'Web ')}</dt>
                <dd>{(ms / 1000).toFixed(2)} s</dd>
              </Fragment>
            ))}
          </dl>
          <small>Completed attempts and approval time, excluding setup and retry delays.</small>
        </details>
      )}
    </aside>
  )
}

type Props = { session: Session; token: string; update: (s: Session) => void; home: () => void }
export function Workspace({ session: s, token, update, home }: Props) {
  const [events, setEvents] = useState<RecordEvent[]>([])
  const [report, setReport] = useState('')
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState('')
  const [busy, setBusy] = useState(false)
  const [edit, setEdit] = useState<string | null>(null)
  const [refresh, setRefresh] = useState(0)
  const path = `/api/sessions/${s.id}`
  const done = finished(s.state)
  const waiting = s.state === 'awaiting_approval'
  const ready = hasReport(s.state)

  useEffect(() => {
    let stopped = false,
      timer: number | undefined,
      after = 0
    async function poll() {
      try {
        const current = await api<Session>(token, path)
        const records = await api<Events>(token, `${path}/events?after=${after}`)
        if (stopped) return
        if (after === 0) setEvents(records.events)
        else if (records.events.length) setEvents((prev) => [...prev, ...records.events])
        after = records.next
        update(current)
        setPollError('')
        if (hasReport(current.state)) {
          const result = await api<{ markdown: string }>(token, `${path}/report`)
          if (!stopped) setReport(result.markdown)
        }
        if (!finished(current.state) && !stopped) timer = window.setTimeout(poll, 650)
      } catch (e) {
        if (!stopped) setPollError(errorMessage(e))
      }
    }
    void poll()
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [path, token, refresh, update])

  async function act(action: 'approve' | 'edit' | 'reject' | 'cancel' | 'download') {
    setBusy(true)
    setError('')
    try {
      if (action === 'download') {
        await downloadReport(token, s.id)
        return
      }
      const next = await api<Session>(
        token,
        `${path}/${action === 'cancel' ? 'cancel' : 'plan'}`,
        action === 'cancel' ? {} : { action, ...(action === 'edit' && { plan: edit }) },
      )
      update(next)
      setEdit(null)
      setRefresh((n) => n + 1)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <main className="workspace appear">
      <div className="row stage-row">
        <span className={`stage ${s.state}`} role="status" key={s.state}>
          {waiting ? (
            <FileText />
          ) : !done ? (
            <LoaderCircle className="spinner" />
          ) : s.state === 'completed' ? (
            <CheckCircle2 />
          ) : (
            <AlertCircle />
          )}
          {stages[s.state]}
        </span>
        {done ? (
          <button className="text-btn" onClick={home}>
            <ArrowLeft />
            New research
          </button>
        ) : (
          <button className="text-btn" disabled={busy} onClick={() => act('cancel')}>
            <X />
            Cancel session
          </button>
        )}
      </div>
      <h1>{s.topic}</h1>
      {s.mode === 'demo' && (
        <p className="demo-reminder">Offline demo · Simulated research and sources</p>
      )}
      {pollError && (
        <div className="error" role="alert">
          {pollError}{' '}
          <button className="text-btn" onClick={() => setRefresh((n) => n + 1)}>
            Retry
          </button>
        </div>
      )}
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      <div className="work-grid">
        <div className="column">
          {waiting && (
            <section className="panel review appear">
              <div className="row">
                <h2>Review the plan</h2>
                {edit === null && (
                  <button
                    className="text-btn"
                    onClick={() => {
                      setError('')
                      setEdit(s.plan)
                    }}
                  >
                    <PencilLine />
                    Edit
                  </button>
                )}
              </div>
              {edit !== null ? (
                <>
                  <textarea
                    aria-label="Edit research plan"
                    maxLength={600}
                    autoFocus
                    rows={5}
                    value={edit}
                    onChange={(e) => setEdit(e.target.value)}
                  />
                  <small>Keep it concise and limited to public web search and page reading.</small>
                  <div className="actions">
                    <button
                      className="text-btn"
                      onClick={() => {
                        setEdit(null)
                        setError('')
                      }}
                    >
                      Discard edits
                    </button>
                    <button
                      disabled={!edit.trim() || busy}
                      className="primary"
                      onClick={() => act('edit')}
                    >
                      Save changes <Check />
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <Markdown text={s.plan || ''} />
                  <small>Waiting for your approval. Review time counts toward the session limit.</small>
                  <div className="actions">
                    <button className="text-btn" disabled={busy} onClick={() => act('reject')}>
                      Reject plan
                    </button>
                    <button className="primary" disabled={busy} onClick={() => act('approve')}>
                      Approve plan <ArrowRight />
                    </button>
                  </div>
                </>
              )}
            </section>
          )}
          {ready && (
            <section className="panel report appear">
              <div className="row">
                <h2>Research report</h2>
                <button className="secondary" disabled={busy || !report} onClick={() => act('download')}>
                  <Download />
                  Markdown
                </button>
              </div>
              {report ? <Markdown text={report} /> : <p role="status">Loading report…</p>}
            </section>
          )}
          {!ready && done && (
            <section className="panel">
              <h2>{stages[s.state]}</h2>
              <p>
                {s.state === 'failed'
                  ? explanations[s.error ?? ''] ||
                    `Research stopped: ${(s.error ?? 'unknown error').replaceAll('_', ' ')}.`
                  : 'Research stopped. No report was created.'}
              </p>
            </section>
          )}
          {!waiting && !ready && !done && (
            <section className="panel current" key={s.state}>
              <h2>{stages[s.state]}</h2>
              <p>{notes[s.state]}</p>
            </section>
          )}
          {s.tasks.length > 0 && (
            <section className="panel tasks">
              <div className="row">
                <h2>Research tasks</h2>
                <small>
                  {s.tasks.filter((t) => t.status === 'completed').length} of {s.tasks.length} complete
                </small>
              </div>
              {s.tasks.map((t) => (
                <div className="task" key={t.id}>
                  <span>{t.id.toUpperCase()}</span>
                  <div>
                    {t.question}
                    <small>
                      {t.status}
                      {t.error && ` · ${t.error.replaceAll('_', ' ')}`}
                    </small>
                  </div>
                  {t.status === 'completed' ? (
                    <CheckCircle2 />
                  ) : t.status === 'active' ? (
                    <LoaderCircle className="spinner" />
                  ) : (
                    <AlertCircle />
                  )}
                </div>
              ))}
            </section>
          )}
          {!waiting && s.plan && (
            <details className="panel plan">
              <summary>Research plan</summary>
              <Markdown text={s.plan} />
            </details>
          )}
        </div>
        <Activity events={events} session={s} />
      </div>
    </main>
  )
}
