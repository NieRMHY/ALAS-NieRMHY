import {expect, test, type Page, type TestInfo} from '@playwright/test'
import {spawnSync} from 'node:child_process'
import {readFile} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import {rpc} from './fleet-helpers'
import type {Parameters} from '../src/api/generated'
import type {DockReport} from '../src/api/types'

test.beforeEach(async ({page}) => {
  await page.addInitScript(() => {
    localStorage.setItem('azurpilot.theme', 'light')
    localStorage.setItem('azurpilot.material', 'plain')
    localStorage.setItem('azurpilot.language', 'zh-CN')
  })
})

type SavePickerMode = 'absent' | 'save' | 'cancel'

/**
 * 另存为夹具：headless Chromium 在本源上原生提供 showSaveFilePicker，弹窗不会自动结束，
 * 所以每个用例都显式替换它，分别覆盖“无 picker 走下载”“picker 写入并关闭”“用户取消”。
 */
async function installSavePicker(page: Page, mode: SavePickerMode) {
  if (mode === 'absent') {
    await page.addInitScript(() => {
      try {Object.defineProperty(window, 'showSaveFilePicker', {value: undefined, configurable: true})}
      catch {Object.assign(window, {showSaveFilePicker: undefined})}
    })
    return
  }
  if (mode === 'save') {
    await page.addInitScript(() => {
      const state = window as unknown as {__savedFile: {name?: string; text?: string; closed?: boolean} | null}
      state.__savedFile = null
      Object.defineProperty(window, 'showSaveFilePicker', {configurable: true, value: async (options: {suggestedName?: string}) => ({
        createWritable: async () => ({
          write: async (blob: Blob) => {state.__savedFile = {name: options?.suggestedName, text: await blob.text()}},
          close: async () => {if (state.__savedFile) state.__savedFile.closed = true},
        }),
      })})
    })
    return
  }
  await page.addInitScript(() => {
    const state = window as unknown as {__pickerCalls: number}
    state.__pickerCalls = 0
    Object.defineProperty(window, 'showSaveFilePicker', {configurable: true, value: async () => {
      state.__pickerCalls += 1
      throw new DOMException('用户取消', 'AbortError')
    }})
  })
}

/** 记录 <a download> 回退点击：取消分支必须为 0，下载分支必须为 1。 */
async function installDownloadProbe(page: Page) {
  await page.addInitScript(() => {
    const state = window as unknown as {__downloadClicks: number}
    state.__downloadClicks = 0
    const click = HTMLAnchorElement.prototype.click
    HTMLAnchorElement.prototype.click = function (this: HTMLAnchorElement) {
      state.__downloadClicks += 1
      return click.call(this)
    }
  })
}

const downloadClicks = (page: Page) => page.evaluate(() => (window as unknown as {__downloadClicks: number}).__downloadClicks)

/** 首次读取给旧账本，之后给最新账本：导出必须用最新一次读取，而不是页面首帧的快照。 */
async function openExportPage(page: Page, info: TestInfo) {
  const instance = `export-${info.testId.replace(/[^a-z0-9]/gi, '').slice(-12)}-${info.retry}`
  await page.goto('/'); await rpc(page, 'instances.create', {name: instance}); await page.goto('about:blank')
  const latest: DockReport = {instance, revision: 'latest', updated_at: '2026-11-03T12:00:00',
    min_level: 1, max_level: 125, complete: false, review_count: 1, source: 'ledger', scan_range: {min_level: 1, max_level: 125},
    ships: [
      {id: 11, name: '杜威', group_type: 10102, level: 110, rarity: 'R', base_rarity: 'R', extra_exp: null, full_star: false, form: 'base', review: true, source: '扫描待核对'},
      {id: 12, name: '杜威', group_type: 10102, level: 100, rarity: 'R', base_rarity: 'R', extra_exp: 0, full_star: true, form: null, review: false, source: 'manual'},
    ], pending_revision: 'pending', pending_changes: [
      {id: 'ship:1', kind: 'ship', operation: 'add', ship_id: null, group_type: 10103, name: '卡辛', before: null,
        after: {name: '卡辛', level: 90, extra_exp: null, review: true}, fields: ['name', 'level'], candidates: []},
    ], pending_read: {source: 'scan', updated_at: '2026-11-03T12:00:00', observed_count: 3, review_count: 2, complete: false}}
  const initial = {...latest, revision: 'old', ships: [{...latest.ships[0]!, level: 100}]}
  const methods: string[] = []
  let reads = 0
  await page.routeWebSocket('**/api/v1/ws*', socket => {
    const server = socket.connectToServer()
    socket.onMessage(message => {
      const request = JSON.parse(String(message))
      if (request.type === 'request') methods.push(request.method)
      if (request.method !== 'dock.report') {server.send(message); return}
      socket.send(JSON.stringify({v: 1, type: 'response', id: request.id, ok: true, result: ++reads === 1 ? initial : latest}))
    })
    server.onMessage(message => socket.send(message))
  })
  await page.goto(`/#/i/${instance}/task/FleetAnalysis?tab=scan`)
  const button = page.getByRole('button', {name: '导出舰船 JSON', exact: true})
  await expect(button).toBeEnabled()
  return {instance, latest, methods, button}
}

