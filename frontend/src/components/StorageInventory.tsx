/**
 * @fileoverview 仓库物品网格视图：主看立绘与数量，次看名称与分类，扫描信息放折叠区。
 *
 * Add by MHY, 移植 upstream_nanoda。本地没有 shadcn 表格/按钮/下拉，改用手写 table、
 * 现有 .button 样式与 FormControls 的 Select；筛选行沿用舰船的 FleetFilterRow。
 */

import {useEffect, useMemo, useState, type ReactNode} from 'react'
import {useParams} from 'react-router-dom'
import {LayoutGrid, List, Package, Search} from 'lucide-react'
import type {StatTable} from '../api/types'
import {useApp} from '../app/context'
import {FleetFilterRow} from '../fleet-tech/filters'
import {useFleetPreference} from '../fleet-tech/preferences'
import {withTranslatedKeys} from './statisticsText'
import {localeForLanguage} from '../i18n'
import {FleetCardGrid, FleetTableBody} from '../pages/FleetVirtualViews'
import {resolveIcon} from './StatisticsTable'
import {RemoteImage} from './RemoteImage'
import {useVisibleImage} from './use-visible-image'
import {StorageItemHistory, type StorageHistoryRange} from './StorageItemHistory'
import {Modal} from './ui'
import {Select} from './Select'
import './StorageInventory.css'

type InventoryItem = {id: string; icon: string; name: string; group: string; amount: number | null; status: string}

/**
 * 物品行的稳定标识：用后端图标列（storage_item 的取值）当 id，排名或刷新换序都不会串历史；
 * 图标缺失时退回行序，只用于本地展示，不参与历史查询。
 */
export function inventoryItems(rows: StatTable['rows']): InventoryItem[] {
  return rows.map((row, index) => ({
    id: row[0] ? String(row[0]) : `row:${index}`,
    icon: String(row[0] ?? ''), name: String(row[1] ?? ''), group: String(row[2] ?? ''),
    amount: typeof row[3] === 'number' ? row[3] : null, status: String(row[4] ?? ''),
  }))
}

/* 物品分类中文名 → 词条键；withTranslatedKeys 让其它语言的分类名也能命中。 */
const categoryCodes = withTranslatedKeys({
  '突破部件': 'limitBreak', '装备研发图纸': 'designPlans', '实验计划': 'research', '心智单元': 'cognitive',
  '强化部件': 'parts', '兵装研发材料': 'augment', '纪念品': 'souvenirs', '材料': 'materials',
  '礼物': 'gifts', '礼包': 'packs', '技能教材': 'skillBooks', '科研蓝图': 'researchBlueprints',
  '改造材料': 'retrofit', '经验道具': 'experience', '科技箱': 'techBoxes', '外观装备箱': 'gearSkins',
  '特殊兵装材料': 'augmentModules', '换装道具': 'outfits', '后宅粮食': 'dormFood',
  '喵箱': 'catBoxes', '资源道具': 'resources', '消耗道具': 'consumables',
})

/** 物品图：情人节礼物按游戏内的头像+边框合成，其余直接显示立绘；模板图缺失时回到包裹图标。 */
function ItemArtwork({item}: {item: InventoryItem}) {
  const {ref, visible} = useVisibleImage()
  const icon = resolveIcon(item.icon)
  const [broken, setBroken] = useState(false)
  useEffect(() => setBroken(false), [item.icon])
  const gift = item.icon.startsWith('storage:templates/TEMPLATE_VALENTINE_GIFT_') && icon?.src.includes('/items/ships/')
  return <span ref={ref} className={`inventory-artwork${gift ? ' is-valentine' : ''}`}>
    {visible && icon && !broken ? <>
      {gift && <img className="inventory-gift-background" src={`${import.meta.env.BASE_URL}storage-ui/valentine-background.png`} alt="" draggable={false}/>}
      <RemoteImage frameClassName={gift ? 'inventory-gift-portrait' : undefined} src={icon.src} fallbackSrc={icon.fallbackSrc} alt="" draggable={false} decoding="async" onError={() => setBroken(true)}/>
      {gift && <img className="inventory-gift-frame" src={`${import.meta.env.BASE_URL}storage-ui/valentine-frame.png`} alt="" draggable={false}/>}
    </> : <Package aria-hidden="true"/>}
  </span>
}

