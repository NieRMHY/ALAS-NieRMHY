// @vitest-environment jsdom
/**
 * @fileoverview 单品历史的取数身份：切物品/切实例/改窗口后的首帧不得显示旧记录，
 * 乱序迟到的旧响应也不能覆盖新结果。
 *
 * Add by MHY, 移植 upstream_nanoda 后补的回归。
 */

import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import {act, cleanup, render, screen} from '@testing-library/react'
import {AppContext, type AppContextValue} from '../app/context'
import {translateUi} from '../i18n'

const request = vi.fn()
vi.mock('../api/client', () => ({
  api: {request: (...args: unknown[]) => request(...args), subscribe: () => () => {}, getSnapshot: () => 'ready'},
}))

const {StorageItemHistory} = await import('./StorageItemHistory')

const context = {
  ui: (key: Parameters<typeof translateUi>[1], params?: Record<string, string | number>) => translateUi('zh-CN', key, params),
  language: 'zh-CN',
} as AppContextValue

const report = (value: number) => ({instance: 'demo', category: 'storage', month: null, metrics: [], tables: [], notes: [],
  axis: [1700000000000000], series: [{key: 'item', label: '物品', icon: 'storage:item', values: [value], sources: ['仓库统计']}]})

const deferred = () => {
  let resolve: (value: unknown) => void = () => {}
  const promise = new Promise(done => {resolve = done})
  return {promise, resolve}
}

const view = (icon: string, instance = 'demo') => render(
  <AppContext.Provider value={context}>
    <StorageItemHistory instance={instance} icon={icon} range={{days: 7, month: '2026-12', period: 'day'}}/>
  </AppContext.Provider>,
)

beforeEach(() => {request.mockReset()})
afterEach(cleanup)

it('shows a loading frame for the new item instead of the previous records', async () => {
  const first = deferred()
  request.mockReturnValueOnce(first.promise)
  const rendered = view('storage:a')
  await act(async () => {first.resolve(report(11))})
  expect(await screen.findByText('11')).toBeTruthy()

  const second = deferred()
  request.mockReturnValueOnce(second.promise)
  rendered.rerender(<AppContext.Provider value={context}>
    <StorageItemHistory instance="demo" icon="storage:b" range={{days: 7, month: '2026-12', period: 'day'}}/>
  </AppContext.Provider>)
  // 切换后首帧只有加载态，不显示上一件物品的记录。
  expect(screen.queryByText('11')).toBeNull()
  await act(async () => {second.resolve(report(22))})
  expect(await screen.findByText('22')).toBeTruthy()
  expect(screen.queryByText('11')).toBeNull()
})

it('ignores a late response from the item that was switched away from', async () => {
  const slow = deferred()
  const fast = deferred()
  request.mockReturnValueOnce(slow.promise).mockReturnValueOnce(fast.promise)
  const rendered = render(<AppContext.Provider value={context}>
    <StorageItemHistory instance="demo" icon="storage:a" range={{days: 7, month: '2026-12', period: 'day'}}/>
  </AppContext.Provider>)
  rendered.rerender(<AppContext.Provider value={context}>
    <StorageItemHistory instance="demo" icon="storage:b" range={{days: 7, month: '2026-12', period: 'day'}}/>
  </AppContext.Provider>)
  await act(async () => {fast.resolve(report(22))})
  expect(await screen.findByText('22')).toBeTruthy()
  // 旧请求晚到：既不能覆盖新物品，也不能重新出现。
  await act(async () => {slow.resolve(report(11))})
  expect(screen.queryByText('11')).toBeNull()
  expect(screen.getByText('22')).toBeTruthy()
})
