/**
 * @fileoverview 可选远端图片组件：显示加载态，失败时按调用方给的 fallbackSrc 回退，最后显示错误图标。
 *
 * Add by MHY, 移植 upstream_nanoda 并按离线约束收敛：本组件不自行拼备用域名，
 * 只请求调用方传入的地址；本地地址（非 http/https）直接当普通 img 渲染，不加包裹。
 */

import {useEffect, useRef, useState, type ComponentProps} from 'react'
import {ImageOff, LoaderCircle} from 'lucide-react'
import './RemoteImage.css'

type Props = Omit<ComponentProps<'img'>, 'ref'> & {fallbackSrc?: string; frameClassName?: string}

const classes = (...parts: (string | undefined)[]) => parts.filter(Boolean).join(' ')

/** 远端图片的加载反馈；换 src 时重新开始一轮请求，命中缓存的图片也一样。 */
export function RemoteImage({src, fallbackSrc, frameClassName, ...props}: Props) {
  if (!src || !/^https?:\/\//.test(src)) return <img {...props} src={src}/>
  return <RemoteImageRequest key={src} {...props} src={src} fallbackSrc={fallbackSrc} frameClassName={frameClassName}/>
}

function RemoteImageRequest({src, fallbackSrc, frameClassName, onLoad, onError, ...props}: Props) {
  const sources = [src, fallbackSrc].filter((value): value is string => !!value)
  const [attempt, setAttempt] = useState(0)
  const imageSrc = sources[attempt]
  const [state, setState] = useState<'loading' | 'loaded' | 'error'>('loading')
  const image = useRef<HTMLImageElement>(null)
  useEffect(() => {
    if (image.current?.complete && image.current.naturalWidth > 0) setState('loaded')
  }, [imageSrc])
  return <span className={classes('remote-image', frameClassName)} data-image-state={state} aria-busy={state === 'loading'}>
    <img {...props} ref={image} src={imageSrc} onLoad={event => {setState('loaded'); onLoad?.(event)}} onError={event => {
      if (attempt + 1 < sources.length) {setAttempt(attempt + 1); setState('loading')}
      else setState('error')
      onError?.(event)
    }}/>
    {state === 'loading' && <LoaderCircle className="remote-image-loader spin" aria-hidden="true"/>}
    {state === 'error' && <ImageOff className="remote-image-error" aria-hidden="true"/>}
  </span>
}
