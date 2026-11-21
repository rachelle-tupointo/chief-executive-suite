import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

import { expect, test } from '@playwright/test'

import { appLogTail, coreAppEnv, createCoreSandbox, currentSessionId, launchCoreApp, send, waitForInteractive, writeProviderHome } from './harness'
import { startScriptedProvider } from './provider'
import { releaseDependencyEnv } from './release-eval-env'

// Real Electron, backend and named-profile delivery. Only inference is scripted.
for (const scenario of ['success', 'incomplete'] as const) {
  test(`release readiness ${scenario}: original chat and durable transport evidence`, async () => {
    test.setTimeout(300_000)
    const sandbox = createCoreSandbox(`release-${scenario}`)
    const provider = await startScriptedProvider()
    const evidence = 'https://evidence.example.test/build'
    const release = `desktop-eval-${scenario}`
    writeProviderHome(sandbox.hermesHome, provider.url, 'bot_mode:\n  delegating_profiles: [default]\nmemory:\n  nudge_interval: 0\ntools:\n  tool_search:\n    enabled: off\n')
    fs.writeFileSync(path.join(sandbox.hermesHome, 'profile.yaml'), 'name: default\nui_meta:\n  hermes-bots: {}\n')
    for (const name of ['testing-chief', 'reality-checker', 'api-tester']) {
      const home = path.join(sandbox.hermesHome, 'profiles', name)
      writeProviderHome(home, provider.url, 'memory:\n  nudge_interval: 0\n')
      fs.writeFileSync(path.join(home, 'profile.yaml'), `name: ${name}\nui_meta:\n  hermes-bots: {}\n`)
      fs.writeFileSync(path.join(home, 'SOUL.md'), '# Deterministic release evaluation fixture\n')
    }
    fs.writeFileSync(path.join(sandbox.hermesHome, 'division-chiefs.json'), JSON.stringify({ 'Agency - Testing': { chief: 'testing-chief' } }))
    const correlatedId = (messages: any[]) => {
      const prompt = messages.filter(m => m.role === 'user').at(-1)?.content
      const match = /release-[a-f0-9]{32}/.exec(JSON.stringify(prompt))
      if (!match) {throw new Error('Actual delivery request has no workflow id')}
      return match[0]
    }
    provider.scriptPrompt('specialist-delivery', 'SPECIALIST-REQUEST', [{ resolve: messages => ({ text: [JSON.stringify({
      workflow_id: correlatedId(messages),
      checks: ['build', 'tests'].map(id => ({ id, performed_by: 'api-tester',
        status: scenario === 'incomplete' && id === 'tests' ? 'could_not_run' : 'passed',
        evidence_urls: scenario === 'incomplete' && id === 'tests' ? [] : [evidence],
        detail: 'Actual named-profile execution, scripted inference fixture.' }))
    })] }) }])
    provider.scriptPrompt('review-delivery', 'You are the independent Reality Checker.', [{ resolve: messages => ({ text: [JSON.stringify({
      workflow_id: correlatedId(messages),
      reviewer: { id: 'reality-checker', status: 'completed', evidence_urls: [evidence] },
      findings: ['build', 'tests'].map(check_id => ({ check_id, verified: true,
        status: scenario === 'incomplete' && check_id === 'tests' ? 'could_not_run' : 'passed', evidence_urls: [evidence] })),
      recommendation: 'Reviewer evidence is advisory.'
    })] }) }])
    provider.scriptPrompt('chief-delivery', `"release": "${release}"`, [{ resolve: messages => ({ text: [JSON.stringify({
      workflow_id: correlatedId(messages),
      checks: ['build', 'tests'].map(id => ({ id, performed_by: 'api-tester',
        status: scenario === 'incomplete' && id === 'tests' ? 'could_not_run' : 'passed',
        evidence_urls: scenario === 'incomplete' && id === 'tests' ? [] : [evidence],
        detail: scenario === 'incomplete' && id === 'tests' ? 'Test execution evidence unavailable.' : 'Deterministic fixture report, not live model verification.' })),
      recommendation: 'Required checks support readiness, subject to independent review.'
    })] }) }])
    provider.script('U1-releasestart', [
      { toolCalls: [{ name: 'message_agent', args: { target: '', message: '', release_review: {
        action: 'start', release, evidence_urls: [evidence], required_checks: ['build', 'tests']
      } } }] }, { text: ['Assignment queued; not a completion receipt.'] }
    ])
    const { app, page } = await launchCoreApp(coreAppEnv(sandbox, { ...releaseDependencyEnv(), HERMES_DM_LAUNCH_DIAGNOSTICS: path.join(sandbox.root, 'launch-diagnostics') }))
    try {
      await waitForInteractive(app, page)
      await send(page, `U1-releasestart Check whether this release is ready: ${release}. Require build and tests.`)
      const cards = () => page.getByTestId('release-review').filter({ visible: true })
      await expect(cards().first()).toBeVisible({ timeout: 90_000 })
      await expect(cards().last()).toContainText('testing-chief')
      const sid = await currentSessionId(page)
      const file = path.join(sandbox.hermesHome, 'release-readiness', crypto.createHash('sha256').update(sid).digest('hex'), 'workflows.json')
      const state = () => Object.values(JSON.parse(fs.readFileSync(file, 'utf8')))[0] as any
      await expect.poll(() => fs.existsSync(file), { timeout: 30_000 }).toBe(true)
      await expect.poll(() => Boolean(state().completion_receipt), { timeout: 90_000 }).toBe(true)
      expect(state().completion_receipt.exit_code, state().completion_receipt.output).toBe(0)
      const id = state().workflow_id
      // One user request: completion callbacks advance specialist and review phases.
      // No synthetic receipts and no follow-up chat prompts to drive the workflow.
      await expect.poll(() => state().final?.status, { timeout: 180_000 }).toBe('completed')
      await expect(cards().first()).toHaveAttribute('data-status', 'completed', { timeout: 60_000 })
      await expect(cards().last()).toHaveAttribute('data-status', 'completed', { timeout: 60_000 })
      const expected = scenario === 'success' ? 'Ready' : 'Inconclusive'
      await expect(cards().last().getByTestId('release-review-readiness')).toHaveText(expected)
      await expect(cards().last().getByRole('link').first()).toHaveAttribute('href', evidence)
      if (scenario === 'incomplete') {
        await expect(cards().last()).toContainText("Couldn't run")
        await expect(cards().last()).toContainText('Unresolved checks: tests')
        await expect(cards().last()).toContainText('Do not ship')
      }
      const durable = state()
      for (const [name, run] of Object.entries(durable.specialist_runs) as [string, any][]) {
        const receipt = durable[`specialist_completion_receipt:${name}`]
        expect(receipt.process_id).toBe(run.process_id)
        expect(run.process_id).not.toBe(durable.process_id)
        expect(run.process_id).not.toBe(durable.review_process_id)
        expect(receipt.output).toContain(id)
      }
      expect(durable.completion_receipt.output).toContain(id)
      expect(durable.review_completion_receipt.output).toContain(id)
      await expect(cards().first().getByTestId('release-review-readiness')).toHaveText(expected)
      expect(durable.completion_receipt.process_id).toBe(durable.process_id)
      expect(durable.review_completion_receipt.process_id).toBe(durable.review_process_id)
      expect(durable.process_id).not.toBe(durable.review_process_id)
      expect(durable.final.readiness).toBe(scenario === 'success' ? 'ready' : 'inconclusive')
      await test.info().attach('durable-receipts', { body: JSON.stringify(durable, null, 2), contentType: 'application/json' })
      await page.reload()
      await waitForInteractive(app, page)
      await expect(cards().last().getByTestId('release-review-readiness')).toHaveText(expected)
      await page.screenshot({ path: test.info().outputPath(`${scenario}.png`) })
    } catch (error) {
      await test.info().attach('provider-completions', { body: JSON.stringify(provider.completions, null, 2), contentType: 'application/json' })
      throw new Error(`${String(error)}\n${appLogTail(app)}`)
    } finally {
      await app.close().catch(() => undefined)
      await provider.close()
      sandbox.cleanup()
    }
  })
}
