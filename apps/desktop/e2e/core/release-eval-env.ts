import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

import { REPO_ROOT } from './harness'

/** Borrow only the checkout's committed dependency environment, never its profile or credentials. */
export function releaseDependencyEnv(): Record<string, string> {
  const owner = path.dirname(REPO_ROOT)
  const key = crypto.createHash('sha256').update(fs.realpathSync(REPO_ROOT)).digest('hex').slice(0, 16)
  const factsFile = path.join(owner, 'installs', key, 'facts.json')
  if (!fs.existsSync(factsFile)) {return {}}
  const generation = JSON.parse(fs.readFileSync(factsFile, 'utf8')).packages?.venv?.environment
  if (typeof generation !== 'string' || !path.isAbsolute(generation) || !fs.existsSync(path.join(generation, 'pyvenv.cfg'))) {
    throw new Error('Release eval requires an existing committed dependency generation; no install/repair attempted')
  }
  return { HERMES_DEPENDENCY_INSTALL: REPO_ROOT, HERMES_DEPENDENCY_HOME: owner, HERMES_DEPENDENCY_GENERATION: generation }
}
