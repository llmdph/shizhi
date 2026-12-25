import { useMemo, useState, type PointerEvent } from 'react'
import { Minus, Plus, RotateCcw } from 'lucide-react'
import type { Concept, Relation } from '@/api'
import { Button } from './ui/button'

type Props = {
  title: string
  concepts: Concept[]
  relations: Relation[]
  selected?: number
  onSelect: (id: number) => void
}

type Node = Concept & { x: number; y: number; width: number; height: number }

const WIDTH = 1180
const HEIGHT = 680
const NODE_HEIGHT = 72

function nodeWidth(name: string) {
  return Math.min(220, Math.max(148, Array.from(name).length * 15 + 34))
}

function displayName(name: string) {
  const chars = Array.from(name)
  if (chars.length <= 12) return [name]
  return [chars.slice(0, 12).join(''), chars.slice(12, 24).join('') + (chars.length > 24 ? '…' : '')]
}

function linePath(source: { x: number; y: number }, target: { x: number; y: number }) {
  const middle = source.x + (target.x - source.x) * .52
  return `M ${source.x} ${source.y} C ${middle} ${source.y}, ${middle} ${target.y}, ${target.x} ${target.y}`
}

function relationPath(source: Node, target: Node) {
  const sourceOnRight = source.x <= target.x
  return linePath(
    { x: source.x + (sourceOnRight ? source.width / 2 : -source.width / 2), y: source.y },
    { x: target.x + (sourceOnRight ? -target.width / 2 : target.width / 2), y: target.y },
  )
}

function MapNode({ node, active, dimmed, onSelect }: { node: Node; active: boolean; dimmed: boolean; onSelect: () => void }) {
  const lines = displayName(node.name)
  return <g className="knowledge-map-node" role="button" tabIndex={0} aria-label={'查看知识点 ' + node.name}
    onClick={onSelect} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect() } }}
    opacity={dimmed ? .48 : 1}>
    <rect x={node.x - node.width / 2} y={node.y - NODE_HEIGHT / 2} width={node.width} height={NODE_HEIGHT}
      rx="16" fill={active ? '#e1eedc' : '#fff'} stroke={active ? '#46785e' : '#d7e5d2'} strokeWidth={active ? 2.5 : 1.5}/>
    <text x={node.x} y={node.y - (lines.length > 1 ? 8 : 0)} textAnchor="middle" className="knowledge-map-node-title">
      {lines.map((line, index) => <tspan key={index} x={node.x} dy={index ? 20 : 0}>{line}</tspan>)}
    </text>
    <text x={node.x} y={node.y + 25} textAnchor="middle" className="knowledge-map-node-hint">点击查看</text>
  </g>
}

