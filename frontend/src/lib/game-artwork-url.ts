/**
 * @fileoverview 可选的自建图片库地址。
 *
 * Add by MHY, 移植 upstream_nanoda 时按本分支的离线约束改写：
 * 默认不请求任何外站；只有构建时显式配置 VITE_GAME_ARTWORK_BASE_URL（自建镜像）才拼远端地址，
 * 也不做第三方域名兜底或探测。未配置时所有图片都来自后端模板目录或随包资源。
 */

const configured = (import.meta.env.VITE_GAME_ARTWORK_BASE_URL || '').trim().replace(/\/+$/, '')

/** 是否显式配置了自建图库；界面据此决定要不要请求远端图片。 */
export const gameArtworkEnabled = configured.length > 0

/** 拼出自建图库地址；未配置时返回 undefined，调用方必须回退到本地资源。 */
export function gameArtwork(path: string): string | undefined {
  return gameArtworkEnabled ? `${configured}/${path}` : undefined
}