export function StorageInventory({data, foldControl, editControls, historyRange, historyControls}: {
  data: StatTable; foldControl?: ReactNode; editControls?: ReactNode; historyRange: StorageHistoryRange; historyControls?: ReactNode
}) {
  const {ui, language} = useApp()
  const {instance = ''} = useParams()
  const number = (value: number) => value.toLocaleString(localeForLanguage(language))
  const items = useMemo<InventoryItem[]>(() => inventoryItems(data.rows), [data.rows])
  const [search, setSearch] = useFleetPreference<string>(instance, 'storage.query', '')
  const [filters, setFilters] = useFleetPreference<Record<string, string[]>>(instance, 'storage.filters', {
    scope: items.some(item => item.amount !== null && item.amount > 0) ? ['owned'] : [],
  })
  // 已下线的物品选择器与显示开关：保留分类与库存筛选，其余键丢弃。
  useEffect(() => {
    if ('items' in filters || 'display' in filters) setFilters(({category = [], scope = []}) => ({category, scope}))
  }, [filters, setFilters])
  const [filtersOpen, setFiltersOpen] = useFleetPreference<boolean>(instance, 'storage.filtersOpen', false)
  const [sort, setSort] = useFleetPreference<string>(instance, 'storage.sort', 'default')
  const [view, setView] = useFleetPreference<string>(instance, 'storage.view', 'cards')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const groups = useMemo(() => [...new Set(items.map(item => item.group))], [items])
  const owned = items.filter(item => item.amount !== null && item.amount > 0).length
  const matches = (key: string, value: string) => !filters[key]?.length || filters[key].includes(value)
  const shown = useMemo(() => {
    const query = search.trim().toLocaleLowerCase()
    const filtered = items.filter(item => matches('category', categoryCodes[item.group] ?? item.group)
      && matches('scope', item.amount === null ? 'unseen' : item.amount > 0 ? 'owned' : 'zero')
      && (!query || `${item.name} ${item.group}`.toLocaleLowerCase().includes(query)))
    if (sort === 'amount') filtered.sort((a, b) => (b.amount ?? -1) - (a.amount ?? -1))
    if (sort === 'name') filtered.sort((a, b) => a.name.localeCompare(b.name, localeForLanguage(language)))
    return filtered
  }, [items, search, sort, language, filters])
  const selected = items.find(item => item.id === selectedId)
  const resetKey = JSON.stringify([data.title, search, filters, sort, language])
  const activeFilters = (filters.category?.length ?? 0) + (filters.scope?.length ?? 0)
  const clear = () => {setSearch(''); setFilters({})}
  const quantity = (item: InventoryItem) => item.amount === null ? '—' : number(item.amount)
  return <section className="storage-inventory" aria-label={ui('warehouse.title')}>
    <header className="inventory-heading">
      <div><h3>{ui('warehouse.title')}</h3><p>{ui('warehouse.hint')}</p></div>
      <div className="stat-card-actions">{editControls}{foldControl}</div>
    </header>
    <div className="inventory-summary">
      <div><span>{ui('warehouse.owned')}</span><strong>{number(owned)}<small> / {number(items.length)}</small></strong></div>
      <div><span>{ui('warehouse.unseen')}</span><strong>{number(items.filter(item => item.amount === null).length)}</strong></div>
      <div><span>{ui('warehouse.groups')}</span><strong>{number(groups.length)}</strong></div>
    </div>
    <details className="inventory-record-filters" open={filtersOpen}>
      <summary onClick={event => {event.preventDefault(); setFiltersOpen(!filtersOpen)}}>{ui('analysis.filter')}{activeFilters > 0 && ` (${activeFilters})`}</summary>
      {filtersOpen && <section className="ft-filters" aria-label={ui('analysis.filter')}>
        <FleetFilterRow filter="category" label={ui('warehouse.category')} options={groups.map(name => [categoryCodes[name] ?? name, name])} filters={filters} setFilters={setFilters} all={ui('fleetTech.all')}/>
        <FleetFilterRow filter="scope" label={ui('warehouse.scope')} options={[["owned", ui('warehouse.owned')], ["unseen", ui('warehouse.unseen')], ["zero", `${ui('warehouse.amount')} = 0`]]} filters={filters} setFilters={setFilters} all={ui('fleetTech.all')}/>
      </section>}
    </details>
    <div className="inventory-filters">
      <label className="inventory-search"><Search size={16} aria-hidden="true"/><input type="search" aria-label={ui('warehouse.search')} placeholder={ui('warehouse.search')} value={search} onChange={event => setSearch(event.target.value)}/></label>
      <button type="button" className="button secondary" disabled={!activeFilters && !search} onClick={clear}>{ui('warehouse.reset')}</button>
    </div>
    <div className="inventory-toolbar">
      <span className="inventory-result-count" role="status">{ui('warehouse.count', {count: shown.length})}</span>
      <div className="inventory-view-controls">
        <Select aria-label={ui('warehouse.sort')} value={sort} onChange={event => setSort(event.target.value)}>
          <option value="default">{ui('warehouse.defaultOrder')}</option>
          <option value="name">{ui('warehouse.byName')}</option>
          <option value="amount">{ui('warehouse.byAmount')}</option>
        </Select>
        <div className="inventory-view-toggle" role="group" aria-label={ui('warehouse.title')}>
          <button type="button" className="button secondary icon-only" aria-label={ui('warehouse.cards')} aria-pressed={view === 'cards'} title={ui('warehouse.cards')} onClick={() => setView('cards')}><LayoutGrid size={16}/></button>
          <button type="button" className="button secondary icon-only" aria-label={ui('warehouse.list')} aria-pressed={view === 'list'} title={ui('warehouse.list')} onClick={() => setView('list')}><List size={16}/></button>
        </div>
      </div>
    </div>
    {!shown.length ? <div className="inventory-empty"><Package size={32}/><p>{ui('warehouse.empty')}</p><button type="button" className="button secondary" onClick={clear}>{ui('warehouse.reset')}</button></div>
      : view === 'cards' ? <FleetCardGrid items={shown} resetKey={resetKey} gridClassName="inventory-grid" rowHeight={144} label={ui('warehouse.cards')} renderItem={item => <button type="button" key={item.id} className="inventory-item" onClick={() => setSelectedId(item.id)}>
        <ItemArtwork item={item}/><strong className="inventory-item-name" title={item.name}>{item.name}</strong><span className={`inventory-quantity${item.amount === null ? ' is-unknown' : ''}`}>{item.amount === null ? item.status : quantity(item)}</span>
      </button>}/>
      : <div className="inventory-table"><div className="table-scroll inventory-table-scroll"><table aria-label={ui('warehouse.list')}>
          <thead><tr><th>{data.columns[1]}</th><th>{ui('warehouse.category')}</th><th>{ui('warehouse.amount')}</th></tr></thead>
          <FleetTableBody items={shown} getKey={item => item.id} resetKey={resetKey} columns={3} renderItem={item =>
            <tr key={item.id} className="inventory-table-row"><td><button type="button" className="inventory-table-item" onClick={() => setSelectedId(item.id)}><ItemArtwork item={item}/><span>{item.name}</span></button></td><td>{item.group}</td><td className="tabular-nums">{quantity(item)}{item.amount === null && <small>{item.status}</small>}</td></tr>}/>
        </table></div></div>}
    {data.note && <details className="inventory-scan-info"><summary>{ui('warehouse.info')}</summary><p>{data.note}</p></details>}
    {selected && <Modal title={selected.name} onClose={() => setSelectedId(null)} className="inventory-detail-modal">
      <div className="inventory-detail"><ItemArtwork item={selected}/><dl><div><dt>{ui('warehouse.amount')}</dt><dd>{quantity(selected)}</dd></div><div><dt>{ui('warehouse.category')}</dt><dd>{selected.group}</dd></div><div><dt>{ui('warehouse.status')}</dt><dd>{selected.status}</dd></div></dl></div>
      <StorageItemHistory key={selected.icon} instance={instance} icon={selected.icon} range={historyRange} controls={historyControls}/>
    </Modal>}
  </section>
}
