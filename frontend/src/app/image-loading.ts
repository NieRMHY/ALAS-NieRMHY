/**
 * @fileoverview 全站图片的加载生命周期：本地图、远端图与注入的 Markdown 图统一淡入，不改变布局。
 *
 * Add by MHY, 移植 upstream_nanoda。
 */

export function installImageLoading(root: HTMLElement) {
  const sources = new WeakMap<HTMLImageElement, string>()
  const reveals = new WeakMap<HTMLImageElement, Animation>()
  const animations = new Set<Animation>()
  const motion = matchMedia('(prefers-reduced-motion: reduce)')

  const prepare = (image: HTMLImageElement) => {
    const source = [image.getAttribute('src'), image.srcset, image.currentSrc].join('|')
    if (sources.get(image) === source) return
    sources.set(image, source)
    image.dataset.imageState = 'loading'
    // 同一元素换图时只取消我们自己的淡入动画。
    reveals.get(image)?.cancel()
  }
  // 本地主题把 --dur-1 定义成 calc(...)，getPropertyValue 拿到的是未解析的 token，
  // 直接 parseFloat 会得到 NaN 并让 animate 抛错；只认简单的时间字面量，其余用 240ms。
  const durationOf = (style: CSSStyleDeclaration) => {
    const match = style.getPropertyValue('--dur-1').trim().match(/^(-?\d*\.?\d+)(ms|s)$/)
    if (!match) return 240
    const value = Number(match[1]) * (match[2] === 's' ? 1000 : 1)
    return Number.isFinite(value) && value >= 0 ? value : 240
  }
  const reveal = (image: HTMLImageElement) => {
    prepare(image)
    if (image.dataset.imageState === 'loaded') return
    image.dataset.imageState = 'loaded'
    if (motion.matches) return
    const style = getComputedStyle(image)
    const animation = image.animate([{opacity: 0}, {opacity: style.opacity}], {
      duration: durationOf(style),
      easing: style.getPropertyValue('--ease-decelerate').trim() || 'ease-out',
    })
    reveals.set(image, animation)
    animations.add(animation)
    animation.onfinish = animation.oncancel = () => {animations.delete(animation)}
  }
  const watch = (image: HTMLImageElement) => {
    prepare(image)
    // 命中缓存的图片可能在插入前就已完成，不会再等到 load 事件。
    if (image.complete && image.naturalWidth > 0) reveal(image)
  }
  const scan = (node: Node) => {
    if (node instanceof HTMLImageElement) watch(node)
    if (node instanceof Element) node.querySelectorAll('img').forEach(watch)
  }
  const onLoad = (event: Event) => {
    if (event.target instanceof HTMLImageElement) reveal(event.target)
  }
  const onError = (event: Event) => {
    if (event.target instanceof HTMLImageElement) {
      prepare(event.target)
      event.target.dataset.imageState = 'error'
    }
  }
  const reduceMotion = () => {if (motion.matches) animations.forEach(animation => animation.cancel())}
  root.addEventListener('load', onLoad, true)
  root.addEventListener('error', onError, true)
  motion.addEventListener('change', reduceMotion)
  const observer = new MutationObserver(records => {
    for (const record of records) {
      if (record.type === 'attributes' && record.target instanceof HTMLImageElement) watch(record.target)
      else record.addedNodes.forEach(scan)
    }
  })
  observer.observe(root, {subtree: true, childList: true, attributes: true, attributeFilter: ['src', 'srcset']})
  scan(root)
  return () => {
    observer.disconnect()
    root.removeEventListener('load', onLoad, true)
    root.removeEventListener('error', onError, true)
    motion.removeEventListener('change', reduceMotion)
    animations.forEach(animation => animation.cancel())
  }
}
