import { type ToolCallMessagePartProps } from '@assistant-ui/react'
import { useStore } from '@nanostores/react'
import { type FC, useEffect, useMemo, useState } from 'react'

import { capabilityScoped, hermesApi } from '@/api/client'
import { useComposerScope } from '@/app/chat/composer/scope'
import { useSessionView } from '@/app/chat/session-view'

interface ReleaseReviewCheck {
  detail?: string
  evidence_urls?: string[]
  id: string
  status: 'passed' | 'failed' | 'could_not_run'
}

interface ReleaseReview {
  chief?: string
  checks?: ReleaseReviewCheck[]
  delivery_id?: string
  error?: string
  detail?: string
  missing_checks?: string[]
  recommendation?: string
  release?: string
  readiness?: 'pending' | 'ready' | 'not_ready' | 'inconclusive'
  review?: { evidence_urls?: string[]; reviewer_id?: string; status?: string; findings?: { check_id?: string; status?: string; reason?: string; detail?: string; evidence_urls?: string[] }[] }
  status?: 'pending' | 'queued' | 'unavailable' | 'completed' | 'inconclusive'
  unresolved_checks?: string[]
  workflow_id?: string
}

const safeUrl = (value: unknown): value is string => {
  if (typeof value !== 'string') {return false}
  try {
    const url = new URL(value)
    return url.protocol === 'https:' || url.protocol === 'http:'
  } catch {
    return false
  }
}

const reviewFrom = (value: unknown): ReleaseReview | undefined => {
  if (typeof value === 'string') {
    try { value = JSON.parse(value) } catch { return undefined }
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) {return undefined}
  return value as ReleaseReview
}

const statusText: Record<ReleaseReviewCheck['status'], string> = {
  passed: 'Passed',
  failed: 'Failed',
  could_not_run: "Couldn't run"
}

const checkTone: Record<ReleaseReviewCheck['status'], string> = {
  passed: 'text-(--ui-text-secondary)',
  failed: 'text-destructive',
  could_not_run: 'text-(--ui-text-tertiary)'
}

const EvidenceLinks: FC<{ urls?: string[] }> = ({ urls }) => {
  const valid = Array.isArray(urls) ? urls.filter(safeUrl) : []
  if (!valid.length) {return null}
  return <ul className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs" data-testid="release-review-evidence">
    {valid.map(url => <li key={url}><a className="underline underline-offset-2" href={url} rel="noreferrer" target="_blank">{url}</a></li>)}
  </ul>
}

/** Evidence-backed rendering for the backend-owned message_agent release review. */
export const ReleaseReviewView: FC<{ result: ReleaseReview }> = ({ result }) => {
  const status = result.status ?? 'inconclusive'
  const queued = status === 'queued'
  const pending = status === 'pending'
  const checks = Array.isArray(result.checks) ? result.checks : []
  const readiness = result.readiness ?? 'inconclusive'
  const readinessLabel = readiness === 'pending' ? 'Pending independent review' : readiness === 'ready' ? 'Ready' : readiness === 'not_ready' ? 'Not ready' : 'Inconclusive'

  return <section className="my-1 w-full min-w-0 max-w-2xl text-sm" data-status={status} data-testid="release-review">
    <header className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
      <strong>Release review</strong>
      <span className="text-(--ui-text-tertiary)" data-testid="release-review-status">{queued ? 'Queued — awaiting Chief review' : pending ? 'Pending — checking workflow status' : status.replace('_', ' ')}</span>
      {result.release && <span className="text-(--ui-text-secondary)">{result.release}</span>}
    </header>
    {result.chief && <p className="mt-1 text-(--ui-text-secondary)">Chief: {result.chief}</p>}
    {result.workflow_id && <p className="mt-1 text-xs text-(--ui-text-tertiary)">Workflow: {result.workflow_id}</p>}
    {result.delivery_id && <p className="text-xs text-(--ui-text-tertiary)">Delivery: {result.delivery_id}</p>}
    {queued ? <p className="mt-2 text-(--ui-text-secondary)" data-testid="release-review-queued">Assignment queued; this is not confirmation that the recipient received or completed it.</p> : status === 'unavailable' ? null : <>
      <p className="mt-2">Readiness: <strong data-testid="release-review-readiness">{readinessLabel}</strong></p>
      {checks.length > 0 && <ul className="mt-2 space-y-2" data-testid="release-review-checks">{checks.map((check, index) => <li className="min-w-0" key={`${check.id}-${index}`}>
        <div className="flex flex-wrap gap-x-2"><strong className={checkTone[check.status]}>{statusText[check.status] ?? 'Inconclusive'}</strong><span>{check.id}</span></div>
        {check.detail && <p className="mt-0.5 whitespace-pre-wrap text-(--ui-text-secondary)">{check.detail}</p>}
        <EvidenceLinks urls={check.evidence_urls} />
      </li>)}</ul>}
      {result.missing_checks?.length ? <p className="mt-2" data-testid="release-review-missing">Missing checks: {result.missing_checks.join(', ')}</p> : null}
      {result.unresolved_checks?.length ? <p className="mt-1" data-testid="release-review-unresolved">Unresolved checks: {result.unresolved_checks.join(', ')}</p> : null}
      {result.review && <div className="mt-2" data-testid="release-review-independent-review"><p>Independent review{result.review.reviewer_id ? ` — ${result.review.reviewer_id}` : ''}: {result.review.status ?? 'unresolved'}</p><EvidenceLinks urls={result.review.evidence_urls} /></div>}
      {result.review?.findings?.map((finding, index) => <div className="mt-1 text-xs" data-testid="release-review-finding" key={`${finding.check_id}-${index}`}>
        <p>{finding.check_id}: {finding.status}{finding.reason ? ` — ${finding.reason}` : ''}</p>
        {finding.detail && <p>{finding.detail}</p>}<EvidenceLinks urls={finding.evidence_urls} />
      </div>)}
      {result.recommendation && <p className="mt-2" data-testid="release-review-recommendation">Chief recommendation: {result.recommendation}</p>}
    </>}
    {result.detail && <p className="mt-2 text-destructive" data-testid="release-review-error">{result.detail}</p>}
    {result.error && <p className="mt-2 text-destructive" data-testid="release-review-error">{result.error}</p>}
  </section>
}