const expectLatestPayload = (payload: Record<string, unknown>, latest: DockReport) => {
  expect(payload).toEqual({version: 1, exported_at: expect.any(String), ...latest})
  expect(Number.isNaN(Date.parse(String(payload.exported_at)))).toBe(false)
  expect(payload.ships).toHaveLength(2)
  expect(payload.pending_changes).toHaveLength(1)
}

/** 导出只读一次最新账本，不采纳、不写回待确认差异。 */
async function expectLedgerUntouched(page: Page, methods: string[], start: number) {
  expect(methods.slice(start)).toEqual(['dock.report'])
  await expect(page.getByText('已确认舰船: 2 · 待确认差异: 1', {exact: true})).toBeVisible()
  await expect(page.getByRole('button', {name: '接受 ship:1', exact: true})).toBeVisible()
}

test('scan page exports the latest ship JSON without accepting pending changes', async ({page}, info) => {
  await installDownloadProbe(page)
  await installSavePicker(page, 'absent')
  const {instance, latest, methods, button} = await openExportPage(page, info)
  expect(await page.evaluate(() => typeof (window as unknown as {showSaveFilePicker?: unknown}).showSaveFilePicker)).toBe('undefined')
  const start = methods.length
  const downloadPromise = page.waitForEvent('download')
  await button.click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toMatch(new RegExp(`^${instance}-ships-.*\\.json$`))
  expectLatestPayload(JSON.parse(await readFile((await download.path())!, 'utf8')), latest)
  expect(await downloadClicks(page)).toBe(1)
  await expectLedgerUntouched(page, methods, start)
  await page.screenshot({path: info.outputPath('ship-json-export.png'), fullPage: true})
})

test('scan page saves the latest ship JSON through the file picker without a download', async ({page}, info) => {
  await installDownloadProbe(page)
  await installSavePicker(page, 'save')
  const {instance, latest, methods, button} = await openExportPage(page, info)
  const start = methods.length
  await button.click()
  await expect.poll(() => page.evaluate(() => Boolean((window as unknown as {__savedFile?: {closed?: boolean}}).__savedFile?.closed))).toBe(true)
  const saved = await page.evaluate(() => (window as unknown as {__savedFile: {name?: string; text: string}}).__savedFile)
  expect(saved.name).toMatch(new RegExp(`^${instance}-ships-.*\\.json$`))
  expectLatestPayload(JSON.parse(saved.text), latest)
  await expect(page.getByText(`已保存到 ${saved.name}`, {exact: true})).toBeVisible()
  expect(await downloadClicks(page)).toBe(0)
  await expectLedgerUntouched(page, methods, start)
  await page.screenshot({path: info.outputPath('ship-json-picker.png'), fullPage: true})
})

