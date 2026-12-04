// @vitest-environment jsdom
import {afterEach, beforeAll, beforeEach, describe, expect, it, vi} from 'vitest'
import {cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react'
import {api} from '../api/client'
import type {DockReport, LedgerDifference} from '../api/types'
import {translateUi} from '../i18n'
import {ScanUpdate, pendingBatch} from './ScanUpdate'

// vi.mock 会提升到文件顶部：错误类必须用 vi.hoisted 提前定义。
const {MockApiError} = vi.hoisted(() => {
  class HoistedApiError extends Error {
    code: string
    constructor(code: string, message: string) {super(message); this.code = code}
  }
  return {MockApiError: HoistedApiError}
})
vi.mock('../api/client', () => ({api: {request: vi.fn()}, ApiError: MockApiError}))
const connection = vi.hoisted(() => ({value: 'ready'}))
// 实例列表由各用例替换：区域支持与“切实例后预览作废”都靠它。
const app = vi.hoisted(() => ({instances: [] as unknown[]}))
vi.mock('../app/context', () => ({useConnection: () => connection.value, useApp: () => ({
  ui: (key: Parameters<typeof translateUi>[1]) => translateUi('zh-CN', key), instances: app.instances, notify: vi.fn(),
})}))

const report: DockReport = {instance: 'test', revision: 'r1', updated_at: '', min_level: 1, max_level: 125,
  ships: [], complete: false, review_count: 0, source: 'empty', pending_revision: null, pending_changes: []}
const onReport = vi.fn(), onBusy = vi.fn()
function page(value: DockReport | undefined, locked = false) {
  return render(<ScanUpdate instance="test" report={value} locked={locked} onReport={onReport} onBusy={onBusy}/>)
}
const instance = (region: 'cn' | 'en' | 'jp' | 'tw', status = 'idle', name = 'test') =>
  ({name, status, serial: '', server: region, region, currentTask: null})
beforeEach(() => {
  localStorage.clear(); connection.value = 'ready'; vi.clearAllMocks()
  app.instances = []
  vi.mocked(api.request).mockReset()
})
afterEach(() => {cleanup(); vi.restoreAllMocks()})
beforeAll(() => {
  // jsdom 的 <dialog> 没有 showModal/close；批量预览弹窗靠它们挂载。
  HTMLDialogElement.prototype.showModal = function () {this.open = true}
  HTMLDialogElement.prototype.close = function () {this.open = false}
})

describe('ship JSON export', () => {
  it('disables export before data loads, while locked, and while disconnected', () => {
    const view = page(undefined)
    expect(screen.getByRole<HTMLButtonElement>('button', {name: '导出舰船 JSON'}).disabled).toBe(true)
    view.rerender(<ScanUpdate instance="test" report={report} locked onReport={onReport} onBusy={onBusy}/>)
    expect(screen.getByRole<HTMLButtonElement>('button', {name: '导出舰船 JSON'}).disabled).toBe(true)
    connection.value = 'closed'
    view.rerender(<ScanUpdate instance="test" report={report} locked={false} onReport={onReport} onBusy={onBusy}/>)
    expect(screen.getByRole<HTMLButtonElement>('button', {name: '导出舰船 JSON'}).disabled).toBe(true)
    expect(api.request).not.toHaveBeenCalled()
  })

  it('reports a failed refresh without downloading or changing saved data', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    vi.mocked(api.request).mockRejectedValueOnce(new Error('export unavailable'))
    page(report)
    fireEvent.click(screen.getByRole('button', {name: '导出舰船 JSON'}))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('export unavailable'))
    expect(api.request).toHaveBeenCalledExactlyOnceWith('dock.report', {instance: 'test'})
    expect(click).not.toHaveBeenCalled()
    expect(onReport).not.toHaveBeenCalled()
    expect(onBusy.mock.calls).toEqual([[true], [false]])
  })
})

/* Add by MHY, 移植 upstream_nanoda：dock.applyPending 的预览、确认与版本冲突回归。 */

