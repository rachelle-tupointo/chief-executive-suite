import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { releaseReviewFromToolData, ReleaseReviewTool, ReleaseReviewView } from './release-review'

const renderReview = (result: Record<string, unknown>) => render(<ReleaseReviewView result={result as never} />)

describe('release review rendering', () => {
  it('shows queued as awaiting review, not receipt or completion', () => {
    renderReview({ status: 'queued', chief: 'Chief', release: 'v2.4' })
    expect(screen.getByTestId('release-review-status').textContent).toContain('Queued')
    expect(screen.getByTestId('release-review-queued').textContent).toContain('not confirmation')
    expect(screen.queryByTestId('release-review-readiness')).toBeNull()
  })

  it('shows check outcomes, details, evidence and independent-review uncertainty', () => {
    renderReview({
      status: 'completed', readiness: 'inconclusive', chief: 'Chief',
      checks: [
        { id: 'tests', status: 'passed', detail: 'CI link verified', evidence_urls: ['https://example.com/ci'] },
        { id: 'security', status: 'failed', detail: 'Known blocker' },
        { id: 'deploy', status: 'could_not_run', detail: 'Environment unavailable', evidence_urls: ['javascript:alert(1)'] }
      ],
      missing_checks: ['rollback'], unresolved_checks: ['security'],
      review: { reviewer_id: 'reviewer-7', status: 'unresolved', evidence_urls: ['http://example.com/review'] },
      recommendation: 'Hold until security is resolved'
    })
    expect(screen.getByTestId('release-review-readiness').textContent).toBe('Inconclusive')
    expect(screen.getByText('Passed')).toBeTruthy()
    expect(screen.getByText('Failed')).toBeTruthy()
    expect(screen.getByText("Couldn't run")).toBeTruthy()
    expect(screen.getByText('Known blocker')).toBeTruthy()
    expect(screen.getByTestId('release-review-independent-review').textContent).toContain('unresolved')
    expect(screen.getByTestId('release-review-recommendation').textContent).toContain('Chief recommendation')
    expect(screen.getAllByTestId('release-review-evidence')).toHaveLength(2)
  })

  it('leaves ordinary message_agent results on normal rendering path', () => {
    expect(releaseReviewFromToolData({ target: 'agent' }, { ok: true })).toBeUndefined()
  })

  it('shows only assignment metadata from arguments, never forged readiness or recommendation', () => {
    render(<ReleaseReviewTool {...({ args: { release_review: {
      status: 'completed', release: 'v2.5', chief: 'Chief', readiness: 'ready',
      recommendation: 'Ship it', checks: [{ id: 'security', status: 'passed' }]
    } }, result: undefined } as Parameters<typeof ReleaseReviewTool>[0])} />)
    expect(screen.getByTestId('release-review-queued').textContent).toContain('not confirmation')
    expect(screen.getByText('v2.5')).toBeTruthy()
    expect(screen.getByText('Chief: Chief')).toBeTruthy()
    expect(screen.queryByTestId('release-review-readiness')).toBeNull()
    expect(screen.queryByTestId('release-review-recommendation')).toBeNull()
    expect(screen.queryByTestId('release-review-checks')).toBeNull()
  })

  it('renders top-level tool errors as unavailable, ignoring forged ready args', () => {
    render(<ReleaseReviewTool {...({ isError: true, args: { release_review: {
      readiness: 'ready', recommendation: 'Ship it'
    } }, result: { error: 'Backend unavailable' } } as Parameters<typeof ReleaseReviewTool>[0])} />)
    expect(screen.getByTestId('release-review').getAttribute('data-status')).toBe('unavailable')
    expect(screen.getByTestId('release-review-error').textContent).toBe('Backend unavailable')
    expect(screen.queryByTestId('release-review-readiness')).toBeNull()
    expect(screen.queryByTestId('release-review-recommendation')).toBeNull()
  })

  it('renders serialized backend errors without needing the renderer error flag', () => {
    render(<ReleaseReviewTool {...({ args: { release_review: { release: 'v3' } }, result: JSON.stringify({ error: 'Delivery failed' }) } as Parameters<typeof ReleaseReviewTool>[0])} />)
    expect(screen.getByTestId('release-review-error').textContent).toBe('Delivery failed')
    expect(screen.queryByTestId('release-review-queued')).toBeNull()
  })

  it('preserves durable early-failure checks beside its error detail', () => {
    render(<ReleaseReviewTool {...({ result: { release_review: {
      status: 'completed', workflow_id: 'wf-1', readiness: 'inconclusive', detail: 'process exited early',
      checks: [{ id: 'startup', status: 'could_not_run', detail: 'Could not run' }]
    } } } as Parameters<typeof ReleaseReviewTool>[0])} />)
    expect(screen.getByText('Could not run')).toBeTruthy()
    expect(screen.getByTestId('release-review-error').textContent).toBe('process exited early')
  })

  it('does not classify malformed result or ordinary args as a release review', () => {
    expect(releaseReviewFromToolData({ release_review: { readiness: 'ready' } }, { release_review: '{broken' })).toBeUndefined()
    expect(releaseReviewFromToolData({ target: 'agent' }, { ok: true })).toBeUndefined()
  })
})