test('scan page keeps a cancelled save from falling back to a download', async ({page}, info) => {
  await installDownloadProbe(page)
  await installSavePicker(page, 'cancel')
  const {methods, button} = await openExportPage(page, info)
  const start = methods.length
  await button.click()
  await expect.poll(() => page.evaluate(() => (window as unknown as {__pickerCalls: number}).__pickerCalls)).toBe(1)
  expect(await downloadClicks(page)).toBe(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByText(/已保存到/)).toHaveCount(0)
  await expectLedgerUntouched(page, methods, start)
})

test('four flat pages preserve per-copy edits and never start a scan on navigation', async ({page}, info) => {
  const instance = `four-${info.testId.replace(/[^a-z0-9]/gi, '').slice(-12)}-${info.retry}`
  const methods: string[] = []
  page.on('websocket', socket => socket.on('framesent', ({payload}) => {const request = JSON.parse(String(payload)); if (request.type === 'request') methods.push(request.method)}))
  await page.goto('/')
  await rpc(page, 'instances.create', {name: instance})
  const empty = await rpc(page, 'dock.report', {instance})
  const saved = await rpc(page, 'dock.patch', {instance, revision: empty.revision, changes: [
    {name: '杜威', group_type: 10102, level: 100, rarity: 'R', base_rarity: 'R', extra_exp: null},
    {name: '杜威', group_type: 10102, level: 100, rarity: 'R', base_rarity: 'R', extra_exp: 0},
  ]})
  const [first, second] = saved.ships
  // Fixtures are seeded through an external socket; reload the app's instance list.
  await page.goto('about:blank')
  await page.goto(`/#/i/${instance}/task/FleetAnalysis?tab=data&ship=${second.id}`)
  await expect(page.getByRole('tab')).toHaveCount(4)
  await expect(page.locator(`#ledger-ship-${second.id}`)).toHaveClass(/ledger-highlight/)
  await expect(page.getByLabel(`等级 · 杜威 #${second.id}`, {exact: true})).toHaveValue('100')
  await expect(page.getByRole('button', {name: '保存', exact: true})).toHaveCount(1)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const level = page.getByLabel(`等级 · 杜威 #${first.id}`, {exact: true})
  await expect(level).toHaveValue('100')
  await level.fill('110')
  await page.getByRole('button', {name: '保存', exact: true}).click()
  await expect(page.getByText('舰船数据已保存', {exact: true})).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.reload()
  const reloaded = await rpc(page, 'dock.report', {instance})
  expect(reloaded.ships.find(row => row.id === first.id)).toMatchObject({level: 110, extra_exp: null})
  expect(reloaded.ships.find(row => row.id === second.id)).toMatchObject({level: 100, extra_exp: 0})
  const navigationStart = methods.length
  for (const tab of ['舰队科技', '养成计算', '我的舰船']) {
    await page.getByRole('tab', {name: tab, exact: true}).click()
    await expect(page.getByRole('button', {name: '扫描船坞', exact: true})).toHaveCount(0)
    await expect(page.locator('input[type=file]')).toHaveCount(0)
    await expect(page.getByRole('tabpanel')).toHaveCount(1)
  }
  await page.getByRole('tab', {name: '扫描更新', exact: true}).click()
  await expect(page.getByRole('button', {name: '扫描船坞', exact: true})).toBeVisible()
  expect(methods.slice(navigationStart).filter(method => ['tasks.run', 'dock.importLegacy', 'dock.patch', 'dock.review', 'fleetTech.patch', 'fleetTech.mergeShips'].includes(method))).toEqual([])
})

