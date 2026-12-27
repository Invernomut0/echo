import { useCallback, useMemo, useRef, useState, useEffect } from 'react'
// Use 3d-force-graph directly to avoid the AFRAME crash from react-force-graph's AR/VR bundle
import ForceGraph3DLib from '3d-force-graph'
import type { ForceGraph3DInstance } from '3d-force-graph'
import type React from 'react'
import { ArrowLeftRight, ArrowRight, ArrowUpRight, CornerDownLeft, Network, RotateCcw, Waypoints, X, Zap } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { GraphNode, GraphEdge } from '../api'
import { Card, Chip, EmptyState, Meter, Notice, PageHead } from './ui'
import '../css/graphs.css'

interface Props {
  nodes: GraphNode[]
  edges: GraphEdge[]
  coherenceScore?: number
  active: boolean
}

interface LinkCfg { color: string; label: string; sym: string; Icon: LucideIcon }

const RELATION_CFG: Record<string, LinkCfg> = {
  SUPPORTS:     { color: '#00a888', label: 'Sostiene',    sym: '↑', Icon: ArrowUpRight },
  CONTRADICTS:  { color: '#eb6263', label: 'Contraddice', sym: '⚡', Icon: Zap },
  REFINES:      { color: '#338ced', label: 'Precisa',     sym: '↔', Icon: ArrowLeftRight },
  DERIVES_FROM: { color: '#a9a9b4', label: 'Deriva da',   sym: '↙', Icon: CornerDownLeft },
}

// Semantic / episodic link types — coloured but NOT filterable (always visible)
const SEMANTIC_LINK_CFG: Record<string, LinkCfg> = {
  INFORMS:          { color: '#9887ef', label: 'Informa',   sym: '⟶', Icon: ArrowRight },
  SEMANTIC_RELATED: { color: '#9887ef', label: 'Correlato', sym: '≈', Icon: Waypoints },
  RECALLS:          { color: '#d28e05', label: 'Richiama',  sym: '↺', Icon: RotateCcw },
}

/** What each kind of node is called and the colour it has in the graph. */
const NODE_KIND: Record<string, { color: string; one: string; many: string }> = {
  belief:   { color: '#338ced', one: 'Convinzione', many: 'convinzioni' },
  semantic: { color: '#9887ef', one: 'Conoscenza',  many: 'conoscenze' },
  episodic: { color: '#d28e05', one: 'Episodio',    many: 'episodi' },
}
const kindOf = (n: GraphNode) => NODE_KIND[n.node_type ?? 'belief'] ?? NODE_KIND.belief
const pct = (v: number) => `${Math.round((v ?? 0) * 100)}%`

const ALL_LINK_CFG = { ...RELATION_CFG, ...SEMANTIC_LINK_CFG }

function isWebGLAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas')
    return !!(canvas.getContext('webgl2') || canvas.getContext('webgl'))
  } catch {
    return false
  }
}

