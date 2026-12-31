import { useRef, useState } from 'react'
import {
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  FlaskConical,
  Globe2,
  SlidersHorizontal,
} from 'lucide-react'
import type { Config, Limits, Mode } from './api'

const controls: [keyof Limits, string, number][] = [
  ['initial_tasks', 'Initial questions', 1],
  ['total_tasks', 'Total questions', 1],
  ['additional_rounds', 'Follow-up rounds', 0],
  ['agent_steps', 'Researcher turns', 2],
  ['model_calls', 'Model calls', 5],
  ['tool_calls', 'Tool calls', 1],
  ['seconds', 'Session time (s)', 1],
  ['call_timeout', 'Call timeout (s)', 1],
]
const illustrations = ['oak', 'roof', 'garden']

type Props = {
  config: Config
  mode: Mode
  busy: boolean
  start: (topic: string, limits: Limits) => void
}
export function Composer({ config, mode, busy, start }: Props) {
  const [topic, setTopic] = useState(mode === 'demo' ? config.samples[0] : '')
  const [limits, setLimits] = useState(config.limits)
  const [expanded, setExpanded] = useState(false)
  const field = useRef<HTMLTextAreaElement>(null)
  const badField = controls.find(
    ([name, , min]) =>
      !Number.isInteger(limits[name]) || limits[name] < min || limits[name] > config.maximum[name],
  )
  const invalid = Boolean(badField) || limits.initial_tasks > limits.total_tasks
  const sample = config.samples.includes(topic.trim())
  return (
    <main className="home appear">
      <div className="masthead">
        <img src="/valley.webp" alt="" className="valley" />
        <h1>
          What would you like
          <br />
          to <em>research?</em>
        </h1>
      </div>
      <form
        className="composer panel"
        onSubmit={(event) => {
          event.preventDefault()
          if (topic.trim() && !invalid && !busy) start(topic.trim(), limits)
        }}
      >
        <textarea
          ref={field}
          aria-label="Research question"
          maxLength={500}
          rows={3}
          value={topic}
          placeholder="Enter a research question…"
          onChange={(e) => setTopic(e.target.value)}
          onKeyDown={(e) => {
            if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') e.currentTarget.form?.requestSubmit()
          }}
        />
        <div id="limits" className={`expand ${expanded ? 'open' : ''}`} inert={!expanded}>
          <div>
            <div className="settings">
              <div className="row">
                <strong>Research limits</strong>
                <button type="button" className="text-btn" onClick={() => setLimits(config.limits)}>
                  Reset defaults
                </button>
              </div>
              <div className="fields">
                {controls.map(([name, title, min]) => (
                  <label key={name}>
                    {title}
                    <input
                      type="number"
                      min={min}
                      max={config.maximum[name]}
                      required
                      value={Number.isNaN(limits[name]) ? '' : limits[name]}
                      onChange={(e) => setLimits({ ...limits, [name]: e.target.valueAsNumber })}
                    />
                  </label>
                ))}
              </div>
              <small>Time includes plan review. Call limits do not guarantee a spending cap.</small>
              {invalid && (
                <p role="alert">
                  {badField
                    ? `${badField[1]} must be between ${badField[2]} and ${config.maximum[badField[0]]}.`
                    : 'Total questions must cover the initial questions.'}
                </p>
              )}
            </div>
          </div>
        </div>
        <div className="row form-footer">
          <button
            type="button"
            className="settings-toggle"
            aria-expanded={expanded}
            aria-controls="limits"
            onClick={() => setExpanded(!expanded || invalid)}
          >
            <SlidersHorizontal />
            Research limits
            <ChevronDown className={expanded ? 'flip' : ''} />
          </button>
          <button className="primary" disabled={!topic.trim() || busy || invalid}>
            {busy ? 'Starting…' : 'Start research'} <ArrowRight />
          </button>
        </div>
      </form>
      <div className="mode-note">
        {mode === 'demo' ? (
          <>
            <FlaskConical />{' '}
            {sample
              ? 'Offline demo · Simulated models and sources. No paid calls.'
              : 'Offline demo · Custom questions use a generic example, not a live answer.'}
          </>
        ) : (
          <>
            <Globe2 /> Live research sends data to providers and may incur charges, including planning.
          </>
        )}
      </div>
      <section aria-label="Examples" className="samples">
        <h2>Example questions</h2>
        <div className="sample-grid">
          {config.samples.map((question, i) => (
            <button
              key={question}
              onClick={() => {
                setTopic(question)
                field.current?.focus()
              }}
            >
              <img src={`/${illustrations[i]}.webp`} alt="" />
              <ArrowUpRight />
              <span>{question}</span>
            </button>
          ))}
        </div>
      </section>
    </main>
  )
}