test('safe batch excludes removals and unresolved duplicates', async ({page}, info) => {
  const instance = `safe-${info.testId.replace(/[^a-z0-9]/gi, '').slice(-12)}-${info.retry}`
  await page.goto('/'); await rpc(page, 'instances.create', {name: instance}); await page.goto('about:blank')
  const card = (id: number, level: number) => ({id, name: '杜威', level, group_type: 10102, rarity: 'R', base_rarity: 'R', extra_exp: null, review: false, source: 'manual'})
  const decisions: Parameters['dock.review']['decisions'][] = []
  const report: DockReport = {instance, revision: 'a'.repeat(64), ships: [card(10, 100), card(11, 100)], legacy_imported: false, min_level: 1, max_level: 125, updated_at: '', complete: true, review_count: 0, source: 'manual', pending_revision: 'b'.repeat(64), pending_changes: [
    {id: 'update', kind: 'ship', operation: 'update', ship_id: 10, name: '杜威', before: card(10, 100), after: card(10, 110), candidates: [], group_type: 10102, fields: ['level']},
    {id: 'remove', kind: 'ship', operation: 'remove', ship_id: 11, name: '杜威', before: card(11, 100), after: null, candidates: [], group_type: 10102, fields: []},
    {id: 'resolve', kind: 'ship', operation: 'resolve', ship_id: null, name: '杜威', before: null, after: card(0, 120), candidates: [card(10, 100), card(11, 100)], group_type: 10102, fields: ['level']},
  ]}
  await page.routeWebSocket('**/api/v1/ws*', socket => {
    const server = socket.connectToServer()
    socket.onMessage(message => {
      const request = JSON.parse(String(message))
      if (!['dock.report', 'dock.review'].includes(request.method)) {server.send(message); return}
      if (request.method === 'dock.review') {
        const review = request.params as Parameters['dock.review']
        decisions.push(review.decisions)
        for (const decision of review.decisions) report.pending_changes = report.pending_changes.filter(row => row.id !== decision.id)
      }
      socket.send(JSON.stringify({v: 1, type: 'response', id: request.id, ok: true, result: report}))
    })
    server.onMessage(message => socket.send(message))
  })
  await page.goto(`/#/i/${instance}/task/FleetAnalysis?tab=data`)
  await expect(page.getByRole('button', {name: '接受 remove', exact: true})).toHaveCount(0)
  await page.getByRole('tab', {name: '扫描更新', exact: true}).click()
  await expect(page.getByRole('button', {name: '接受 resolve', exact: true})).toBeDisabled()
  await page.getByRole('button', {name: /确认无歧义的新增和更新/}).click()
  await expect(page.getByRole('button', {name: /确认无歧义的新增和更新/})).toBeDisabled()
  expect(decisions).toEqual([[{id: 'update', accept: true}]])
  await page.getByRole('button', {name: '接受 remove', exact: true}).click()
  expect(decisions).toHaveLength(1)
  await page.getByRole('button', {name: '接受 remove', exact: true}).click()
  await expect(page.getByRole('button', {name: '接受 remove', exact: true})).toHaveCount(0)
  expect(decisions[1]).toEqual([{id: 'remove', accept: true}])
  await page.getByLabel('目标卡片 resolve', {exact: true}).selectOption('11')
  await page.getByRole('button', {name: '接受 resolve', exact: true}).click()
  expect(decisions[2]).toEqual([{id: 'resolve', accept: true, ship_id: 11}])
})

