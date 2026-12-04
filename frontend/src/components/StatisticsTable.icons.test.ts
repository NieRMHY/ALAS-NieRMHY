// @vitest-environment jsdom
/**
 * @fileoverview 单元格图标解析：默认离线，只有显式配置自建图库才出现远端地址。
 *
 * Add by MHY, 移植 upstream_nanoda 并按本分支离线约束断言。
 */

import {describe, expect, it} from 'vitest'
import {resolveIcon} from './StatisticsTable'
import {gameArtwork, gameArtworkEnabled} from '../lib/game-artwork'

describe('bundled interface icons with an offline default', () => {
  it('never builds a remote address unless a self-hosted library is configured', () => {
    expect(gameArtworkEnabled).toBe(false)
    expect(gameArtwork('ships/20212.webp')).toBeUndefined()
    expect(resolveIcon('equipment:500')).toBeUndefined()
  })

  it('retains local resource and recognition-template URLs', () => {
    expect(resolveIcon('石油')?.src).not.toMatch(/^https?:/)
    expect(resolveIcon('storage:example')).toEqual({src: `${import.meta.env.BASE_URL}storage-items/example.png`, label: ''})
    expect(resolveIcon('storage:templates/TEMPLATE_PROTOTYPE_GEAR_PARTS_T5')).toEqual({
      src: `${import.meta.env.BASE_URL}storage-items/templates/TEMPLATE_PROTOTYPE_GEAR_PARTS_T5.png`, label: '',
    })
  })

  it('keeps every resolved icon inside the bundle by default', () => {
    for (const value of ['storage:templates/TEMPLATE_WEEKLY_FREE_SUPPLIES_PACK', 'storage:templates/TEMPLATE_META_CRYSTAL_GANGUT_META', '石油', 'research:BlueprintValparaiso', 'opsi:PlateGeneralT4']) {
      const icon = resolveIcon(value)
      expect(icon?.src.startsWith('http'), value).toBeFalsy()
    }
  })
})
