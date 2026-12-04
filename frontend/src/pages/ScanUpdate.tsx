import {useEffect, useRef, useState} from 'react'
import type {ChangeEvent} from 'react'
import {api, ApiError} from '../api/client'
import type {DockReport, LedgerDifference} from '../api/types'
import {useApp, useConnection} from '../app/context'
import {ErrorBox, Loading, Modal} from '../components/ui'
import type {MindShip} from '../mind/types'
import type {UiKey} from '../i18n'
import {useFleetPreference} from '../fleet-tech/preferences'
import type {Parameters} from '../api/generated'

// Add by MHY, 移植 upstream_nanoda：船坞扫描可额外读取基础属性/技能等级，并支持整船替换。
type DockConfigureParams = Parameters['dock.configure'] & {scan_attributes?: boolean; scan_skills?: boolean; overwrite_scan?: boolean}
// dock.applyPending 由后端生成契约后进入 Parameters；生成前用局部描述调用，生成后自然收敛。
type DockApplyPendingParams = {instance: string; revision: string; pending_revision: string}
/** 预览时绑定的三个版本：实例、账本版本与待确认差异版本，提交时只传这两个版本。 */
type BatchPreview = {instance: string; revision: string; pending_revision: string}
const requestApplyPending = (params: DockApplyPendingParams) =>
  (api as unknown as {request: (method: 'dock.applyPending', params: DockApplyPendingParams) => Promise<DockReport>})
    .request('dock.applyPending', params)

/** 批量应用的预览：只有 add/update/remove 会被整批采纳，resolve 需要逐条指定目标卡片。 */
export function pendingBatch(changes: LedgerDifference[]) {
  const counts = {add: 0, update: 0, remove: 0, resolve: 0}
  for (const item of changes) counts[item.operation] += 1
  const applicable = changes.filter(item => item.operation !== 'resolve')
  return {counts, applicable, batchCount: applicable.length}
}

const operationLabels = {
  add: 'analysis.operationAdd', update: 'analysis.operationUpdate',
  remove: 'analysis.operationRemove', resolve: 'analysis.operationResolve',
} as const satisfies Record<LedgerDifference['operation'], UiKey>
const fieldLabels = {
  name: 'analysis.name', level: 'analysis.level', extra_exp: 'analysis.extraExp',
  form: 'analysis.form', owned: 'analysis.owned', full_star: 'analysis.fullStar', lv120: 'analysis.lv120',
} as const satisfies Record<string, UiKey>
function isDisplayField(key: string): key is keyof typeof fieldLabels {
  return Object.hasOwn(fieldLabels, key)
}

