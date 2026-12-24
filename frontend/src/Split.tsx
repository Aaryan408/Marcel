import type { ReactNode } from 'react'
import { Group, Panel, Separator, useDefaultLayout } from 'react-resizable-panels'
import { useDesktop } from './hooks'

/** Text beside its source. The divider works with the mouse, touch and arrow keys. On small screens the two are stacked. */
export default function Split({ left, right }: { left: ReactNode; right: ReactNode }) {
  const desktop = useDesktop()
  const saved = useDefaultLayout({ id: 'split', storage: localStorage })
  if (!desktop) return <div className="flex flex-col gap-3 px-3 pb-24">{left}{right}</div>
  return (
    <Group className="min-h-0 flex-1 pr-3 pb-3" defaultLayout={saved.defaultLayout} onLayoutChanged={saved.onLayoutChanged}>
      <Panel id="text" defaultSize="42%" minSize="28%" className="flex">{left}</Panel>
      <Separator className="divider" aria-label="Resize the answer and the document"><i /></Separator>
      <Panel id="source" minSize="30%" className="flex">{right}</Panel>
    </Group>
  )
}