const pendingChanges: LedgerDifference[] = [
  {id: 'ship:1', kind: 'ship', operation: 'update', ship_id: 1, group_type: 100, name: '航母甲',
    before: {level: 100}, after: {level: 120}, fields: ['level'], candidates: []},
  {id: 'ship:2', kind: 'ship', operation: 'remove', ship_id: 2, group_type: 200, name: '战列乙',
    before: {level: 80}, after: null, fields: [], candidates: []},
  {id: 'ship:3', kind: 'ship', operation: 'resolve', ship_id: null, group_type: 400, name: '同名丙',
    before: null, after: {name: '同名丙'}, fields: [], candidates: [{id: 9, name: '同名丙', level: 100}]},
]
const pendingReport = (overrides: Partial<DockReport> = {}): DockReport => ({...report, instance: 'test',
  ships: [{id: 1, group_type: 100, name: '航母甲', level: 120, rarity: 'SSR', base_rarity: 'SSR', extra_exp: null,
    review: false, source: 'scan', full_star: true, form: null}],
  pending_revision: 'p1', pending_changes: pendingChanges, ...overrides})

describe('batch apply of pending differences', () => {
  it('previews every applicable change and only then applies the batch', async () => {
    const batch = pendingBatch(pendingChanges)
    expect(batch.counts).toEqual({add: 0, update: 1, remove: 1, resolve: 1})
    expect(batch.batchCount).toBe(2)

    const applied = pendingReport({revision: 'r2', pending_revision: null, pending_changes: []})
    vi.mocked(api.request).mockResolvedValue(applied)
    page(pendingReport())

    fireEvent.click(screen.getByRole('button', {name: /应用全部可确认差异/}))
    const dialog = await waitFor(() => {const element = document.querySelector('dialog'); expect(element).toBeTruthy(); return element as HTMLElement})
    // 预览列出整批差异；需要逐条指定目标的 resolve 不在其中。
    const items = [...dialog.querySelectorAll('.ledger-batch-preview li')].map(item => item.textContent)
    expect(items).toHaveLength(2)
    expect(items[0]).toContain('航母甲')
    expect(items[1]).toContain('战列乙')
    expect(items.join(' ')).not.toContain('同名丙')
    expect(api.request).not.toHaveBeenCalledWith('dock.applyPending', expect.anything())

    fireEvent.click(within(dialog).getByRole('button', {name: '确认批量应用'}))
    await waitFor(() => expect(api.request).toHaveBeenCalledWith('dock.applyPending', {instance: 'test', revision: 'r1', pending_revision: 'p1'}))
    await waitFor(() => expect(onReport).toHaveBeenCalledWith(applied))
  })

  it('refreshes the pending differences when the batch conflicts', async () => {
    const latest = pendingReport({revision: 'r2', pending_revision: 'p2', pending_changes: []})
    vi.mocked(api.request).mockImplementation(((method: string) => {
      if (method === 'dock.applyPending') return Promise.reject(new MockApiError('CONFLICT', '待采纳数据已变化，请重新载入'))
      if (method === 'dock.report') return Promise.resolve(latest)
      return Promise.resolve(undefined)
    }) as typeof api.request)
    page(pendingReport())

    fireEvent.click(screen.getByRole('button', {name: /应用全部可确认差异/}))
    const dialog = await waitFor(() => document.querySelector('dialog') as HTMLElement)
    fireEvent.click(within(dialog).getByRole('button', {name: '确认批量应用'}))

    await waitFor(() => expect(api.request).toHaveBeenCalledWith('dock.report', {instance: 'test'}))
    await waitFor(() => expect(onReport).toHaveBeenCalledWith(latest))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('待采纳数据已变化，请重新载入'))
  })
})