export function safeScanChanges(changes: LedgerDifference[]) {return changes.filter(item => item.operation === 'add' || item.operation === 'update')}
export function ScanUpdate({instance, report, locked, onReport, onBusy}: {instance: string; report?: DockReport; locked: boolean; onReport: (report: DockReport) => void; onBusy: (busy: boolean) => void}) {
  const alive = useRef(true)
  useEffect(() => {alive.current = true; return () => {alive.current = false}}, [])
  const publish = (value: DockReport) => {if (alive.current) onReport(value)}
  const {ui, instances, notify} = useApp(), connection = useConnection()
  const [min, setMin] = useFleetPreference<string>(instance, 'scan.min', '1'), [max, setMax] = useFleetPreference<string>(instance, 'scan.max', '125'), [error, setError] = useState(''), [progress, setProgress] = useState('')
  const [attributes, setAttributes] = useFleetPreference<boolean>(instance, 'scan.attributes', false)
  const [skills, setSkills] = useFleetPreference<boolean>(instance, 'scan.skills', false)
  const [overwrite, setOverwrite] = useFleetPreference<boolean>(instance, 'scan.overwrite', false)
  const [savedPath, setSavedPath] = useState('')
  const [targets, setTargets] = useState<Record<string, string>>({}), [removal, setRemoval] = useState('')
  // 批量应用的预览快照：实例、账本版本或差异版本任一项变化就作废，绝不悄悄改用新版本提交。
  const [batchPreview, setBatchPreview] = useState<BatchPreview | null>(null)
  const previewValid = !!batchPreview && !!report && batchPreview.instance === instance
    && batchPreview.revision === report.revision && batchPreview.pending_revision === report.pending_revision
  useEffect(() => {setTargets({}); setRemoval('')}, [report?.pending_revision])
  useEffect(() => {setBatchPreview(null)}, [instance, report?.revision, report?.pending_revision])
  const current = instances.find(item => item.name === instance), scanning = current?.status === 'running' && ['DockScan', 'dock_scan'].includes(current.currentTask ?? '')
  const pending = report?.pending_changes ?? [], safe = safeScanChanges(pending)
  const {counts, applicable, batchCount} = pendingBatch(pending)
  const reading = report?.pending_read
  const disabled = locked || connection !== 'ready' || !report
  // Add by MHY：后端船坞扫描只支持 cn/en；jp/tw 仍按语种限制，不要顺手放开其它仅国服的任务。
  const startReason = pending.length ? ui('analysis.pendingBlock') : !current || current.status === 'running' || current.status === 'updating' ? ui('mind.scanRunning') : current.region && !['cn', 'en'].includes(current.region) ? ui('mind.scanUnsupported') : ''
  async function action(work: () => Promise<void>) {
    if (disabled) return
    onBusy(true); setError('')
    try {await work()} catch (e) {if (alive.current) setError((e as Error).message)} finally {if (alive.current) onBusy(false)}
  }
  async function run() {
    if (startReason) return
    await action(async () => {
      const low = Number(min), high = Number(max)
      if (!min.trim() || !max.trim() || !Number.isInteger(low) || !Number.isInteger(high) || low < 1 || high > 125 || low > high) throw new Error(ui('mind.invalidRange'))
      const configure: DockConfigureParams = {instance, min_level: low, max_level: high,
        scan_attributes: attributes, scan_skills: skills, overwrite_scan: overwrite && high >= 125 && low <= 1}
      publish(await api.request('dock.configure', configure))
      if (!alive.current) return
      await api.request('tasks.run', {instance, task: 'DockScan'}); notify(ui('mind.scanStarted'))
    })
  }
  async function exportShips() {
    await action(async () => {
      const latest = await api.request('dock.report', {instance})
      if (!alive.current) return
      publish(latest)
      const exportedAt = new Date().toISOString()
      const blob = new Blob([JSON.stringify({version: 1, exported_at: exportedAt, ...latest}, null, 2) + '\n'], {type: 'application/json;charset=utf-8'})
      const filename = `${instance}-ships-${exportedAt.replace(/[:.]/g, '-')}.json`
      // Add by MHY, 移植 upstream_nanoda：优先弹另存为窗口；浏览器不支持时退回下载。
      const picker = (window as Window & {showSaveFilePicker?: (options: unknown) => Promise<FileSystemFileHandle>}).showSaveFilePicker
      if (picker) {
        try {
          const handle = await picker({suggestedName: filename, types: [{description: 'JSON', accept: {'application/json': ['.json']}}]})
          const writable = await handle.createWritable()
          await writable.write(blob)
          await writable.close()
          setSavedPath(filename)
          return
        } catch (reason) {
          if ((reason as DOMException)?.name === 'AbortError') return
        }
      }
      const url = URL.createObjectURL(blob), link = document.createElement('a')
      link.href = url
      link.download = filename
      document.body.appendChild(link)
      try {link.click()} finally {link.remove(); setTimeout(() => URL.revokeObjectURL(url), 0)}
    })
  }
  async function upload(event: ChangeEvent<HTMLInputElement>, screenshot: boolean) {
    const files = Array.from(event.target.files ?? []); event.target.value = ''
    if (!files.length || pending.length) return
    await action(async () => {
      const ships: MindShip[] = []
      for (const file of files) {
        if (!alive.current) return
        if (file.size > 5_500_000) throw new Error(ui('mind.tooMany'))
        setProgress(file.name)
        const content = await new Promise<string>((resolve, reject) => {const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(',')[1] ?? ''); reader.onerror = () => reject(reader.error); reader.readAsDataURL(file)})
        const value = await api.request(screenshot ? 'mind.recognize' : 'mind.import', {instance, filename: file.name, content})
        ships.push(...value.ships)
      }
      if (!alive.current) return
      publish(await api.request('dock.stageImport', {instance, revision: report!.revision, ships})); setProgress(ui('analysis.received'))
    })
  }
  async function applyPending() {
    const preview = batchPreview
    setBatchPreview(null)
    // 只在预览快照仍与当前报告一致时提交；只传预览时记下的两个版本。
    if (!preview || !previewValid || !report
      || preview.instance !== instance || preview.revision !== report.revision || preview.pending_revision !== report.pending_revision) return
    await action(async () => {
      try {
        publish(await requestApplyPending({instance: preview.instance, revision: preview.revision, pending_revision: preview.pending_revision}))
      } catch (error) {
        // 版本冲突（数据或待采纳差异已变）时重新读取一次，界面换成最新的差异再让人确认。
        if (error instanceof ApiError && error.code === 'CONFLICT') publish(await api.request('dock.report', {instance}))
        throw error
      }
    })
  }
  async function review(accept: boolean, items: LedgerDifference[]) {
    await action(async () => {
      publish(await api.request('dock.review', {instance, revision: report!.revision, pending_revision: report!.pending_revision!, decisions: items.map(item => ({id: item.id, accept, ...(accept && item.operation === 'resolve' ? {ship_id: targets[item.id] === 'new' ? null : Number(targets[item.id])} : {})}))}))
    })
  }
  function fieldValue(key: string, value: unknown): string {
    if (key === 'full_star') return ui(value === true ? 'analysis.fullStarYes' : value === false ? 'analysis.fullStarNo' : 'analysis.unknownValue')
    return display(value)
  }
  function display(value: unknown): string {
    if (value === null || value === undefined || value === '') return ui('analysis.unknownValue')
    if (typeof value === 'object') return Object.entries(value).map(([key, item]) => `${key}: ${fieldValue(key, item)}`).join(' / ')
    return String(value)
  }
  function text(value: Record<string, unknown> | null): string {
    if (!value) return '—'
    return Object.entries(value).flatMap(([key, item]) => isDisplayField(key)
      ? [`${ui(fieldLabels[key])}: ${fieldValue(key, item)}`] : []).join(' / ')
  }
  return <div className="fleet-ledger">
    {error && <ErrorBox message={error}/>}{!report && <Loading/>}
    <section className="mind-panel"><h2>1. {ui('analysis.startRead')}</h2><p>{ui('analysis.readFields')}</p><p>{ui('analysis.scanHint')}</p>
      <div className="mind-toolbar"><label>{ui('mind.minLevel')}<input type="number" min={1} max={125} value={min} disabled={disabled || !!startReason} onChange={e => setMin(e.target.value)}/></label><label>{ui('mind.maxLevel')}<input type="number" min={1} max={125} value={max} disabled={disabled || !!startReason} onChange={e => setMax(e.target.value)}/></label><button className="button primary" disabled={disabled || !!startReason} title={startReason} onClick={() => void run()}>{ui('analysis.scan')}</button>{scanning && <button className="button secondary" disabled={disabled} onClick={() => void action(async () => {await api.request('scheduler.stop', {instance})})}>{ui('mind.stop')}</button>}</div>
      {/* Add by MHY, 移植 upstream_nanoda：详情扫描按需开启，整船替换只在全范围扫描时允许。 */}
      <div className="mind-toolbar ledger-scan-options"><label><input type="checkbox" checked={attributes} disabled={disabled || !!startReason} onChange={e => setAttributes(e.target.checked)}/>{ui('analysis.scanAttributes')}</label><label><input type="checkbox" checked={skills} disabled={disabled || !!startReason} onChange={e => setSkills(e.target.checked)}/>{ui('analysis.scanSkills')}</label><label title={ui('analysis.overwriteHint')}><input type="checkbox" checked={overwrite} disabled={disabled || !!startReason || Number(min) > 1 || Number(max) < 125} onChange={e => setOverwrite(e.target.checked)}/>{ui('analysis.overwriteScan')}</label></div>
      {overwrite && <p className="muted">{ui('analysis.overwriteHint')}</p>}
      <div className="mind-toolbar"><label className="button secondary file-button">{ui('mind.import')}<input type="file" accept=".json,.csv,.xlsx" multiple disabled={disabled || !!pending.length} onChange={event => void upload(event, false)}/></label><label className="button secondary file-button">{ui('mind.screenshots')}<input type="file" accept="image/*" multiple disabled={disabled || !!pending.length} onChange={event => void upload(event, true)}/></label><button className="button secondary" disabled={disabled} title={ui('analysis.exportHint')} onClick={() => void exportShips()}>{ui('analysis.exportJson')}</button></div>
      <p>{ui('analysis.exportHint')}</p>{savedPath && <p role="status">{ui('analysis.exportSaved')} {savedPath}</p>}
      {!!pending.length && <p role="status">{ui('analysis.pendingBlock')}</p>}
      <details><summary>{ui('analysis.importLegacy')}</summary><p>{ui('analysis.legacyHint')}</p><button className="button secondary" disabled={disabled || !!pending.length || report?.legacy_imported} onClick={() => void action(async () => {publish(await api.request('dock.importLegacy', {instance, revision: report!.revision})); setProgress(ui('analysis.received'))})}>{ui(report?.legacy_imported ? 'analysis.legacyImported' : 'analysis.importLegacy')}</button></details>
    </section>
    <section className="mind-panel"><h2>2. {ui('analysis.progress')}</h2><p role="status">{scanning ? ui('mind.scanInProgress') : pending.length ? ui('analysis.received') : reading ? ui('analysis.readSaved') : progress || ui('analysis.empty')}</p><p>{ui('analysis.readCount')}: {reading?.observed_count ?? '—'} · {ui('analysis.review')}: {reading?.review_count ?? '—'} · {ui(reading?.complete ? 'analysis.complete' : 'analysis.partial')}</p>{reading && <p>{ui('analysis.time')}: {reading.updated_at} · {reading.source}</p>}<p>{ui('analysis.confirmedCount')}: {report?.ships.length ?? 0} · {ui('analysis.pendingCount')}: {pending.length}</p></section>
    <section className="mind-panel"><h2>3. {ui('analysis.pending')}</h2><p>{ui('analysis.pendingHint')}</p>
      <p>{Object.entries(operationLabels).map(([operation, label]) => `${ui(label)}: ${pending.filter(item => item.operation === operation).length}`).join(' · ')}</p>
      <div className="mind-toolbar">
        {/* 有移除建议时单条采纳仍要二次确认；批量应用要先把整批差异预览一遍再提交。 */}
        {counts.remove > 0 && <button type="button" className="button secondary" disabled={disabled}
          onClick={() => {if (report?.pending_revision) setBatchPreview({instance, revision: report.revision, pending_revision: report.pending_revision})}}>{ui('analysis.applyPending')} ({batchCount})</button>}
        <button className="button primary" disabled={disabled || !safe.length} onClick={() => void review(true, safe)}>{ui('analysis.safeAccept')} ({safe.length})</button><button className="button secondary" disabled={disabled || !pending.length} onClick={() => void review(false, pending)}>{ui('analysis.rejectAll')}</button>
      </div>
      {previewValid && batchPreview && <Modal title={ui('analysis.applyPending')} onClose={() => setBatchPreview(null)}>
        <p>{ui('analysis.applyPendingHint')}</p>
        <p>{ui('analysis.operationAdd')} {counts.add} · {ui('analysis.operationUpdate')} {counts.update} · {ui('analysis.operationRemove')} {counts.remove}</p>
        <ul className="ledger-batch-preview" aria-label={ui('analysis.applyPending')}>
          {applicable.map(item => <li key={item.id}>{ui(operationLabels[item.operation])} · {item.name || item.id}{item.kind === 'ship' ? '' : ` · ${ui(item.kind === 'technology' ? 'analysis.technologyKind' : 'analysis.nationKind')}`}</li>)}
        </ul>
        <div className="multi-options"><button className="button" onClick={() => setBatchPreview(null)}>{ui('common.cancel')}</button><button className="button danger" disabled={disabled} onClick={() => void applyPending()}>{ui('analysis.confirmApplyPending')}</button></div>
      </Modal>}
      {!pending.length && <p>{ui('analysis.noPending')}</p>}
      {pending.map(item => <article className="ledger-difference" key={item.id}><h3>{item.name || ui(item.kind === 'technology' ? 'analysis.technologyKind' : item.kind === 'nation' ? 'analysis.nationKind' : 'analysis.shipKind')} · {ui(operationLabels[item.operation])}</h3><p>{ui('analysis.before')}: {text(item.before)}</p><p>{ui('analysis.after')}: {text(item.after)}</p>
        {item.operation === 'resolve' && <label>{ui('analysis.target')}<select aria-label={`${ui('analysis.target')} ${item.id}`} disabled={disabled} value={targets[item.id] ?? ''} onChange={e => setTargets({...targets, [item.id]: e.target.value})}><option value="">{ui('analysis.chooseTarget')}</option><option value="new">{ui('analysis.addAsNew')}</option>{item.candidates.map(candidate => <option key={candidate.id} value={candidate.id}>{candidate.name} #{candidate.id} · Lv.{candidate.level}</option>)}</select></label>}
        {item.operation === 'remove' && <p>{ui('analysis.retireHint')}</p>}
        <button className="button primary" disabled={disabled || item.operation === 'resolve' && !targets[item.id]} aria-label={`${ui('analysis.accept')} ${item.id}`} onClick={() => {if (item.operation === 'remove' && removal !== item.id) setRemoval(item.id); else void review(true, [item])}}>{ui(item.operation === 'remove' && removal === item.id ? 'analysis.retireConfirm' : 'analysis.accept')}</button>{' '}<button className="button secondary" disabled={disabled} onClick={() => void review(false, [item])}>{ui('analysis.reject')}</button>
      </article>)}
    </section>
  </div>
}
