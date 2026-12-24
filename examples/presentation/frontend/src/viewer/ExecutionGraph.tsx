import { useMemo } from "react";
import type { Detail } from "./api";
import { Badge, Message, label } from "./components";
import { layoutExecutionGraph } from "./executionGraphLayout";
import { followSection } from "./navigation";

type Diagram = Detail["diagram"];

export function GraphPanel({ detail, selectedNodeId, onSelectNode }: {
  detail: Detail;
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string) => void;
}) {
  const { nodes, transitions } = detail.diagram;
  const nodeById = new Map(nodes.map(node => [node.diagramId, node]));
  const outgoing = new Map(nodes.map(node => [node.diagramId, [] as { edge: Diagram["transitions"][number]; index: number }[]]));
  transitions.forEach((edge, index) => outgoing.get(edge.source)!.push({ edge, index }));
  const selectedNode = nodes.find(node => node.id === selectedNodeId);
  const relatedNodes = new Set<string>();
  if (selectedNode) {
    relatedNodes.add(selectedNode.diagramId);
    for (const edge of transitions) {
      if (edge.source === selectedNode.diagramId) relatedNodes.add(edge.target);
      if (edge.target === selectedNode.diagramId) relatedNodes.add(edge.source);
    }
  }
  const layout = useMemo(() => layoutExecutionGraph(detail.diagram), [detail.diagram]);
  const canvasWidth = layout.width;

  return <section className="graph-panel" id="graph" tabIndex={-1} aria-label="Grafo de ejecución">
    <header className="section-heading graph-section-heading">
      <h2>Recorrido del grafo</h2>
      {detail.waitingFor && <p>{label(detail.waitingFor)}</p>}
    </header>
    <div className="surface graph-surface">
      {nodes.length ? <div className="graph-scroll">
        <div className={`graph-canvas${selectedNode ? " graph-canvas--has-selection" : ""}`} style={{ width: canvasWidth, height: layout.height }}>
          <svg width={canvasWidth} height={layout.height} className="graph-edges" aria-hidden="true">
            <defs><marker id="graph-edge-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0L10 5L0 10z" fill="var(--muted)" /></marker></defs>
            {layout.edges.map(edge => {
              const source = transitions[edge.index].source;
              const target = transitions[edge.index].target;
              const related = !!selectedNode && (source === selectedNode.diagramId || target === selectedNode.diagramId);
              return <path key={edge.index}
                className={`graph-edge${edge.conditional ? " graph-edge--conditional" : ""}${related ? " graph-edge--related" : ""}`}
                d={edge.path} markerEnd="url(#graph-edge-arrow)" />;
            })}
          </svg>
          {nodes.map(node => {
            const point = layout.positions.get(node.diagramId)!;
            const current = node.id === detail.currentNode;
            const selected = node.id === selectedNodeId;
            const related = relatedNodes.has(node.diagramId);
            return <button key={node.diagramId} type="button"
              className={`graph-card${current ? " graph-card--current" : ""}${selected ? " graph-card--selected" : ""}${related && !selected ? " graph-card--related" : ""}`}
              style={{ left: point.x, top: point.y, width: layout.cardWidth, height: layout.cardHeight }}
              aria-label={`Inspeccionar nodo ${node.id}`} aria-pressed={selected} aria-controls="node-inspector"
              onClick={() => onSelectNode(node.id)}>
              <strong title={node.id}>{node.id}</strong><Badge value={node.state ?? "NOT_VISITED"} />
            </button>;
          })}
        </div>
      </div> : <Message>No hay nodos disponibles.</Message>}
      <ol className="node-list" role="list" aria-label="Nodos y estados">
        {nodes.map(node => {
          const edges = outgoing.get(node.diagramId)!;
          const current = node.id === detail.currentNode;
          const selected = node.id === selectedNodeId;
          return <li className={`graph-node-entry${current ? " graph-node-entry--current" : ""}${selected ? " graph-node-entry--selected" : ""}`} key={node.diagramId}>
            <div className="graph-node-summary">
              <span className="graph-node-summary-text"><span className="mono">{node.id}</span><Badge value={node.state ?? "NOT_VISITED"} /></span>
              <button type="button" className="graph-node-select" aria-label={`Inspeccionar nodo ${node.id}`}
                aria-pressed={selected} aria-controls="node-inspector" onClick={() => onSelectNode(node.id)}>
                <span className="mono">{node.id}</span><Badge value={node.state ?? "NOT_VISITED"} />
              </button>
            </div>
            {edges.length > 0 && <ul className="graph-node-transitions" role="list" aria-label={`Transiciones desde ${node.id}`}>
              {edges.map(({ edge, index }) => <li className={`graph-node-transition${edge.conditional ? " graph-node-transition--conditional" : ""}`} key={index}>
                <span aria-hidden="true">↳</span>
                <span className="sr-only">Transición{edge.conditional ? " condicional" : ""} a </span>
                <span>{nodeById.get(edge.target)!.id}</span>
                {edge.conditional && <span className="graph-transition-kind" aria-hidden="true">Condicional</span>}
              </li>)}
            </ul>}
            {selected && <a className="graph-node-inspector-link" href="#node-inspector" onClick={followSection}>Ver detalle del nodo</a>}
          </li>;
        })}
      </ol>
      {!!nodes.length && <footer className="graph-legend" aria-label="Leyenda del grafo">
        <span className="graph-legend-item"><i className="graph-legend-current" />Nodo actual</span>
        <span className="graph-legend-item"><i className="graph-legend-selected" />Nodo seleccionado</span>
        <span className="graph-legend-item"><i className="graph-legend-conditional" />Transición condicional</span>
      </footer>}
    </div>
  </section>;
}
