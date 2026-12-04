/**
 * @fileoverview 卡片图片的可见性判定：进入视口后才发请求，已加载的图片保持可用。
 *
 * Add by MHY, 移植 upstream_nanoda。
 */

import {useCallback, useState} from 'react'

const waiting = new WeakMap<Element, () => void>()
let observer: IntersectionObserver | undefined

export function useVisibleImage() {
  const [visible, setVisible] = useState(false)
  const ref = useCallback((element: HTMLElement | null) => {
    if (!element || visible) return
    observer ??= new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.isIntersecting && entry.intersectionRect.width > 0 && entry.intersectionRect.height > 0) {
        waiting.get(entry.target)?.()
        waiting.delete(entry.target)
        observer!.unobserve(entry.target)
      }
    })
    waiting.set(element, () => setVisible(true))
    observer.observe(element)
    return () => {observer!.unobserve(element); waiting.delete(element)}
  }, [visible])
  return {ref, visible}
}
