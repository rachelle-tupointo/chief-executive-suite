import { execFileSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

import { expect, test } from '@playwright/test'

import { coreAppEnv, createCoreSandbox, currentSessionId, launchCoreApp, send, waitForInteractive, writeProviderHome } from './harness'
import { startScriptedProvider } from './provider'
import { releaseDependencyEnv } from './release-eval-env'

test('early delivery exit durably updates the original card without another user turn', async () => {
  test.skip(process.platform !== 'win32', 'Uses Windows process-tree termination of the isolated eval runner')
  test.setTimeout(180_000)
  const sandbox = createCoreSandbox('release-earlyexit')
  const diagnostics = path.join(sandbox.root, 'launch-diagnostics')
  const provider = await startScriptedProvider()
  writeProviderHome(sandbox.hermesHome, provider.url, 'bot_mode:\n  delegating_profiles: [default]\n')
  fs.writeFileSync(path.join(sandbox.hermesHome, 'profile.yaml'), 'name: default\nui_meta:\n  hermes-bots: {}\n')
  const chiefHome = path.join(sandbox.hermesHome, 'profiles', 'testing-chief')
  writeProviderHome(chiefHome, provider.url)
  fs.writeFileSync(path.join(chiefHome, 'profile.yaml'), 'name: testing-chief\nui_meta:\n  hermes-bots: {}\n')
  fs.writeFileSync(path.join(sandbox.hermesHome, 'division-chiefs.json'), JSON.stringify({ 'Agency - Testing': { chief: 'testing-chief' } }))
  let terminated = false
  provider.scriptPrompt('chief-earlyexit', 'desktop-eval-earlyexit', [{ resolve: () => {
    const file = fs.readdirSync(diagnostics).find(name => name.startsWith('runner-before-boot-'))
    if (!file) {throw new Error('No actual eval-owned delivery runner to terminate')}
    const runner = JSON.parse(fs.readFileSync(path.join(diagnostics, file), 'utf8'))
    // Do not touch any application or process outside this disposable sandbox.
    expect(JSON.stringify(runner.argv).replaceAll('\\\\', '/')).toContain(sandbox.hermesHome.replaceAll('\\', '/'))
    expect(Number.isInteger(runner.pid) && runner.pid > 0).toBe(true)
    execFileSync('taskkill.exe', ['/PID', String(runner.pid), '/T', '/F'], { windowsHide: true })
    terminated = true
    return { text: ['Runner intentionally terminated by isolated failure-injection eval.'] }
  } }])
  provider.script('U1-releaseexit', [{ toolCalls: [{ name: 'message_agent', args: { target: '', message: '', release_review: {
    action: 'start', release: 'desktop-eval-earlyexit', evidence_urls: [], required_checks: ['build', 'tests']
  } } }] }, { text: ['Assignment queued, not complete.'] }])
  const { app, page } = await launchCoreApp(coreAppEnv(sandbox, { ...releaseDependencyEnv(), HERMES_DM_LAUNCH_DIAGNOSTICS: diagnostics }))
  try {
    await waitForInteractive(app, page)
    await send(page, 'U1-releaseexit Check whether this release is ready: desktop-eval-earlyexit')
    const card = page.getByTestId('release-review').filter({ visible: true }).first()
    await expect(card).toHaveAttribute('data-status', 'completed', { timeout: 120_000 })
    await expect(card).toContainText("Couldn't run")
    await expect(card).toContainText('Do not ship')
    await expect(card.getByTestId('release-review-readiness')).toHaveText('Inconclusive')
    expect(terminated).toBe(true)
    const sid = await currentSessionId(page)
    const file = path.join(sandbox.hermesHome, 'release-readiness', crypto.createHash('sha256').update(sid).digest('hex'), 'workflows.json')
    const state = Object.values(JSON.parse(fs.readFileSync(file, 'utf8')))[0] as any
    expect(state.completion_receipt.process_id).toBe(state.process_id)
    expect(state.completion_receipt.exit_code).not.toBe(0)
    expect(state.final.checks.every((check: any) => check.status === 'could_not_run')).toBe(true)
    await test.info().attach('early-exit-receipt', { body: JSON.stringify(state, null, 2), contentType: 'application/json' })
    await page.reload()
    await waitForInteractive(app, page)
    await expect(page.getByTestId('release-review').filter({ visible: true }).first()).toContainText("Couldn't run")
    await page.screenshot({ path: test.info().outputPath('early-exit-original-card.png') })
  } finally {
    await app.close().catch(() => undefined)
    await provider.close()
    sandbox.cleanup()
  }
})