test('unique view and page choices persist while data only refreshes on request', async ({page}, info) => {
  test.setTimeout(60000)
  const instance = `prefs-${info.testId.replace(/[^a-z0-9]/gi, '').slice(-12)}-${info.retry}`
  const reports: string[] = []
  page.on('websocket', socket => socket.on('framesent', ({payload}) => {const request = JSON.parse(String(payload)); if (request.type === 'request' && request.method === 'dock.report') reports.push(request.method)}))
  await page.goto('/'); await rpc(page, 'instances.create', {name: instance})
  const empty = await rpc(page, 'dock.report', {instance})
  const saved = await rpc(page, 'dock.patch', {instance, revision: empty.revision, changes: [
    {name: '杜威', group_type: 10102, level: 100, rarity: 'R', base_rarity: 'R'},
    {name: '杜威', group_type: 10102, level: 110, rarity: 'R', base_rarity: 'R'},
    {name: '卡辛', group_type: 10103, level: 99, rarity: 'R', base_rarity: 'R'},
  ]})
  expect(saved.ships[0]!.full_star).toBe(true)
  await page.goto('about:blank'); await page.goto(`/#/i/${instance}/task/FleetAnalysis?tab=data`)
  await expect(page.getByRole('tab')).toHaveText(['舰队科技', '养成计算', '扫描更新', '我的舰船'])
  await expect(page.locator('.fleet-ledger tbody tr')).toHaveCount(3)
  await page.getByRole('button', {name: '去重后舰船', exact: true}).click()
  await expect(page.locator('.fleet-ledger tbody tr')).toHaveCount(2)
  await expect(page.locator(`#ledger-ship-${saved.ships[0]!.id}`)).toHaveCount(0)
  await page.getByRole('searchbox').fill('杜威')
  await page.getByLabel('最低等级', {exact: true}).fill('100')
  await page.getByRole('columnheader', {name: '等级', exact: true}).getByRole('button').click()
  await page.getByRole('tab', {name: '舰队科技', exact: true}).click()
  await page.getByRole('tabpanel', {name: '舰队科技', exact: true}).locator('.ft-search input').fill('卡辛')
  await page.getByRole('tab', {name: '我的舰船', exact: true}).click()
  await expect(page.getByRole('tabpanel', {name: '我的舰船', exact: true}).getByRole('searchbox')).toHaveValue('杜威')
  await expect(page.getByLabel('最低等级', {exact: true})).toHaveValue('100')
  await expect(page.getByRole('button', {name: '去重后舰船', exact: true})).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('columnheader', {name: '等级', exact: true})).toHaveAttribute('aria-sort', 'descending')
  await page.reload()
  await expect(page.getByRole('searchbox')).toHaveValue('杜威')
  await page.screenshot({path: info.outputPath('ship-data-desktop.png'), fullPage: true})
  reports.length = 0
  await rpc(page, 'dock.patch', {instance, revision: saved.revision, changes: [{id: saved.ships[1]!.id, level: 121}]})
  // 覆盖原先两个5秒刷新周期，确认外部修改不会自动刷新当前页面。
  await page.waitForTimeout(11000)
  await expect(page.getByLabel(`等级 · 杜威 #${saved.ships[1]!.id}`, {exact: true})).toHaveValue('110')
  expect(reports).toHaveLength(0)
  await page.getByRole('button', {name: '重新载入', exact: true}).click()
  await expect(page.getByLabel(`等级 · 杜威 #${saved.ships[1]!.id}`, {exact: true})).toHaveValue('121')
  expect(reports).toHaveLength(1)
  await page.getByRole('tab', {name: '舰队科技', exact: true}).click()
  await expect(page.getByRole('tabpanel', {name: '舰队科技', exact: true}).locator('.ft-search input')).toHaveValue('卡辛')
  await page.getByRole('tab', {name: '扫描更新', exact: true}).click()
  await page.getByLabel('最低扫描等级', {exact: true}).fill('70')
  await page.goto(`/#/i/${instance}/task/FleetAnalysis`)
  await expect(page.getByRole('tab', {name: '扫描更新', exact: true})).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByLabel('最低扫描等级', {exact: true})).toHaveValue('70')
})

test('unresolved copies can confirm a candidate without guessing or changing another copy', async ({page}, info) => {
  test.setTimeout(60000)
  const instance = `identity-${info.testId.replace(/[^a-z0-9]/gi, '').slice(-12)}-${info.retry}`
  await page.goto('/'); await rpc(page, 'instances.create', {name: instance})
  const empty = await rpc(page, 'dock.report', {instance})
  const saved = await rpc(page, 'dock.patch', {instance, revision: empty.revision, changes: [
    {name: '约克', group_type: null, level: 120, review: true, rarity: 'SR', base_rarity: 'SR'},
    {name: '约克', group_type: null, level: 120, review: true, rarity: 'SR', base_rarity: 'SR'},
    {name: '北安普敦II', group_type: null, level: 120, review: true, rarity: 'SSR', base_rarity: 'SSR'},
  ]})
  const [first, second, northampton] = saved.ships
  await page.goto('about:blank'); await page.goto(`/#/i/${instance}/task/FleetAnalysis?tab=data`)
  const review = page.getByLabel(`需要核对 · 约克 #${first!.id}`, {exact: true})
  await expect(review).toBeEnabled()
  await review.click()
  await expect(review).toBeChecked()
  await expect(page.getByRole('alert')).toContainText('请先在舰名下选择')
  await page.getByLabel(`确认舰船身份 · 约克 #${first!.id}`, {exact: true}).selectOption({label: '约克 · 铁血 · 重巡 · 546'})
  await expect(page.locator(`#ledger-ship-${first!.id} input[type=checkbox]`)).not.toBeChecked()
  await page.getByLabel(`需要核对 · 北安普敦II #${northampton!.id}`, {exact: true}).uncheck()
  await expect(page.locator(`#ledger-ship-${northampton!.id} input[type=checkbox]`)).not.toBeChecked()
  await page.getByRole('button', {name: '保存', exact: true}).click()
  await expect(page.getByText('舰船数据已保存', {exact: true})).toBeVisible()
  const confirmed = await rpc(page, 'dock.report', {instance})
  expect(confirmed.ships.find(row => row.id === first!.id)).toMatchObject({group_type: 40311, review: false, level: 120})
  expect(confirmed.ships.find(row => row.id === second!.id)).toEqual(second)
  expect(confirmed.ships.find(row => row.id === northampton!.id)).toMatchObject({review: false, full_star: true})
  await page.setViewportSize({width: 390, height: 844})
  await expect(page.locator('.mobile-close')).toBeHidden()
  await expect(page.getByRole('button', {name: '去重后舰船', exact: true})).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
  await page.screenshot({path: info.outputPath('ship-data-mobile.png'), fullPage: true})
})