export default function IdentityGraph({ nodes, edges, coherenceScore = 0, active }: Props) {
  const mountRef = useRef<HTMLDivElement>(null)
  const graphRef = useRef<ForceGraph3DInstance | null>(null)
  const selectedNodeRef = useRef<GraphNode | null>(null)
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null)
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const [webglAvailable] = useState<boolean>(() => isWebGLAvailable())

  const toggleHidden = useCallback((rel: string) => {
    setHidden(prev => {
      const next = new Set(prev)
      next.has(rel) ? next.delete(rel) : next.add(rel)
      return next
    })
  }, [])

  const relCounts = useMemo(() => {
    const m: Record<string, number> = {}
    edges.forEach(e => { m[e.relation] = (m[e.relation] ?? 0) + 1 })
    return m
  }, [edges])

  const nodeConnections = useMemo(() => {
    if (!selectedNode) return []
    return edges.filter(e => e.source === selectedNode.id || e.target === selectedNode.id)
  }, [selectedNode, edges])

  const graphData = useMemo(() => ({
    nodes: nodes.map(n => ({ ...n })),
    links: edges
      .filter(e => !hidden.has(e.relation))
      .map(e => ({ ...e })),
  }), [nodes, edges, hidden])

  // ── Init 3d-force-graph on mount (imperative API) ──────────────────────
  useEffect(() => {
    if (!mountRef.current || !webglAvailable) return
    const el = mountRef.current
    const { clientWidth: w, clientHeight: h } = el

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const graph = (ForceGraph3DLib as any)({ controlType: 'orbit' })(el)
      .backgroundColor('#121215')
      .showNavInfo(false)
      .width(w || 800)
      .height(h || 600)
      .nodeLabel((n: object) => {
        const node = n as GraphNode
        const typeLabel = node.node_type === 'semantic' ? 'conoscenza'
          : node.node_type === 'episodic' ? 'episodio'
          : 'convinzione'
        const scoreLabel = node.node_type === 'semantic' || node.node_type === 'episodic' ? 'rilevanza' : 'fiducia'
        return `<span style="font-size:11px;color:#ececf1">${node.content}<br/><small style="color:#a9a9b4">${typeLabel} · ${scoreLabel}: ${(node.confidence * 100).toFixed(0)}%</small></span>`
      })
      .nodeVal((n: object) => {
        const node = n as GraphNode
        if (node.node_type === 'semantic') return 1.5 + (node.confidence ?? 0.5) * 5
        if (node.node_type === 'episodic') return 1.2 + (node.confidence ?? 0.5) * 4
        return 2 + (node.confidence ?? 0.5) * 8
      })
      .nodeColor((n: object) => {
        const node = n as GraphNode
        if (selectedNodeRef.current?.id === node.id) return '#ffffff'
        const alpha = Math.round((0.4 + (node.confidence ?? 0.5) * 0.6) * 255).toString(16).padStart(2, '0')
        if (node.node_type === 'semantic') return `#9887ef${alpha}`
        if (node.node_type === 'episodic') return `#d28e05${alpha}`
        return `#338ced${alpha}`
      })
      .nodeOpacity(0.9)
      .linkColor((l: object) => {
        const link = l as GraphEdge
        return ALL_LINK_CFG[link.relation]?.color ?? '#8c8c97'
      })
      .linkWidth((l: object) => Math.max(0.8, ((l as GraphEdge).weight ?? 0.5) * 2.5))
      .linkLabel((l: object) => {
        const link = l as GraphEdge
        const cfg = ALL_LINK_CFG[link.relation]
        return `${cfg?.sym ?? '→'} ${link.relation} (${(link.weight ?? 0).toFixed(2)})`
      })
      .linkOpacity(0.7)
      .linkDirectionalArrowLength(4)
      .linkDirectionalArrowRelPos(1)
      .linkDirectionalParticles(1)
      .linkDirectionalParticleWidth(1.5)
      .enableNodeDrag(true)
      .onNodeClick((node: object) => {
        const n = node as GraphNode
        setSelectedNode(prev => {
          const next = prev?.id === n.id ? null : ({ ...n } as GraphNode)
          selectedNodeRef.current = next
          return next
        })
      })

    graphRef.current = graph

    const ro = new ResizeObserver(entries => {
      for (const entry of entries) {
        const { width, height } = entry.contentRect
        if (width > 0 && height > 0 && graphRef.current) {
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          ;(graphRef.current as any).width(width).height(height)
        }
      }
    })
    ro.observe(el)

    return () => {
      ro.disconnect()
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const g = graphRef.current as any
      if (g) {
        g.pauseAnimation?.()
        // Dispose Three.js renderer so the WebGL context is fully released.
        const renderer = g.renderer?.()
        try { renderer?.renderLists?.dispose?.() } catch (_) { /* ignore */ }
        try { renderer?.forceContextLoss?.() } catch (_) { /* ignore */ }
        try { renderer?.dispose?.() } catch (_) { /* ignore */ }
        g._destructor?.()
        // Remove all child nodes Three.js may have appended to the mount div
        el.innerHTML = ''
      }
      graphRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Update graph data when nodes / edges / hidden filter change.
  // IMPORTANT: preserve existing node positions from the running simulation so
  // the force layout does NOT restart from scratch (which would make nodes jump
  // and shift the camera) on every 5-second poll update.
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const g = graphRef.current as any
    if (!g) return
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const current = g.graphData() as { nodes: Array<{ id: string; x?: number; y?: number; z?: number; vx?: number; vy?: number; vz?: number }> }
    const posMap = new Map(
      current.nodes.map((n) => [n.id, { x: n.x, y: n.y, z: n.z, vx: n.vx ?? 0, vy: n.vy ?? 0, vz: n.vz ?? 0 }])
    )
    const stableNodes = graphData.nodes.map((n) => {
      const pos = posMap.get(n.id)
      return pos && pos.x !== undefined ? { ...n, ...pos } : n
    })
    g.graphData({ nodes: stableNodes, links: graphData.links })
  }, [graphData])

  // Re-apply nodeColor when selection changes so the highlight is visible
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    ;(graphRef.current as any)?.nodeColor((node: object) => {
      const n = node as GraphNode
      if (selectedNode && n.id === selectedNode.id) return '#ffffff'
      const alpha = Math.round((0.4 + (n.confidence ?? 0.5) * 0.6) * 255).toString(16).padStart(2, '0')
      if (n.node_type === 'semantic') return `#9887ef${alpha}`
      if (n.node_type === 'episodic') return `#d28e05${alpha}`
      return `#338ced${alpha}`
    })
  }, [selectedNode])

  // Pause rendering when tab is hidden, resume on re-activation.
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const g = graphRef.current as any
    if (!g) return
    if (active) {
      g.resumeAnimation?.()
      const el = mountRef.current
      if (el) {
        const { clientWidth, clientHeight } = el
        if (clientWidth > 0 && clientHeight > 0) {
          g.width?.(clientWidth).height?.(clientHeight)
        }
      }
      return
    }
    g.pauseAnimation?.()
  }, [active])

  // ── Overlay UI ───────────────────────────────────────────────────────────
  const kindCounts = Object.keys(NODE_KIND).map(k => ({
    key: k,
    ...NODE_KIND[k],
    n: nodes.filter(n => (n.node_type ?? 'belief') === k).length,
  }))
  const contradictions = relCounts['CONTRADICTS'] ?? 0

  if (!webglAvailable) {
    return (
      <div className="page">
        <PageHead
          title="Nodi e relazioni"
          sub={`${kindCounts.map(k => `${k.n} ${k.many}`).join(' · ')} · ${edges.length} relazioni`}
        >
          <Chip color="var(--accent)" title="Coerenza della rete di convinzioni">Coerenza {pct(coherenceScore)}</Chip>
        </PageHead>
        <Notice tone="warning">
          Il grafo 3D non è disponibile: WebGL è disattivato in questo browser. Qui sotto trovi gli stessi nodi in tabella.
        </Notice>
        <Card title="Nodi" sub="Convinzioni, conoscenze ed episodi, con la loro fiducia o rilevanza">
          {nodes.length === 0 ? (
            <EmptyState icon={<Network size={20} />} title="Ancora nessuna convinzione">
              I nodi compaiono qui man mano che ECHO forma convinzioni e ricordi.
            </EmptyState>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Contenuto</th>
                    <th scope="col">Tipo</th>
                    <th scope="col" className="num">Fiducia</th>
                  </tr>
                </thead>
                <tbody>
                  {nodes.map(n => {
                    const kind = kindOf(n)
                    return (
                      <tr key={n.id}>
                        <td className="wrap">{n.content}</td>
                        <td className="nowrap"><Chip color={kind.color}>{kind.one}</Chip></td>
                        <td className="num">{pct(n.confidence)}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>
    )
  }

  const selectedKind = selectedNode ? kindOf(selectedNode) : null

  return (
    <div className={`graph${selectedNode ? ' graph--side' : ''}`}>
      {/* 3D canvas mount point — 3d-force-graph renders into this div */}
      <div ref={mountRef} className="graph-canvas" />

      {/* Relation filters */}
      <div className="graph-overlay graph-overlay--top">
        <div className="chips" role="group" aria-label="Relazioni da mostrare">
          {Object.entries(RELATION_CFG).map(([rel, cfg]) => {
            const off = hidden.has(rel)
            const cnt = relCounts[rel] ?? 0
            return (
              <button
                key={rel}
                className="chip chip--tone"
                style={{ '--c': cfg.color } as React.CSSProperties}
                aria-pressed={!off}
                onClick={() => toggleHidden(rel)}
                title={off ? `Mostra: ${cfg.label}` : `Nascondi: ${cfg.label}`}
              >
                <cfg.Icon size={12} aria-hidden />
                <span>{cfg.label}</span>
                {cnt > 0 && <b>{cnt}</b>}
              </button>
            )
          })}
        </div>
      </div>

      {/* Numbers */}
      <ul className="graph-overlay graph-overlay--bottom graph-stats graph-glass">
        <li>Coerenza <b>{pct(coherenceScore)}</b></li>
        {kindCounts.map(k => (
          <li key={k.key}>
            <i style={{ '--c': k.color } as React.CSSProperties} aria-hidden />
            <b>{k.n}</b> {k.many}
          </li>
        ))}
        <li><b>{edges.length}</b> relazioni</li>
        {contradictions > 0 && (
          <li className="text-critical"><Zap size={12} aria-hidden /><b>{contradictions}</b> contraddizioni</li>
        )}
      </ul>

      {/* Node detail */}
      {selectedNode && selectedKind && (
        <aside className="graph-side" aria-label="Dettaglio del nodo">
          <div className="graph-side-head">
            <Chip color={selectedKind.color}>{selectedKind.one}</Chip>
            <button
              className="icon-btn"
              onClick={() => { selectedNodeRef.current = null; setSelectedNode(null) }}
              aria-label="Chiudi il dettaglio"
              title="Chiudi"
            >
              <X size={15} />
            </button>
          </div>
          <p className="graph-side-text">{selectedNode.content}</p>
          <Meter
            label={selectedNode.node_type === 'semantic' ? 'Importanza × forza' : selectedNode.node_type === 'episodic' ? 'Rilevanza' : 'Fiducia'}
            value={selectedNode.confidence}
            color={selectedKind.color}
          />

          {selectedNode.tags.length > 0 && (
            <>
              <h3>Etichette</h3>
              <div className="chips">
                {selectedNode.tags.map(tag => <Chip key={tag}>{tag}</Chip>)}
              </div>
            </>
          )}

          <h3>Relazioni <span className="text-muted">{nodeConnections.length}</span></h3>
          {nodeConnections.length === 0 ? (
            <p className="text-muted">Nessuna relazione</p>
          ) : (
            <ul className="rows graph-rows">
              {nodeConnections.map((e, i) => {
                const cfg = ALL_LINK_CFG[e.relation]
                const Icon = cfg?.Icon ?? ArrowRight
                const isOut = e.source === selectedNode.id
                const otherId = isOut ? e.target : e.source
                const other = nodes.find(n => n.id === otherId)
                return (
                  <li key={i}>
                    <div className="row" style={{ '--c': cfg?.color ?? 'var(--text-muted)' } as React.CSSProperties}>
                      <Icon size={14} aria-hidden />
                      <div className="row-main">
                        {cfg?.label ?? e.relation}
                        {!isOut && <span className="text-muted"> · in entrata</span>}
                        <small>{other?.content ?? otherId}</small>
                      </div>
                      <span className="row-meta" title="Peso">{(e.weight ?? 0).toFixed(2)}</span>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </aside>
      )}
    </div>
  )
}
