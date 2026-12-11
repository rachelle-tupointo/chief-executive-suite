import { compactNumber } from '@hermes/shared'
import { useStore } from '@nanostores/react'
import { useQuery } from '@tanstack/react-query'
import { type ReactNode, useCallback, useDeferredValue, useMemo, useRef, useState } from 'react'

import { ArchiveSkillConfirmDialog } from '@/app/learning/archive-skill-confirm-dialog'
import { CodeEditor } from '@/components/chat/code-editor'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  browseCapabilitySkills,
  editLearningNode,
  getLearningNode,
  getOfficialSkills,
  type ProfileScope,
  profileScopeKey,
  setSkillEnabled
} from '@/hermes'
import { useI18n } from '@/i18n'
import { Loader2 } from '@/lib/icons'
import { Codecs, persistentAtom } from '@/lib/persisted'
import { queryClient } from '@/lib/query-client'
import { invalidateSlashCompletions } from '@/lib/slash-completion-cache'
import { useStoreSelector } from '@/lib/use-session-slice'
import {
  $hubActions,
  installHubSkill,
  notifyHubActionFailed,
  OFFICIAL_SKILLS_KEY,
  UPDATE_ALL_KEY,
  updateHubSkills
} from '@/store/hub-actions'
import { notify, notifyError } from '@/store/notifications'
import type { OfficialSkillInfo, SkillInfo } from '@/types/hermes'

import {
  CapRow,
  DetailColumn,
  DetailPane,
  ListColumn,
  ListStrip,
  ListStripMenu,
  type ListStripMenuToggle,
  MasterDetail
} from '../../master-detail'
import { prettyName } from '../../settings/helpers'
import { CapabilityEmpty, SortButton } from '../primitives'

import { OfficialSkillDetail } from './official-skill-detail'
import { SkillDetail } from './skill-detail'
import { categoryFor, filteredOfficial, filteredSkills, skillsQueryKey, usageOf } from './skills-data'

// Sort direction for the Skills list — persisted so the tab remembers
// most/least-used across navigations and restarts.
const $skillsSortDesc = persistentAtom('hermes.desktop.capabilities.skillsSortDesc', true, Codecs.bool)

// Row subtitle: category, with non-default origins badged.
function skillSubtitle(skill: SkillInfo): ReactNode {
  const category = prettyName(categoryFor(skill))
  const provenance = skill.provenance

  return (
    <>
      <span className="truncate">{category}</span>
      {provenance === 'agent' && (
        <Badge className="shrink-0 normal-case" variant="default">
          learned
        </Badge>
      )}
      {provenance === 'hub' && (
        <Badge className="shrink-0 normal-case" variant="muted">
          hub
        </Badge>
      )}
    </>
  )
}

interface SkillsTabProps {
  /** The scope's skill list, straight from the shell's query. */
  skills: SkillInfo[]
  /** The (connection, profile) scope every read and write routes to. */
  profile: ProfileScope
  query: string
  /** Page-level refresh: a saved skill edit reloads the same way the refresh
   *  hotkey does, counts and slash completions included. */
  onRefresh: () => void
}

