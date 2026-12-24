import { useEffect, useRef } from 'react'

const HEXAGON = '32,8 52.8,20 52.8,44 32,56 11.2,44 11.2,20'

/** Marcel's face. The eyes follow the mouse, blink, and read from left to right while the app is working. */
export default function Logo({ size = 34, busy = false }: { size?: number; busy?: boolean }) {
  const svg = useRef<SVGSVGElement>(null)
  useEffect(() => {
    if (busy || matchMedia('(prefers-reduced-motion: reduce)').matches) return
    let frame = 0
    const look = (x: number, y: number) => { svg.current?.style.setProperty('--look-x', `${x}px`); svg.current?.style.setProperty('--look-y', `${y}px`) }
    const move = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse') return
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        const b = svg.current?.getBoundingClientRect()
        if (!b) return
        const dx = e.clientX - b.left - b.width / 2, dy = e.clientY - b.top - b.height / 2, far = Math.hypot(dx, dy, b.width * 2)
        look((dx / far) * 6.5, (dy / far) * 6.5)
      })
    }
    const rest = () => look(0, 0)
    addEventListener('pointermove', move, { passive: true })
    document.documentElement.addEventListener('pointerleave', rest)
    return () => { cancelAnimationFrame(frame); rest(); removeEventListener('pointermove', move); document.documentElement.removeEventListener('pointerleave', rest) }
  }, [busy])
  return (
    <svg ref={svg} className="logo" data-busy={busy || undefined} width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
      <polygon points={HEXAGON} fill="#ffd43b" stroke="#ffd43b" strokeWidth="11" strokeLinejoin="round" />
      <g className="logo-look">
        <g className="logo-eyes" fill="#13201b"><rect x="20.5" y="24" width="8" height="15" rx="4" /><rect x="35.5" y="24" width="8" height="15" rx="4" /></g>
        <g className="logo-smile" fill="none" stroke="#13201b" strokeWidth="4" strokeLinecap="round"><path d="M20.5 34.5q4-7 8 0" /><path d="M35.5 34.5q4-7 8 0" /></g>
      </g>
    </svg>
  )
}