describe('scan availability by game region', () => {
  const scanButton = () => screen.getByRole<HTMLButtonElement>('button', {name: '扫描船坞'})

  it('allows CN and EN, which the dock scanner supports', () => {
    for (const region of ['cn', 'en'] as const) {
      app.instances = [instance(region)]
      const view = page(report)
      expect(scanButton().disabled, region).toBe(false)
      expect(scanButton().title, region).toBe('')
      view.unmount()
    }
  })

  it('keeps JP and TW blocked with the unsupported hint', () => {
    for (const region of ['jp', 'tw'] as const) {
      app.instances = [instance(region)]
      const view = page(report)
      expect(scanButton().disabled, region).toBe(true)
      expect(scanButton().title, region).toContain('目前仅支持国服与国际服')
      view.unmount()
    }
  })
})

describe('instance scan settings', () => {
  const box = (name: string) => screen.getByRole<HTMLInputElement>('checkbox', {name})
  const configured = {...report, scan_attributes: true, scan_skills: false, overwrite_scan: true}
  it('reads late instance settings and leaves untouched detail flags out of the write', async () => {
    app.instances = [instance('cn')]
    localStorage.setItem('azurpilot.fleet-view.v1.test.scan.attributes', 'false')
    const view = page(undefined)
    view.rerender(<ScanUpdate instance="test" report={configured} locked={false} onReport={onReport} onBusy={onBusy}/>)
    expect(box('扫描基础属性').checked).toBe(true)
    expect(box('扫描技能等级').checked).toBe(false)
    expect(box('覆盖扫描').checked).toBe(true)
    expect(api.request).not.toHaveBeenCalled()
    vi.mocked(api.request).mockResolvedValue(configured)
    fireEvent.click(screen.getByRole('button', {name: '扫描船坞'}))
    await waitFor(() => expect(api.request).toHaveBeenCalledWith('dock.configure', {
      instance: 'test', min_level: 1, max_level: 125, overwrite_scan: true,
    }))
  })

  it('sends the edited flag and forces a partial scan to stay partial', async () => {
    app.instances = [instance('en')]
    vi.mocked(api.request).mockResolvedValue(configured)
    page(configured)
    fireEvent.click(box('扫描技能等级'))
    fireEvent.change(screen.getAllByRole('spinbutton')[0], {target: {value: '60'}})
    expect(box('覆盖扫描').disabled).toBe(true)
    expect(box('覆盖扫描').checked).toBe(false)
    fireEvent.click(screen.getByRole('button', {name: '扫描船坞'}))
    await waitFor(() => expect(api.request).toHaveBeenCalledWith('dock.configure', {
      instance: 'test', min_level: 60, max_level: 125, scan_skills: true, overwrite_scan: false,
    }))
  })
})

describe('batch preview binding', () => {
  const openPreview = () => {
    fireEvent.click(screen.getByRole('button', {name: /应用全部可确认差异/}))
    return waitFor(() => {const element = document.querySelector('dialog'); expect(element).toBeTruthy(); return element as HTMLElement})
  }
  it('drops the preview when the ledger revision changes, without writing', async () => {
    app.instances = [instance('cn')]
    const view = page(pendingReport())
    await openPreview()
    // 差异版本没变、账本版本变了：预览作废，不能悄悄改用新 revision 提交。
    view.rerender(<ScanUpdate instance="test" report={pendingReport({revision: 'r2'})} locked={false} onReport={onReport} onBusy={onBusy}/>)
    await waitFor(() => expect(document.querySelector('dialog')).toBeNull())
    expect(api.request).not.toHaveBeenCalledWith('dock.applyPending', expect.anything())
  })

  it('drops the preview when the instance changes, without writing', async () => {
    app.instances = [instance('cn')]
    const view = page(pendingReport())
    await openPreview()
    view.rerender(<ScanUpdate instance="other" report={pendingReport({instance: 'other'})} locked={false} onReport={onReport} onBusy={onBusy}/>)
    await waitFor(() => expect(document.querySelector('dialog')).toBeNull())
    expect(api.request).not.toHaveBeenCalledWith('dock.applyPending', expect.anything())
  })
})
