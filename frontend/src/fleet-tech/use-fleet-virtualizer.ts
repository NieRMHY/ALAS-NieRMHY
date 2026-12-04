/**
 * @fileoverview 大列表虚拟滚动的共享 hook：页面滚动的网格与表格滚动区共用同一套测量。
 *
 * Add by MHY, 移植 upstream_nanoda。Add by MHY：本地没有 shadcn 表格组件，
 * 这里的 content 就是表格的 <tbody> 或卡片的容器元素。
 */

import {useLayoutEffect, useState, type RefObject} from 'react'
import {observeElementRect, useVirtualizer, useWindowVirtualizer, type VirtualizerOptions} from '@tanstack/react-virtual'

/** 少于这个条数不启用虚拟滚动：一次性渲染更稳。 */
export const VIRTUAL_LIST_MIN_ITEMS = 40

const observeViewport: typeof observeElementRect = (instance, callback) => observeElementRect(instance, rect => callback({...rect, height: Math.min(rect.height, window.innerHeight)}))

/** 在页面滚动的网格与表格滚动区之间共享逐行测量。 */
export function useFleetVirtualizer<T extends HTMLElement>(content: RefObject<HTMLElement | null>, options: Pick<VirtualizerOptions<HTMLElement, T>, 'count' | 'estimateSize' | 'getItemKey' | 'rangeExtractor' | 'gap' | 'enabled'> & {resetKey: string}) {
  const [viewport, setViewport] = useState<HTMLElement | Window | null>(null)
  const [margin, setMargin] = useState(0)
  const enabled = options.enabled ?? options.count >= VIRTUAL_LIST_MIN_ITEMS
  useLayoutEffect(() => {
    if (!enabled || !content.current) return
    const measure = () => {
      let parent = content.current!.parentElement
      // 窄屏布局可能把 overflow:auto 留在随文档增长的主容器上。
      while (parent && parent !== document.body) {
        if (/(auto|scroll)/.test(getComputedStyle(parent).overflowY)
          && (parent.scrollHeight > parent.clientHeight + 1 || parent.clientHeight <= window.innerHeight)) break
        parent = parent.parentElement
      }
      const scroll = parent && parent !== document.body ? parent : window
      setViewport(scroll)
      const top = content.current!.getBoundingClientRect().top
      const offset = scroll instanceof HTMLElement ? top - scroll.getBoundingClientRect().top - scroll.clientTop + scroll.scrollTop : top + window.scrollY
      setMargin(previous => Math.abs(previous - offset) < 1 ? previous : offset)
    }
    measure()
    let frame = 0
    const scheduleMeasure = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(measure)
    }
    const observer = typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(scheduleMeasure)
    observer?.observe(content.current)
    observer?.observe(content.current.parentElement!)
    if (viewport instanceof HTMLElement) observer?.observe(viewport)
    window.addEventListener('resize', scheduleMeasure)
    return () => {observer?.disconnect(); cancelAnimationFrame(frame); window.removeEventListener('resize', scheduleMeasure)}
  }, [content, enabled, viewport])
  const header = content.current?.tagName === 'TBODY' ? margin : 0
  const common = {count: options.count, estimateSize: options.estimateSize, getItemKey: options.getItemKey,
    rangeExtractor: options.rangeExtractor, gap: options.gap, scrollMargin: margin, overscan: 1,
    scrollPaddingStart: header, useFlushSync: false, useAnimationFrameWithResizeObserver: true}
  const isElement = typeof HTMLElement !== 'undefined' && viewport instanceof HTMLElement
  const isWindow = typeof window !== 'undefined' && viewport === window
  const elementRows = useVirtualizer<HTMLElement, T>({...common,
    anchorTo: content.current?.closest('.table-scroll') === viewport ? 'end' : 'start',
    getScrollElement: () => isElement ? viewport as HTMLElement : null, enabled: enabled && isElement, observeElementRect: observeViewport})
  const windowRows = useWindowVirtualizer<T>({...common, enabled: enabled && isWindow})
  const virtualizer = isWindow ? windowRows : elementRows
  useLayoutEffect(() => {
    if (!enabled || !viewport) return
    const offset = viewport instanceof HTMLElement ? viewport.scrollTop : window.scrollY
    if (offset > margin) virtualizer.scrollToOffset(Math.max(0, margin - header))
  }, [enabled, viewport, options.resetKey])
  return {virtualizer, enabled, ready: enabled && viewport != null, margin}
}
