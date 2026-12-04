/**
 * @fileoverview 装备与仓库物品的可选远端图库索引。
 *
 * Add by MHY, 移植 upstream_nanoda 时按离线约束改写：索引照旧随包分发，
 * 但只有显式配置 VITE_GAME_ARTWORK_BASE_URL 才会拼出远端地址；默认返回 undefined，
 * 由调用方使用后端模板图或随包占位。
 */

import equipment from './equipment-art.json'
import storage from './storage-art.json'
import {gameArtwork} from './game-artwork-url'

export {gameArtwork, gameArtworkEnabled} from './game-artwork-url'

const equipmentIcons: Record<string, string> = equipment
const storageIcons: Record<string, string> = storage

/** 不同装备 ID 可能共用同一张图；未配置自建图库时没有可用的装备图。 */
export function equipmentArtwork(id: string | number): string | undefined {
  const image = equipmentIcons[String(id)]
  return image ? gameArtwork(`equipment/${image}`) : undefined
}

/** 仓库物品按扫描目录里的模板名取图；未配置自建图库时返回 undefined。 */
export function storageArtwork(template: string): string | undefined {
  const artwork = storageIcons[template]
  return artwork ? gameArtwork(artwork) : undefined
}
