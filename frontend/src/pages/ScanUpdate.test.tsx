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
vi.mock('../app/context', () => ({useConnection: () => connection.value, useApp: () => ({
  ui: (key: Parameters<typeof translateUi>[1]) => translateUi('zh-CN', key), instances: [], notify: vi.fn(),
})}))

const report: DockReport = {instance: 'test', revision: 'r1', updated_at: '', min_level: 1, max_level: 125,
  ships: [], complete: false, review_count: 0, source: 'empty', pending_revision: null, pending_changes: []}
const onReport = vi.fn(), onBusy = vi.fn()
function page(value: DockReport | undefined, locked = false) {
  return render(<ScanUpdate instance="test" report={value} locked={locked} onReport={onReport} onBusy={onBusy}/>)
}
beforeEach(() => {
  localStorage.clear(); connection.value = 'ready'; vi.clearAllMocks()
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