export const ReleaseReviewTool: FC<ToolCallMessagePartProps> = props => {
  const topLevel = useMemo(() => reviewFrom(props.result), [props.result])
  const sessionView = useSessionView()
  const owner = useComposerScope()
  // Workflow state belongs to the persisted agent session, not its UI runtime id.
  const sessionId = useStore(sessionView.$storedId)
  const [polledResult, setPolledResult] = useState<ReleaseReview | undefined>()
  const [pollKey, setPollKey] = useState('')
  const fromResult = useMemo(() => releaseReviewFromToolData(undefined, topLevel), [topLevel])
  const workflowId = fromResult?.workflow_id ?? topLevel?.workflow_id
  const queuedArgs = reviewFrom((props.args as { release_review?: unknown } | undefined)?.release_review)
  const pollable = Boolean(workflowId && sessionId && (fromResult?.status === 'queued' || fromResult?.status === 'pending' || (!fromResult && queuedArgs)))
  useEffect(() => {
    if (!workflowId || !sessionId || !pollable) {return}
    let active = true
    let timer: number | undefined
    const poll = async () => {
      try {
        const response = await hermesApi<ReleaseReview & { status: string }>({
          method: 'GET', path: `/api/release-review/${encodeURIComponent(workflowId)}?session_id=${encodeURIComponent(sessionId)}`,
          ...capabilityScoped({ connectionId: owner.connectionId, profile: owner.profile })
        })
        if (!active) {return}
        if (response.workflow_id !== workflowId) {throw new Error('Mismatched release workflow')}
        if (response.status === 'completed' || response.status === 'unavailable') {
          setPolledResult(response)
          setPollKey(`${sessionId}:${workflowId}`)
          active = false
          return
        }
        setPolledResult({ ...fromResult, ...response })
        setPollKey(`${sessionId}:${workflowId}`)
      } catch {
        if (!active) {return}
        active = false
        setPolledResult({ ...fromResult, status: 'unavailable', workflow_id: workflowId, detail: 'Workflow status is unavailable. Completion is not verified; do not ship on this review.' })
        setPollKey(`${sessionId}:${workflowId}`)
      }
      if (active) {timer = window.setTimeout(poll, 1500)}
    }
    void poll()
    return () => {
      active = false
      if (timer !== undefined) {
        window.clearTimeout(timer)
      }
    }
  }, [workflowId, sessionId, fromResult, pollable, owner.connectionId, owner.profile])

  const pollResult = pollKey === `${sessionId}:${workflowId}` ? polledResult : undefined
  if (props.isError || topLevel?.error) {
    if (fromResult?.workflow_id && fromResult.checks?.length) {
      return <ReleaseReviewView result={{ ...fromResult, ...(pollResult ?? {}), ...(fromResult.error ? {} : { error: typeof topLevel?.error === 'string' ? topLevel.error : 'Release review failed.' }) }} />
    }
    const error = typeof topLevel?.error === 'string' ? topLevel.error : fromResult?.error ?? 'Release review failed.'
    return <ReleaseReviewView result={{
      ...(fromResult?.release ? { release: fromResult.release } : {}),
      ...(fromResult?.chief ? { chief: fromResult.chief } : {}),
      status: 'unavailable', error
    }} />
  }
  if (fromResult) {return <ReleaseReviewView result={pollResult ?? fromResult} />}

  // Tool arguments are untrusted request metadata. Never render readiness,
  // checks, evidence, or recommendations until they arrive in the result.
  const args = props.args as { release_review?: unknown } | undefined
  const requested = reviewFrom(args?.release_review)
  if (!requested) {return null}
  const display: ReleaseReview = pollResult ?? {
    ...(requested.release ? { release: requested.release } : {}),
    ...(requested.chief ? { chief: requested.chief } : {}),
    status: 'queued'
  }
  return <ReleaseReviewView result={display} />
}

export function releaseReviewFromToolData(args: unknown, result: unknown): ReleaseReview | undefined {
  void args
  const toolResult = result as { release_review?: unknown } | undefined
  return reviewFrom(toolResult?.release_review)
}
