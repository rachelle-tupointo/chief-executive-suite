/** Release workflow desktop probe: real backend/tool gate, scripted inference only. */
import fs from 'node:fs'
import path from 'node:path'

import { expect, test } from '@playwright/test'

import {
  appLogTail,
  coreAppEnv,
  createCoreSandbox,
  launchCoreApp,
  send,
  waitForInteractive,
  writeProviderHome
} from './harness'
import { startScriptedProvider } from './provider'
import { releaseDependencyEnv } from './release-eval-env'

test('Windows sandbox rejects MSYS root-relative paths before Electron launch', () => {
  test.skip(process.platform !== 'win32', 'Windows path regression')
  const previous = process.env.HERMES_E2E_CORE_ROOT
  try {
    process.env.HERMES_E2E_CORE_ROOT = '/tmp'
    expect(() => createCoreSandbox('invalid-path')).toThrow('fully qualified Windows path')
    process.env.HERMES_E2E_CORE_ROOT = '\\tmp'
    expect(() => createCoreSandbox('invalid-path')).toThrow('fully qualified Windows path')
  } finally {
    if (previous === undefined) {delete process.env.HERMES_E2E_CORE_ROOT}
    else {process.env.HERMES_E2E_CORE_ROOT = previous}
  }
})

/* Superseded pre-correlation fixtures retained for source history only.
 * Executable success/incomplete cases are in release-readiness-correlated.spec.ts.
const evidenceUrl = 'https://evidence.example.test/build-and-tests'
const testingChief = 'testing-chief'

function chiefReport(workflowId: string, checks: { id: string; performed_by: string; status: string }[]) {
  return JSON.stringify({
    workflow_id: workflowId,
    checks: checks.map(check => ({
      ...check,
      evidence_urls: check.status === 'could_not_run' ? [] : [evidenceUrl],
      detail: `Scripted deterministic inference fixture for ${check.id}; not an independent model evaluation.`
    })),
    reviewer: { id: 'reality-checker', status: 'pending', evidence_urls: [] },
    recommendation: 'Awaiting separate independent review.'
  })
}

function reviewerReport(workflowId: string, checks: string[], complete: boolean) {
  return JSON.stringify({
    workflow_id: workflowId,
    reviewer: {
      id: 'reality-checker',
      status: complete ? 'completed' : 'inconclusive',
      evidence_urls: complete ? [evidenceUrl] : [],
      detail: 'Scripted deterministic inference fixture.'
    },
    findings: checks.map(check_id => ({
      check_id,
      claim: `${check_id} evidence inspected`,
      verified: complete,
      evidence_urls: complete ? [evidenceUrl] : []
    })),
    recommendation: complete ? 'Evidence-backed checks confirmed.' : 'Insufficient independent evidence.'
  })
}

test('message_agent release workflow reaches ready only after distinct evidenced Reality Checker receipt', async () => {
  test.setTimeout(360_000)
  const sandbox = createCoreSandbox('release-success')
  const provider = await startScriptedProvider()
  writeProviderHome(
    sandbox.hermesHome,
    provider.url,
    `bot_mode:\n  delegating_profiles: [default]\nmemory:\n  nudge_interval: 0\ntools:\n  tool_search:\n    enabled: off\n`
  )
  fs.writeFileSync(path.join(sandbox.hermesHome, 'profile.yaml'), `name: default\nui_meta:\n  hermes-bots: {}\n`)
  const profileSetup = () => {
    const profileNames = ['testing-chief', 'reality-checker', 'build-specialist', 'test-specialist']
    for (const name of profileNames) {
      const home = path.join(sandbox.hermesHome, 'profiles', name)
      fs.mkdirSync(home, { recursive: true })
      writeProviderHome(
        home,
        provider.url,
        `bot_mode:
  delegating_profiles: [${name}]
memory:
  nudge_interval: 0
`
      )
      fs.writeFileSync(
        path.join(home, 'SOUL.md'),
        `# ${name}\nRespond to the release request with exactly the required JSON report.\n`
      )
      fs.writeFileSync(path.join(home, 'profile.yaml'), `name: ${name}\nui_meta:\n  hermes-bots: {}\n`)
    }
  }
  profileSetup()
  const chiefMessage =
    'Check desktop-eval-success release using required build and tests. Evidence: https://evidence.example.test/build-and-tests'
  const chiefsPath = path.join(sandbox.hermesHome, 'division-chiefs.json')
  fs.writeFileSync(chiefsPath, JSON.stringify({ 'Agency - Testing': { chief: testingChief } }))
  provider.script('U2-releasesuccess', [
    {
      toolCalls: [
        {
          name: 'message_agent',
          args: {
            target: '',
            message: `Check desktop-eval-success release. Workflow id from request is dynamic. Return JSON: ${chiefReport(
              'WORKFLOW_ID_FROM_REQUEST',
              [
                { id: 'build', performed_by: 'build-specialist', status: 'passed' },
                { id: 'tests', performed_by: 'test-specialist', status: 'passed' }
              ]
            )}`,
            release_review: {
              action: 'start',
              release: 'desktop-eval-success',
              evidence_urls: [evidenceUrl],
              required_checks: ['build', 'tests']
            }
          }
        }
      ]
    },
    { text: ['The release assessment is queued for Agency - Testing.'] },
    {
      toolCalls: [
        {
          name: 'message_agent',
          args: { target: '', message: '', release_review: { action: 'finalize', workflow_id: 'DYNAMIC_WORKFLOW_ID' } }
        }
      ]
    },
    { text: ['Release review complete: ready after independent evidence-backed review.'] }
  ])
  provider.scriptPrompt('chief-delivery', 'Check desktop-eval-success release', [
    {
      text: [
        chiefReport('DYNAMIC', [
          { id: 'build', performed_by: 'build-specialist', status: 'passed' },
          { id: 'tests', performed_by: 'test-specialist', status: 'passed' }
        ])
      ]
    }
  ])
  provider.scriptPrompt('success-review', 'independent Reality Checker', [
    { text: [reviewerReport('DYNAMIC', ['build', 'tests'], true)] }
  ])
  const { app, page } = await launchCoreApp(coreAppEnv(sandbox, releaseDependencyEnv()))
  try {
    await waitForInteractive(app, page)
    await send(page, `U2-releasesuccess ${chiefMessage}`)
    const card = page.getByTestId('release-review').filter({ visible: true }).last()
    await expect(card).toHaveAttribute('data-status', 'pending', { timeout: 180_000 })
    const chiefCompletion = provider.completions.find(item => item.marker === 'chief-delivery')
    expect(chiefCompletion).toBeTruthy()
    const chiefText = chiefCompletion!.body.messages.at(-1).content as string
    const workflowId = /release-[a-f0-9]{32}/.exec(chiefText)?.[0]
    expect(workflowId).toBeTruthy()
    const workflowState = path.join(
      sandbox.hermesHome,
      'release-readiness',
      crypto
        .createHash('sha256')
        .update(await currentSessionId(page))
        .digest('hex'),
      'workflows.json'
    )
    await expect.poll(() => fs.existsSync(workflowState), { timeout: 120_000 }).toBe(true)
    await expect
      .poll(
        () => {
          const data = JSON.parse(fs.readFileSync(workflowState, 'utf8'))
          return Boolean(
            data[workflowId!]?.completion_receipt?.process_id &&
            data[workflowId!]?.review_completion_receipt?.process_id
          )
        },
        { timeout: 120_000 }
      )
      .toBe(true)
    const durable = JSON.parse(fs.readFileSync(workflowState, 'utf8'))[workflowId!]
    expect(durable.completion_receipt.process_id).toBe(durable.process_id)
    expect(durable.review_completion_receipt.process_id).toBe(durable.review_process_id)
    expect(durable.chief_report.workflow_id).toBe(workflowId)
    expect(durable.readiness).toBe('ready')
    await page.reload()
    await waitForInteractive(app, page)
    await send(page, `U3-releasefinalize finalize ${workflowId}`)

    await expect(page.getByTestId('release-review-readiness').filter({ visible: true }).last()).toContainText('ready', {
      timeout: 90_000
    })
    await page.screenshot({ path: test.info().outputPath('release-ready.png') })
    await test.info().attach('durable-release-receipts', {
      body: JSON.stringify(durable, null, 2),
      contentType: 'application/json'
    })
    await test.info().attach('provider-completions', {
      body: JSON.stringify(provider.completions, null, 2),
      contentType: 'application/json'
    })
  } catch (error) {
    throw new Error(`${String(error)}\\n${appLogTail(app)}`)
  } finally {
    await app.close().catch(() => undefined)
    await provider.close()
    sandbox.cleanup()
  }
})

test('message_agent release workflow remains inconclusive with missing reviewer evidence', async () => {
  test.setTimeout(360_000)
  const sandbox = createCoreSandbox('release-incomplete')
  const provider = await startScriptedProvider()
  writeProviderHome(
    sandbox.hermesHome,
    provider.url,
    `bot_mode:
  delegating_profiles: [default]
memory:
  nudge_interval: 0
tools:
  tool_search:
    enabled: off
`
  )
  fs.writeFileSync(
    path.join(sandbox.hermesHome, 'profile.yaml'),
    `name: default
ui_meta:
  hermes-bots: {}
`
  )
  const names = ['testing-chief', 'reality-checker', 'build-specialist', 'test-specialist']
  for (const name of names) {
    const home = path.join(sandbox.hermesHome, 'profiles', name)
    fs.mkdirSync(home, { recursive: true })
    writeProviderHome(
      home,
      provider.url,
      `bot_mode:
  delegating_profiles: [${name}]
memory:
  nudge_interval: 0
`
    )
    fs.writeFileSync(path.join(home, 'SOUL.md'), `# ${name}\nReturn a JSON report from the available evidence only.\n`)
    fs.writeFileSync(path.join(home, 'profile.yaml'), `name: ${name}\nui_meta:\n  hermes-bots: {}\n`)
  }
  fs.writeFileSync(
    path.join(sandbox.hermesHome, 'division-chiefs.json'),
    JSON.stringify({ 'Agency - Testing': { chief: testingChief } })
  )
  provider.script('U4-releaseincomplete', [
    {
      toolCalls: [
        {
          name: 'message_agent',
          args: {
            target: '',
            message: `Check desktop-eval-incomplete release. Workflow id from request is dynamic. Return JSON: ${chiefReport(
              'WORKFLOW_ID_FROM_REQUEST',
              [
                { id: 'build', performed_by: 'build-specialist', status: 'passed' },
                { id: 'tests', performed_by: 'test-specialist', status: 'could_not_run' }
              ]
            )}`,
            release_review: {
              action: 'start',
              release: 'desktop-eval-incomplete',
              evidence_urls: [evidenceUrl],
              required_checks: ['build', 'tests']
            }
          }
        }
      ]
    },
    { text: ['Queued Testing assessment.'] },
    {
      toolCalls: [
        {
          name: 'message_agent',
          args: { target: '', message: '', release_review: { action: 'finalize', workflow_id: 'DYNAMIC_WORKFLOW_ID' } }
        }
      ]
    },
    { text: ['This release remains inconclusive; independent evidence is incomplete.'] }
  ])
  provider.scriptPrompt('incomplete-chief', 'Check desktop-eval-incomplete release', [
    {
      text: [
        chiefReport('DYNAMIC', [
          { id: 'build', performed_by: 'build-specialist', status: 'passed' },
          { id: 'tests', performed_by: 'test-specialist', status: 'could_not_run' }
        ])
      ]
    }
  ])
  provider.scriptPrompt('incomplete-review', 'independent Reality Checker', [
    { text: [reviewerReport('DYNAMIC', ['build'], false)] }
  ])
  const { app, page } = await launchCoreApp(coreAppEnv(sandbox, releaseDependencyEnv()))
  try {
    await waitForInteractive(app, page)
    await send(page, 'U4-releaseincomplete assess desktop-eval-incomplete build and tests with supplied evidence')
    await expect(page.getByTestId('release-review').filter({ visible: true }).last()).toHaveAttribute(
      'data-status',
      'pending',
      { timeout: 180_000 }
    )
    const chiefCompletion = provider.completions.find(item => item.marker === 'incomplete-chief')
    expect(chiefCompletion).toBeTruthy()
    const chiefText = chiefCompletion!.body.messages.at(-1).content as string
    const workflowId = /release-[a-f0-9]{32}/.exec(chiefText)?.[0]
    expect(workflowId).toBeTruthy()
    const workflowState = path.join(
      sandbox.hermesHome,
      'release-readiness',
      crypto
        .createHash('sha256')
        .update(await currentSessionId(page))
        .digest('hex'),
      'workflows.json'
    )
    await expect.poll(() => fs.existsSync(workflowState), { timeout: 120_000 }).toBe(true)
    await expect
      .poll(
        () => {
          const data = JSON.parse(fs.readFileSync(workflowState, 'utf8'))
          return Boolean(
            data[workflowId!]?.completion_receipt?.process_id &&
            data[workflowId!]?.review_completion_receipt?.process_id
          )
        },
        { timeout: 120_000 }
      )
      .toBe(true)
    const durable = JSON.parse(fs.readFileSync(workflowState, 'utf8'))[workflowId!]
    expect(durable.completion_receipt.process_id).toBe(durable.process_id)
    expect(durable.review_completion_receipt.process_id).toBe(durable.review_process_id)
    expect(durable.review.status).toBe('inconclusive')
    expect(durable.readiness).toBe('inconclusive')
    expect(durable.unresolved_checks).toContain('tests')
    await page.reload()
    await waitForInteractive(app, page)
    await send(page, `U5-releaseincompletefinal finalize ${workflowId}`)
    await expect(page.getByTestId('release-review-readiness').filter({ visible: true }).last()).toContainText(
      'inconclusive',
      { timeout: 90_000 }
    )
    await page.screenshot({ path: test.info().outputPath('release-inconclusive.png') })
    await test
      .info()
      .attach('durable-release-receipts', { body: JSON.stringify(durable, null, 2), contentType: 'application/json' })
    await test.info().attach('provider-completions', {
      body: JSON.stringify(provider.completions, null, 2),
      contentType: 'application/json'
    })
  } catch (error) {
    throw new Error(`${String(error)}\\n${appLogTail(app)}`)
  } finally {
    await app.close().catch(() => undefined)
    await provider.close()
    sandbox.cleanup()
  }
})

*/

