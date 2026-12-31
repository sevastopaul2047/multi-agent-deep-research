export type Limits = {
  initial_tasks: number
  total_tasks: number
  additional_rounds: number
  agent_steps: number
  model_calls: number
  tool_calls: number
  seconds: number
  call_timeout: number
}
export type Mode = 'demo' | 'live'
export type Config = { limits: Limits; maximum: Limits; live: boolean; samples: string[] }
export const stages = {
  planning: 'Planning',
  awaiting_approval: 'Awaiting approval',
  researching: 'Researching',
  reviewing_evidence: 'Reviewing evidence',
  synthesizing: 'Writing report',
  completed: 'Completed',
  partially_completed: 'Partial report',
  cancelled: 'Cancelled',
  rejected: 'Rejected',
  failed: 'Failed',
}
export type State = keyof typeof stages
export type Session = {
  id: string
  topic: string
  mode: Mode
  state: State
  plan: string | null
  error: string | null
  limits: Limits
  elapsed: number
  model_calls: number
  tool_calls: number
  rounds: number
  event_count: number
  tasks: { id: string; question: string; status: string; error: string | null }[]
}
export type RecordEvent = {
  stage: string
  status: string
  task_id: string | null
  time: string
  error?: string
  round?: number
  input_tokens?: number
  output_tokens?: number
  duration_ms: number
  attempt?: number
  summary?: {
    input_tokens: number | null
    output_tokens: number | null
    usage_samples: number
    retries: number
    cache_hits: number
    cache_misses: number
    stage_ms: Record<string, number>
  }
}
export type Events = { events: RecordEvent[]; next: number }
export const finished = (state: State) =>
  ['completed', 'partially_completed', 'cancelled', 'rejected', 'failed'].includes(state)
export const hasReport = (state: State) => state === 'completed' || state === 'partially_completed'
export function clock(seconds: number) {
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`
}
export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Unable to contact the research service.'
}
export async function request(token: string, path: string, body?: object) {
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET',
    cache: 'no-store',
    redirect: 'error',
    headers: {
      ...(token && { Authorization: `Bearer ${token}` }),
      ...(body && { 'Content-Type': 'application/json' }),
      ...(path === '/api/local-demo' && { 'X-Local-Demo': '1' }),
    },
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    throw new Error(data?.detail || `Request failed (${response.status}).`)
  }
  return response
}
export async function api<T>(token: string, path: string, body?: object): Promise<T> {
  return (await request(token, path, body)).json()
}
export async function downloadReport(token: string, id: string) {
  const blob = await (await request(token, `/api/sessions/${id}/download`)).blob()
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `research-${id}.md`
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(link.href), 10000)
}