// Add by MHY, 批量应用待确认差异的浏览器验收：船坞接口直接跑真实 Python 服务，mock 只承载实例与配置。
const repoRoot = fileURLToPath(new URL('../..', import.meta.url))
type DockState = {_database?: string} | undefined

/** 调用 dev_tools 的船坞模拟服务，保留返回的数据库状态供下一次请求复用。 */
function dockCall(action: string, params: Record<string, unknown>, state: DockState) {
  const run = spawnSync('uv', ['run', '--no-sync', 'python', '-X', 'utf8', '-m', 'dev_tools.mind_calculator_mock'], {
    cwd: repoRoot, windowsHide: true, encoding: 'utf8', timeout: 60000, maxBuffer: 32 * 1024 * 1024,
    input: JSON.stringify({action: `dock.${action}`, ...params, state}),
  })
  const output = (run.stdout ? JSON.parse(run.stdout) : {}) as {result?: DockReport; state?: DockState; error?: string}
  if (run.error || run.status || !output.result || output.error)
    throw new Error(`船坞模拟服务失败：${output.error ?? run.error?.message ?? run.stderr ?? ''}`)
  return {result: output.result, state: output.state}
}

test('batch apply sends one revision-bound request and keeps unresolved duplicates pending', async ({page}, info) => {
  test.setTimeout(180000)
  const instance = `batch-${info.testId.replace(/[^a-z0-9]/gi, '').slice(-12)}-${info.retry}`
  await page.goto('/'); await rpc(page, 'instances.create', {name: instance}); await page.goto('about:blank')
  const card = (name: string, group_type: number, level: number, rarity: string) =>
    ({name, group_type, level, rarity, base_rarity: rarity, review: false, source: 'manual'})
  let state: DockState
  const call = (action: string, params: Record<string, unknown> = {}) => {
    const output = dockCall(action, {instance, ...params}, state)
    state = output.state
    return output.result
  }
  const empty = call('report')
  const saved = call('patch', {revision: empty.revision, changes: [
    card('杜威', 10102, 100, 'R'), card('杜威', 10102, 100, 'R'), card('独角兽', 20603, 100, 'SR'), card('卡辛', 10103, 100, 'N')]})
  // 完整船坞扫描才会给出移除建议：这里同时得到未决重复、单卡修改、新增与移除。
  const staged = call('fixtureScan', {revision: saved.revision, snapshot: {
    min_level: 1, max_level: 125, reached_bottom: true, filters_clear: true, physical_count: 3, expected_count: 3,
    updated_at: '2026-12-04 12:00:00',
    ships: [card('杜威', 10102, 110, 'R'), card('独角兽', 20603, 120, 'SR'), card('标枪', 20121, 90, 'SR')]}})
  expect(staged.pending_changes.map(row => `${row.operation}:${row.name}`))
    .toEqual(['resolve:杜威', 'update:独角兽', 'add:标枪', 'remove:卡辛'])
  const requests: {method: string; params: unknown}[] = []
  let applied: DockReport | undefined
  await page.routeWebSocket('**/api/v1/ws*', socket => {
    const server = socket.connectToServer()
    socket.onMessage(message => {
      const request = JSON.parse(String(message))
      if (request.type !== 'request' || !String(request.method).startsWith('dock.')) {server.send(message); return}
      // 收到即记账：重复写请求不能靠后续响应是否存在来判断。
      requests.push({method: request.method, params: request.params})
      try {
        const output = dockCall(String(request.method).slice(5), request.params ?? {}, state)
        state = output.state
        if (request.method === 'dock.applyPending') applied = output.result
        socket.send(JSON.stringify({v: 1, type: 'response', id: request.id, ok: true, result: output.result}))
      } catch (error) {
        socket.send(JSON.stringify({v: 1, type: 'response', id: request.id, ok: false,
          error: {code: 'INVALID_PARAMS', message: String(error)}}))
      }
    })
    server.onMessage(message => socket.send(message))
  })
  await page.goto(`/#/i/${instance}/task/FleetAnalysis?tab=scan`)
  await expect(page.getByText('新增: 1 · 修改: 1 · 移除: 1 · 匹配待确认: 1', {exact: true})).toBeVisible()
  const batch = page.getByRole('button', {name: '应用全部可确认差异 (3)', exact: true})
  await expect(batch).toBeEnabled()
  const before = requests.length
  await batch.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  // 预览只列会被整批采纳的 add/update/remove，未决重复不进这份清单。
  await expect(dialog.locator('.ledger-batch-preview li')).toHaveText(['修改 · 独角兽', '新增 · 标枪', '移除 · 卡辛'])
  await page.screenshot({path: info.outputPath('dock-batch-preview.png'), fullPage: true})
  expect(requests).toHaveLength(before)
  await dialog.getByRole('button', {name: '确认批量应用', exact: true}).click()
  await expect(dialog).toHaveCount(0)
  // 确认一次只发一个写请求，且只带预览时记下的实例与两个版本。
  expect(requests.slice(before).map(request => request.method)).toEqual(['dock.applyPending'])
  expect(requests[before]!.params).toEqual({instance, revision: staged.revision, pending_revision: staged.pending_revision})
  await expect(page.getByText('已确认舰船: 4 · 待确认差异: 1', {exact: true})).toBeVisible()
  await expect(page.getByRole('button', {name: /^应用全部可确认差异/})).toHaveCount(0)
  const resolve = page.locator('article.ledger-difference')
  await expect(resolve).toHaveCount(1)
  await expect(resolve.getByRole('heading')).toHaveText('杜威 · 匹配待确认')
  const target = page.getByLabel(`目标卡片 ${applied!.pending_changes[0]!.id}`, {exact: true})
  await expect(target.locator('option')).toHaveCount(4)
  await expect(page.getByRole('button', {name: `接受 ${applied!.pending_changes[0]!.id}`, exact: true})).toBeDisabled()
  await page.screenshot({path: info.outputPath('dock-batch-applied.png'), fullPage: true})
  // 采纳结果落在真实船坞数据里：修改生效、新增入库、移除的卡片消失。
  await page.getByRole('tab', {name: '我的舰船', exact: true}).click()
  await expect(page.locator('.fleet-ledger tbody tr')).toHaveCount(4)
  await expect(page.getByLabel(`等级 · 独角兽 #${applied!.ships.find(ship => ship.name === '独角兽')!.id}`, {exact: true}))
    .toHaveValue('120')
  await expect(page.locator(`#ledger-ship-${applied!.ships.find(ship => ship.name === '标枪')!.id}`)).toHaveCount(1)
  await expect(page.locator('.fleet-ledger')).not.toContainText('卡辛')
  // 响应落地后仍只有一个写请求：预览到确认之间既没有重试也没有第二次提交。
  expect(requests.slice(before).map(request => request.method)).toEqual(['dock.applyPending'])
})
