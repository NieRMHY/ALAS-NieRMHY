// @vitest-environment jsdom
/**
 * @fileoverview 角色卡：扫描星级点亮、好感徽标与离线占位立绘。
 *
 * Add by MHY, 移植 upstream_nanoda。
 */

import {afterEach, beforeAll, expect, it, vi} from 'vitest'
import {cleanup, render} from '@testing-library/react'
import {AppContext, type AppContextValue} from '../app/context'
import {translateUi} from '../i18n'
import {FleetShipCard} from './FleetShipCard'

const context = {ui: (key: Parameters<typeof translateUi>[1], params?: Record<string, string | number>) => translateUi('zh-CN', key, params), language: 'zh-CN'} as AppContextValue

beforeAll(() => {
  // jsdom 没有 IntersectionObserver；卡片图片的可见性判定在测试里直接放行。
  vi.stubGlobal('IntersectionObserver', class {
    callback: (entries: unknown[], observer: unknown) => void
    constructor(callback: (entries: unknown[], observer: unknown) => void) { this.callback = callback }
    observe(element: Element) {
      this.callback([{isIntersecting: true, intersectionRect: {width: 10, height: 10}, target: element}], this)
    }
    unobserve() {}
    disconnect() {}
  })
})

afterEach(cleanup)

const ship = {id: 7, group_type: 10117, name: '企业', level: 120, rarity: 'SSR', base_rarity: 'SSR',
  extra_exp: null, review: false, source: 'scan', full_star: true, form: 'retrofit' as const,
  stars: 4, max_stars: 6, affinity: 95, oil: 12, power: 6200}

it('lights scanned stars and shows the affinity value', () => {
  const view = render(<AppContext.Provider value={context}><FleetShipCard ship={ship} info={undefined} typeName="正航" nationName="白鹰"
    region="cn" className="" batch={null} disabled={false} onEdit={() => {}}/></AppContext.Provider>)
  expect(view.container.querySelectorAll('.ledger-star-lit')).toHaveLength(4)
  expect(view.container.querySelectorAll('.ledger-star-dim')).toHaveLength(2)
  expect(view.container.querySelector('.ledger-card-affinity-value')?.textContent).toBe('95')
  expect(view.getByText('4/6')).toBeTruthy()
})

it('keeps every image inside the bundle when no self-hosted library is configured', () => {
  const view = render(<AppContext.Provider value={context}><FleetShipCard ship={{...ship, affinity: null}} info={undefined} typeName="正航" nationName="白鹰"
    region="cn" className="" batch={null} disabled={false} onEdit={() => {}}/></AppContext.Provider>)
  const sources = [...view.container.querySelectorAll('img')].map(image => image.getAttribute('src') ?? '')
  expect(sources.length).toBeGreaterThan(0)
  expect(sources.every(src => !/^https?:/.test(src))).toBe(true)
  expect(sources).toContain('/ship-cards/unknown-ship.webp')
})