export function KnowledgeMap({ title, concepts, relations, selected, onSelect }: Props) {
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [dragging, setDragging] = useState(false)

  const layout = useMemo(() => {
    const degree = new Map<number, number>()
    for (const relation of relations) {
      degree.set(relation.source, (degree.get(relation.source) ?? 0) + 1)
      degree.set(relation.target, (degree.get(relation.target) ?? 0) + 1)
    }
    const sorted = [...concepts].sort((a, b) => (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0) || a.id - b.id)
    const columns = Math.min(3, Math.max(1, Math.ceil(sorted.length / 7)))
    const rows = Math.ceil(sorted.length / columns)
    const nodes = new Map<number, Node>()
    sorted.forEach((concept, index) => {
      const column = Math.floor(index / rows)
      const row = index % rows
      nodes.set(concept.id, {
        ...concept,
        x: 385 + column * 325,
        y: (HEIGHT / (rows + 1)) * (row + 1),
        width: nodeWidth(concept.name),
        height: NODE_HEIGHT,
      })
    })
    return { nodes, sorted }
  }, [concepts, relations])

  const connected = useMemo(() => {
    const result = new Set<number>()
    if (selected === undefined) return result
    for (const relation of relations) {
      if (relation.source === selected) result.add(relation.target)
      if (relation.target === selected) result.add(relation.source)
    }
    return result
  }, [relations, selected])

  function reset() {
    setZoom(1)
    setPan({ x: 0, y: 0 })
  }

  function move(event: PointerEvent<SVGSVGElement>) {
    if (!dragging) return
    const rect = event.currentTarget.getBoundingClientRect()
    setPan(current => ({
      x: current.x + event.movementX / rect.width * WIDTH / zoom,
      y: current.y + event.movementY / rect.height * HEIGHT / zoom,
    }))
  }

  return <div className="knowledge-map-card">
    <div className="knowledge-map-toolbar">
      <div>
        <p className="eyebrow">知识结构</p>
        <p className="mt-1 text-sm text-muted-foreground">拖动画布查看，点击知识点查看解释和原文。</p>
      </div>
      <div className="flex items-center gap-2" aria-label="思维导图操作">
        <Button variant="outline" size="icon" title="缩小" aria-label="缩小" onClick={() => setZoom(value => Math.max(.65, value - .12))}><Minus/></Button>
        <span className="knowledge-map-scale" aria-live="polite">{Math.round(zoom * 100)}%</span>
        <Button variant="outline" size="icon" title="放大" aria-label="放大" onClick={() => setZoom(value => Math.min(1.65, value + .12))}><Plus/></Button>
        <Button variant="ghost" size="icon" title="还原视图" aria-label="还原视图" onClick={reset}><RotateCcw/></Button>
      </div>
    </div>
    <div className="knowledge-map-viewport" onPointerLeave={() => setDragging(false)}>
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={title + '的思维导图'}
        onPointerDown={event => { const target = event.target as Element; if (event.target === event.currentTarget || target.classList.contains('knowledge-map-background')) { setDragging(true); event.currentTarget.setPointerCapture(event.pointerId) } }}
        onPointerMove={move} onPointerUp={() => setDragging(false)}
        onWheel={event => { event.preventDefault(); setZoom(value => Math.max(.65, Math.min(1.65, value + (event.deltaY < 0 ? .08 : -.08)))) }}
        className={dragging ? 'is-dragging' : ''}>
        <defs>
          <marker id="knowledge-map-arrow" markerWidth="9" markerHeight="9" refX="7" refY="4.5" orient="auto">
            <path d="M0,0 L9,4.5 L0,9 Z" fill="#9bb49a"/>
          </marker>
          <filter id="knowledge-map-shadow" x="-20%" y="-20%" width="140%" height="140%">
            <feDropShadow dx="0" dy="5" stdDeviation="7" floodColor="#31533e" floodOpacity=".08"/>
          </filter>
        </defs>
        <g transform={`translate(${pan.x} ${pan.y}) scale(${zoom})`}>
          <rect className="knowledge-map-background" x="0" y="0" width={WIDTH} height={HEIGHT} rx="22" fill="#fbfcf8"/>
          <g className="knowledge-map-links">
            {layout.sorted.map(concept => {
              const node = layout.nodes.get(concept.id)!
              const start = { x: 220, y: HEIGHT / 2 }
              const end = { x: node.x - node.width / 2, y: node.y }
              return <path key={'root-' + concept.id} d={linePath(start, end)} className="knowledge-map-root-link"/>
            })}
            {relations.map(relation => {
              const source = layout.nodes.get(relation.source)
              const target = layout.nodes.get(relation.target)
              if (!source || !target) return null
              const focused = selected === relation.source || selected === relation.target
              return <g key={relation.id} opacity={selected === undefined || focused ? 1 : .3}>
                <path d={relationPath(source, target)}
                  className={focused ? 'knowledge-map-relation is-focused' : 'knowledge-map-relation'} markerEnd="url(#knowledge-map-arrow)"/>
                <text x={(source.x + target.x) / 2} y={(source.y + target.y) / 2 - 7} className="knowledge-map-relation-label">{relation.label}</text>
              </g>
            })}
          </g>
          <g filter="url(#knowledge-map-shadow)">
            <rect x="42" y={HEIGHT / 2 - 43} width="178" height="86" rx="20" fill="#225a47"/>
            <text x="131" y={HEIGHT / 2 - 7} textAnchor="middle" className="knowledge-map-root-title">{displayName(title).map((line, index) => <tspan key={index} x="131" dy={index ? 23 : 0}>{line}</tspan>)}</text>
            <text x="131" y={HEIGHT / 2 + 27} textAnchor="middle" className="knowledge-map-root-hint">资料主题</text>
          </g>
          <g filter="url(#knowledge-map-shadow)">
            {layout.sorted.map(concept => {
              const node = layout.nodes.get(concept.id)!
              const dimmed = selected !== undefined && selected !== concept.id && !connected.has(concept.id)
              return <MapNode key={concept.id} node={node} active={selected === concept.id} dimmed={dimmed} onSelect={() => onSelect(concept.id)}/>
            })}
          </g>
        </g>
      </svg>
    </div>
  </div>
}
