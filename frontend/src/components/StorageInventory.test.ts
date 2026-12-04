/**
 * @fileoverview 仓库物品行的稳定标识：与行序无关，同名不同物品也不会串历史。
 *
 * Add by MHY, 移植 upstream_nanoda 后按“图标标识即身份”的约定补测。
 */

import {describe, expect, it} from 'vitest'
import type {Scalar} from '../api/types'
import {inventoryItems} from './StorageInventory'

const row = (icon: string, name: string, amount: number | null = 1): Scalar[] => [icon, name, '材料', amount, '已复核']

describe('inventoryItems', () => {
  it('keys each item by its icon identifier instead of the row index', () => {
    const items = inventoryItems([row('storage:a', '同名'), row('storage:b', '同名')])
    expect(items.map(item => item.id)).toEqual(['storage:a', 'storage:b'])
    expect(items.map(item => item.name)).toEqual(['同名', '同名'])
  })

  it('keeps identifiers stable when the backend reorders or refreshes the table', () => {
    const first = inventoryItems([row('storage:a', '甲'), row('storage:b', '乙'), row('storage:c', '丙')])
    const second = inventoryItems([row('storage:c', '丙'), row('storage:a', '甲'), row('storage:b', '乙')])
    const idOf = (items: ReturnType<typeof inventoryItems>, name: string) => items.find(item => item.name === name)?.id
    expect(idOf(second, '甲')).toBe(idOf(first, '甲'))
    expect(idOf(second, '乙')).toBe(idOf(first, '乙'))
    expect(idOf(second, '丙')).toBe(idOf(first, '丙'))
  })

  it('falls back to the row position only when the icon cell is empty', () => {
    expect(inventoryItems([row('', '未知物品')]).map(item => item.id)).toEqual(['row:0'])
  })
})