/** The Skills tab: installed skills, official optional skills, and learned-skill editing. */
export function SkillsTab({ onRefresh, profile, query, skills }: SkillsTabProps) {
  const { t } = useI18n()
  const skillsSortDesc = useStore($skillsSortDesc)
  const [category, setCategory] = useState('')
  const [source, setSource] = useState('')
  const [bulkBusy, setBulkBusy] = useState(false)
  const [selectedSkill, setSelectedSkill] = useState<string | null>(null)
  const [selectedOfficial, setSelectedOfficial] = useState<string | null>(null)

  const official = useQuery({
    queryKey: [...OFFICIAL_SKILLS_KEY, profileScopeKey(profile)],
    queryFn: () => getOfficialSkills(profile),
    staleTime: 60_000,
    retry: false
  })

  const catalogQuery = useDeferredValue(query.trim())
  const catalog = useQuery({
    queryKey: ['capabilities-skill-catalog', profileScopeKey(profile), catalogQuery],
    queryFn: () => browseCapabilitySkills(catalogQuery, profile),
    staleTime: 60_000,
    retry: false
  })
  const updating = useStoreSelector($hubActions, actions => actions[UPDATE_ALL_KEY]?.running ?? false)
  const pendingInstalls = useRef(new Set<string>())

  // Learned/local skills are editable + archivable, mirroring the memory
  // graph (same /api/learning/node endpoints — delete archives, restorable
  // via `hermes curator restore`).
  const [skillEditor, setSkillEditor] = useState<null | { content: string; name: string }>(null)
  const [skillDraft, setSkillDraft] = useState('')
  const [skillSaving, setSkillSaving] = useState(false)
  const [archiveTarget, setArchiveTarget] = useState<null | string>(null)

  // Optimistic write-through against the scoped Skills key: toggles/bulk/
  // archive repaint instantly; the next background refetch reconciles.
  const setSkills = useCallback(
    (fn: (cur: SkillInfo[] | undefined) => SkillInfo[] | undefined) =>
      queryClient.setQueryData<SkillInfo[]>(skillsQueryKey(profile), prev => fn(prev) ?? prev),
    [profile]
  )

  const visibleSkills = useMemo(() => filteredSkills(skills, query, skillsSortDesc), [query, skills, skillsSortDesc])

  // Installed-name set stays unfiltered so search cannot make a skill look absent.
  const installedSkillNames = useMemo(() => new Set(skills.map(s => s.name)), [skills])

  const availableSkills = useMemo(() => {
    const officialRows = official.data?.skills ?? []
    const officialNames = new Set(officialRows.map(skill => skill.name))
    const rows = new Map<string, OfficialSkillInfo & { source: string }>()

    for (const skill of filteredOfficial(officialRows, query)) {
      if (!skill.installed && !installedSkillNames.has(skill.name)) {
        rows.set(skill.name, { ...skill, source: 'official' })
      }
    }

    if (catalogQuery === query.trim()) {
      for (const skill of catalog.data ?? []) {
        if (!rows.has(skill.name) && !officialNames.has(skill.name) && !installedSkillNames.has(skill.name)) {
          rows.set(skill.name, { ...skill, category: skill.source, installed: false })
        }
      }
    }

    return [...rows.values()]
  }, [catalog.data, catalogQuery, installedSkillNames, official.data, query])

  const categories = [...new Set([...visibleSkills.map(categoryFor), ...availableSkills.map(skill => skill.category)])]
    .filter(Boolean)
    .sort()
  const sources = [...new Set(availableSkills.map(skill => skill.source))].sort()
  const visibleInstalled = visibleSkills.filter(skill => !category || categoryFor(skill) === category)
  const visibleOfficial = availableSkills.filter(
    skill => (!category || skill.category === category) && (!source || skill.source === source)
  )

  const runningInstallKey = useStoreSelector($hubActions, actions =>
    Object.keys(actions)
      .filter(key => actions[key]?.running)
      .sort()
      .join('|')
  )

  const runningInstalls = useMemo(() => new Set(runningInstallKey.split('|').filter(Boolean)), [runningInstallKey])

  // Keep a valid selection: fall back to the first visible row when the
  // current selection is filtered out (or nothing is selected yet).
  const activeSkill = useMemo(
    () => visibleInstalled.find(s => s.name === selectedSkill) ?? visibleInstalled[0] ?? null,
    [selectedSkill, visibleInstalled]
  )

  const activeOfficial = useMemo(
    () => visibleOfficial.find(skill => skill.identifier === selectedOfficial) ?? null,
    [selectedOfficial, visibleOfficial]
  )

  function handleInstallOfficial(skill: OfficialSkillInfo) {
    if (pendingInstalls.current.has(skill.name) || installedSkillNames.has(skill.name)) {
      return
    }

    pendingInstalls.current.add(skill.name)
    notify({
      kind: 'success',
      title: t.skills.hub.installStarted(skill.name),
      message: t.skills.hub.actionLog
    })
    void installHubSkill(skill.identifier, profile)
      .catch(err => notifyHubActionFailed(err, t.skills.hub.actionFailed, skill.name, profile))
      .finally(() => pendingInstalls.current.delete(skill.name))
  }

  async function handleToggleSkill(skill: SkillInfo, enabled: boolean) {
    setSkills(current => current?.map(row => (row.name === skill.name ? { ...row, enabled } : row)) ?? current)

    try {
      await setSkillEnabled(skill.name, enabled, profile)
      // A disabled skill loses its `/name` command, so the composer's cached
      // `/` list has to be dropped along with the row repaint.
      invalidateSlashCompletions()
    } catch (err) {
      setSkills(
        current => current?.map(row => (row.name === skill.name ? { ...row, enabled: !enabled } : row)) ?? current
      )
      notifyError(err, t.skills.failedToUpdate(skill.name))
    }
  }

  // Sequential on purpose: each toggle is a config read-modify-write on the
  // backend; parallel calls would race the disabled-list save.
  async function bulkApply(targets: SkillInfo[], enabled: boolean) {
    if (bulkBusy || targets.length === 0) {
      return
    }

    setBulkBusy(true)

    let done = 0

    try {
      for (const row of targets) {
        await setSkillEnabled(row.name, enabled, profile)
        setSkills(cur => cur?.map(r => (r.name === row.name ? { ...r, enabled } : r)) ?? cur)
        done += 1
      }

      notify({ kind: 'success', title: t.skills.bulkUpdated(done), message: '' })
    } catch (err) {
      notifyError(err, t.skills.failedToUpdate(t.skills.tabSkills))
    } finally {
      invalidateSlashCompletions()
      setBulkBusy(false)
    }
  }

  // Bulk actions ("All" master switch, "Disable unused") and the master-switch
  // state target the WHOLE tab, never the search-filtered view — a tab-wide
  // control that silently scoped to the current query would be a lie.
  const allEnabled = skills.length > 0 && skills.every(s => s.enabled)

  // One switch line covering enable-all/disable-all.
  const bulkSwitch: ListStripMenuToggle = {
    checked: allEnabled,
    disabled: bulkBusy,
    label: t.skills.all,
    onToggle: checked =>
      void bulkApply(
        skills.filter(row => row.enabled !== checked),
        checked
      )
  }

  // "Never used" = zero recorded activity. The pruning move for a 100+ skill
  // install: keep the workhorses, shed the noise.
  const disableUnused = () =>
    bulkApply(
      skills.filter(skill => skill.enabled && usageOf(skill) === 0),
      false
    )

  const openSkillEditor = async (name: string) => {
    try {
      const node = await getLearningNode(name, profile)

      setSkillEditor({ content: node.content, name })
      setSkillDraft(node.content)
    } catch (err) {
      notifyError(err, name)
    }
  }

  const saveSkillEdit = async () => {
    if (!skillEditor) {
      return
    }

    setSkillSaving(true)

    try {
      await editLearningNode(skillEditor.name, skillDraft, profile)
      notify({
        kind: 'success',
        title: t.skills.skillUpdated,
        message: t.skills.appliesToNewSessions(skillEditor.name)
      })
      setSkillEditor(null)
      onRefresh()
    } catch (err) {
      notifyError(err, skillEditor.name)
    } finally {
      setSkillSaving(false)
    }
  }

  const skillEditorPane = skillEditor && (
    <DetailPane
      actions={
        <Button disabled={skillSaving} onClick={() => void saveSkillEdit()} size="xs">
          {skillSaving ? t.common.saving : t.common.save}
        </Button>
      }
      id="skill-editor"
      onClose={() => setSkillEditor(null)}
      title={<span className="text-[0.68rem] font-normal text-muted-foreground/60">{skillEditor.name}/SKILL.md</span>}
    >
      <CodeEditor
        filePath="SKILL.md"
        initialValue={skillEditor.content}
        key={skillEditor.name}
        onCancel={() => setSkillEditor(null)}
        onChange={setSkillDraft}
        onSave={() => void saveSkillEdit()}
      />
    </DetailPane>
  )

  return (
    <>
      <MasterDetail pane={skillEditorPane} resizeId="capabilities-split" split="wide">
        <ListColumn
          header={
            <ListStrip
              left={
                <div className="flex flex-wrap items-center gap-2">
                  <SortButton desc={skillsSortDesc} onFlip={() => $skillsSortDesc.set(!$skillsSortDesc.get())} />
                  <select
                    aria-label="Skill category"
                    className="max-w-28 rounded bg-background text-xs text-muted-foreground"
                    onChange={event => setCategory(event.target.value)}
                    value={category}
                  >
                    <option value="">All categories</option>
                    {[...new Set([category, ...categories])].filter(Boolean).map(value => (
                      <option key={value} value={value}>
                        {prettyName(value)}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="Available skill source"
                    className="max-w-28 rounded bg-background text-xs text-muted-foreground"
                    onChange={event => setSource(event.target.value)}
                    value={source}
                  >
                    <option value="">All sources</option>
                    {[...new Set([source, ...sources])].filter(Boolean).map(value => (
                      <option key={value} value={value}>
                        {prettyName(value)}
                      </option>
                    ))}
                  </select>
                </div>
              }
              right={
                <ListStripMenu
                  items={[
                    {
                      disabled: updating,
                      label: updating ? t.skills.hub.updating : t.skills.hub.updateAll,
                      onSelect: () => {
                        notify({
                          kind: 'success',
                          title: t.skills.hub.updateStarted,
                          message: t.skills.hub.actionLog
                        })
                        void updateHubSkills(profile).catch(err => notifyError(err, t.skills.hub.actionFailed))
                      }
                    },
                    {
                      disabled: bulkBusy,
                      label: t.skills.disableUnused,
                      onSelect: () => void disableUnused()
                    }
                  ]}
                  label={t.skills.tabSkills}
                  toggle={bulkSwitch}
                />
              }
            />
          }
        >
          {(official.isError || catalog.isError) && (
            <div
              className="flex items-center justify-between gap-2 px-2 py-1 text-xs text-muted-foreground"
              role="status"
            >
              {t.skills.skillsLoadFailed}
              <Button
                onClick={() => {
                  if (official.isError) void official.refetch()
                  if (catalog.isError) void catalog.refetch()
                }}
                size="xs"
                variant="text"
              >
                {t.skills.refresh}
              </Button>
            </div>
          )}
          {visibleInstalled.length === 0 &&
            visibleOfficial.length === 0 &&
            (official.isPending || catalog.isPending || catalogQuery !== query.trim() ? (
              <div className="px-2 py-1 text-xs text-muted-foreground" role="status">
                {t.skills.loading}
              </div>
            ) : (
              <CapabilityEmpty noun="skills" query={query} />
            ))}
          {visibleInstalled.map(skill => (
            <CapRow
              active={activeOfficial === null && activeSkill?.name === skill.name}
              busy={bulkBusy}
              enabled={skill.enabled}
              key={skill.name}
              meta={usageOf(skill) > 0 ? `×${compactNumber(usageOf(skill))}` : undefined}
              onSelect={() => {
                setSelectedSkill(skill.name)
                setSelectedOfficial(null)
              }}
              onToggle={enabled => void handleToggleSkill(skill, enabled)}
              subtitle={skillSubtitle(skill)}
              title={skill.name}
              toggleLabel={skill.name}
            />
          ))}
          {visibleOfficial.length > 0 && (
            <div className="flex h-7 shrink-0 items-end px-2 pb-1 text-[0.62rem] font-medium uppercase tracking-wide text-(--ui-text-quaternary)">
              {t.skills.officialCatalog}
            </div>
          )}
          {visibleOfficial.map(skill => {
            const installing = runningInstalls.has(skill.identifier)

            return (
              <CapRow
                action={
                  <Button disabled={installing} onClick={() => handleInstallOfficial(skill)} size="xs" variant="text">
                    {installing && <Loader2 className="size-3 animate-spin" />}
                    {installing ? t.skills.hub.installing : t.skills.hub.install}
                  </Button>
                }
                active={activeOfficial?.identifier === skill.identifier}
                enabled={false}
                key={skill.identifier}
                onSelect={() => setSelectedOfficial(skill.identifier)}
                subtitle={prettyName(skill.category || skill.source)}
                title={skill.name}
              />
            )
          })}
        </ListColumn>
        <DetailColumn footer={t.skills.changesApplyNewSessions}>
          {activeOfficial ? (
            <OfficialSkillDetail
              installing={runningInstalls.has(activeOfficial.identifier)}
              onInstall={() => handleInstallOfficial(activeOfficial)}
              profile={profile}
              skill={activeOfficial}
            />
          ) : (
            activeSkill && (
              <SkillDetail
                onArchive={() => setArchiveTarget(activeSkill.name)}
                onEdit={() => void openSkillEditor(activeSkill.name)}
                profile={profile}
                skill={activeSkill}
              />
            )
          )}
        </DetailColumn>
      </MasterDetail>
      {archiveTarget && (
        <ArchiveSkillConfirmDialog
          onApply={() => {
            const name = archiveTarget
            const snapshot = skills

            setSkills(current => current?.filter(skill => skill.name !== name) ?? current)
            invalidateSlashCompletions()

            if (skillEditor?.name === name) {
              setSkillEditor(null)
            }

            return () => setSkills(() => snapshot)
          }}
          onClose={() => setArchiveTarget(null)}
          onFailure={(err, name) => notifyError(err, name)}
          open
          profile={profile}
          skillId={archiveTarget}
          skillName={archiveTarget}
        />
      )}
    </>
  )
}
