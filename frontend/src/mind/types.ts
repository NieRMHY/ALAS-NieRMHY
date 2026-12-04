import type { Parameters } from '../api/generated'
import type { ShipNames } from '../fleet-tech/shipNames'

export type MindShip = Parameters['dock.stageImport']['ships'][number]
export type Rarity = 'N' | 'R' | 'SR' | 'SSR' | 'UR'
// Add by MHY, 移植 upstream_nanoda：目录条目可携带各服舰名，界面按语言显示。
export interface CatalogShip {nationality?: number; nation?: string; name: string; raw_name?: string; group_type?: number; code?: number | null; rarity: Rarity; base_rarity: Rarity; base_name: string; group: string; type: string; names?: ShipNames | null}
export interface MindCatalog {updated_at: string; ships: CatalogShip[]}