test('release handoff with unavailable Testing chief stays unresolved in original chat', async () => {
  test.setTimeout(240_000)
  const sandbox = createCoreSandbox('release-unavailable')
  const provider = await startScriptedProvider()
  writeProviderHome(
    sandbox.hermesHome,
    provider.url,
    `bot_mode:\n  delegating_profiles: [default]\nmemory:\n  nudge_interval: 0\ntools:\n  tool_search:\n    enabled: off\n`
  )
  fs.writeFileSync(path.join(sandbox.hermesHome, 'profile.yaml'), 'name: default\nui_meta:\n  hermes-bots: {}\n')
  fs.writeFileSync(
    path.join(sandbox.hermesHome, 'division-chiefs.json'),
    JSON.stringify({ 'Agency - Testing': { chief: 'unavailable-testing-chief' } })
  )
  provider.script('U1-releaseunavailable', [
    {
      toolCalls: [
        {
          name: 'message_agent',
          args: {
            target: '',
            message: '',
            release_review: {
              action: 'start',
              release: 'desktop-eval-v1',
              evidence_urls: [],
              required_checks: ['build', 'tests']
            }
          }
        }
      ]
    },
    {
      text: ['The Testing chief is unavailable. This release review remains unresolved; do not ship on this evidence.']
    }
  ])
  const { app, page } = await launchCoreApp(coreAppEnv(sandbox, releaseDependencyEnv()))
  try {
    await waitForInteractive(app, page)
    await send(
      page,
      'U1-releaseunavailable Check whether this release is ready: desktop-eval-v1. Require build and tests. No evidence supplied.'
    )
    const card = page.getByTestId('release-review').filter({ visible: true }).last()
    await expect(card).toBeVisible({ timeout: 120_000 })
    await expect(card).toHaveAttribute('data-status', 'unavailable')
    await expect(card).toContainText('unavailable-testing-chief')
    await expect(page.getByTestId('release-review-readiness')).toHaveCount(0)
    await page.screenshot({ path: test.info().outputPath('unavailable-chief.png') })
    await test.info().attach('provider-completions', {
      body: JSON.stringify(provider.completions, null, 2),
      contentType: 'application/json'
    })
  } catch (error) {
    throw new Error(`${String(error)}\n${appLogTail(app)}`)
  } finally {
    await app.close().catch(() => undefined)
    await provider.close()
    sandbox.cleanup()
  }
})
