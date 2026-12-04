/**
 * @fileoverview 库存详情弹窗里的单品历史：复用统计页的图表、时间筛选与原始记录表。
 *
 * Add by MHY, 移植 upstream_nanoda。storage_item 由后端按物品稳定标识过滤；
 * 类型契约生成前用局部交集类型标注，生成后自动收敛。
 * 切物品/切实例/改窗口都换一份 identity：旧结果既不参与渲染，也不会覆盖新请求（乱序迟到）。
 */

import {lazy, Suspense, useCallback, useEffect, useMemo, useSyncExternalStore, useState, type ReactNode} from 'react'
import {api} from '../api/client'
import type {Parameters} from '../api/generated'
import type {StatisticsReport} from '../api/types'
import {useApp, useConnection} from '../app/context'
import {getStatisticsPrefs, getStatisticsPrefsVersion, subscribeStatisticsPrefs} from '../app/statisticsPrefs'
import {buildSeriesView, normalizeReport} from './statisticsData'
import {localizeReport} from './statisticsText'
import {StatisticsTable} from './StatisticsTable'
import {Empty, ErrorBox, Loading} from './ui'

const StatisticsChart = lazy(() => import('./StatisticsChart').then(module => ({default: module.StatisticsChart})))

export type StorageHistoryRange = {days: number; month: string; period: 'day' | 'week' | 'month'}
type StorageItemReportParams = Parameters['statistics.report'] & {storage_item: string}

/** 单品库存历史：按当前统计时间窗口读取该物品的库存快照序列。 */
export function StorageItemHistory({instance, icon, range, controls}: {
  instance: string; icon: string; range: StorageHistoryRange; controls?: ReactNode
}) {
  const {ui, language} = useApp()
  const connection = useConnection()
  const {days, month, period} = range
  const identity = JSON.stringify([instance, icon, days, month, period])
  const [state, setState] = useState<{key: string; data?: StatisticsReport; error: string}>({key: '', error: ''})
  const [revision, setRevision] = useState(0)
  const reload = useCallback(() => setRevision(value => value + 1), [])
  const request = useCallback(async () => {
    const params: StorageItemReportParams = {instance, category: 'storage', days, month, period, include_series: true, storage_item: icon}
    return normalizeReport(await api.request('statistics.report', params))
  }, [instance, icon, days, month, period])
  useEffect(() => {
    if (connection !== 'ready') return
    let active = true
    void request().then(value => {
      // 迟到的旧请求不写回：identity 已变就丢弃。
      if (active) setState({key: identity, data: value, error: ''})
    }).catch((reason: Error) => {
      if (active) setState({key: identity, error: reason.message})
    })
    return () => {active = false}
  }, [connection, identity, request, revision])
  useSyncExternalStore(subscribeStatisticsPrefs, getStatisticsPrefsVersion, getStatisticsPrefsVersion)
  const prefs = getStatisticsPrefs()
  // 只认当前 identity 的结果；切换后的首帧一定是加载态，不会闪出上一个物品的记录。
  const current = state.key === identity ? state : {key: identity, data: undefined, error: ''}
  const data = current.data
  const series = useMemo(() => data ? localizeReport(data, language).series : [], [data, language])
  const view = useMemo(() => buildSeriesView(series, {
    selectedKeys: series.map(item => item.key), mode: prefs.chartMode, bucket: prefs.bucket,
    from: prefs.rangeFrom, to: prefs.rangeTo,
  }), [series, prefs.chartMode, prefs.bucket, prefs.rangeFrom, prefs.rangeTo])
  return <div className="inventory-detail-history">
    {controls}
    {current.error ? <ErrorBox message={current.error} retry={reload}/> : !data ? <Loading/> : <>
      <Suspense fallback={<Loading/>}>
        {series.length ? <StatisticsChart series={series} category="storage-item" titleText={ui('warehouse.history')} showPicker={false} showSummary={false}/>
          : <Empty title={ui('stats.noRecords')}/>}
      </Suspense>
      <StatisticsTable data={{title: ui('warehouse.records'), columns: [ui('stats.time'), ui('warehouse.amount'), ui('stats.source')],
        rows: view.mergedRows, defaultSort: {index: 0, descending: true}}} rows={10}/>
    </>}
  </div>
}
