import { useId, useMemo, useRef, useState } from "react";
import type { Diagram } from "./api";
import { Badge, Message, label, nodeLabel } from "./components";
import { layoutExecutionGraph } from "./executionGraphLayout";
import { followSection } from "./navigation";
import styles from "./GraphPanel.module.css";

const normalZoom = 100;
const zoomStep = 25;
const minZoom = 50;
const maxZoom = 175;

function GraphZoom({ zoom, onZoom, onFit }: { zoom: number; onZoom: (zoom: number) => void; onFit: () => void }) {
  return <div className={styles.zoom} role="group" aria-label="Zoom del grafo">
    <button type="button" aria-label="Alejar" title="Alejar" disabled={zoom <= minZoom}
      onClick={() => onZoom(Math.max(minZoom, zoom - zoomStep))}>−</button>
    <button type="button" className={styles.zoomValue} aria-label={`Restablecer zoom (${zoom} %)`} title="Restablecer zoom"
      onClick={() => onZoom(normalZoom)}>{zoom} %</button>
    <button type="button" aria-label="Acercar" title="Acercar" disabled={zoom >= maxZoom}
      onClick={() => onZoom(Math.min(maxZoom, zoom + zoomStep))}>+</button>
    <button type="button" className={styles.fit} onClick={onFit}>Ajustar a la vista</button>
  </div>;
}

export function GraphPanel({ diagram, execution, selectedNodeId, onSelectNode }: {
  diagram: Diagram;
  execution?: { currentNode?: string; waitingFor: string | null; route?: string[] };
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string) => void;
}) {
  const [zoom, setZoom] = useState(normalZoom);
  const viewportRef = useRef<HTMLDivElement>(null);
  const arrowId = useId();
  const { nodes, transitions } = diagram;
  const nodeById = new Map(nodes.map(node => [node.diagramId, node]));
  const route = execution?.route ?? [];
  const traversed = new Set(route.slice(1).map((target, index) => JSON.stringify([route[index], target])));
  const wasTraversed = (source: string, target: string) =>
    traversed.has(JSON.stringify([nodeById.get(source)!.id, nodeById.get(target)!.id]));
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
  const layout = useMemo(() => layoutExecutionGraph(diagram), [diagram]);
  const orderedNodes = execution ? nodes : Array.from(layout.positions.keys(), id => nodeById.get(id)!);
  const canvasWidth = layout.width;
  const nameOf = execution ? (id: string) => id : nodeLabel;

  function fitGraph() {
    const viewport = viewportRef.current;
    if (!viewport) return;
    const scale = Math.min(viewport.clientWidth / layout.width, viewport.clientHeight / layout.height, 1);
    setZoom(Math.max(1, Math.floor(scale * normalZoom)));
    viewport.scrollTo(0, 0);
  }

  function nodeBadge(node: Diagram["nodes"][number]) {
    if (execution) return <Badge value={node.state ?? "NOT_VISITED"} />;
    if (node.initial) return <span className="badge badge--info">Nodo inicial</span>;
    return node.action ? <span className="badge">Acción</span> : null;
  }

  return <section className={styles.panel} data-definition={!execution} id="graph" tabIndex={-1}
    aria-label={execution ? "Grafo de ejecución" : "Grafo de definición"}>
    <header className={styles.heading}>
      <div>
        <h2>{execution ? "Recorrido del grafo" : "Flujo del grafo"}</h2>
      </div>
      {execution?.waitingFor && <p>{label(execution.waitingFor)}</p>}
      {!execution && nodes.length > 0 && <GraphZoom zoom={zoom} onZoom={setZoom} onFit={fitGraph} />}
    </header>
    <div className={`surface ${styles.surface}`}>
      {nodes.length ? <div className={styles.viewport} ref={viewportRef}>
        <div className={styles.canvas} data-selected={!!selectedNode}
          style={{ width: canvasWidth, height: layout.height, zoom: execution ? undefined : zoom / normalZoom }}>
          <svg width={canvasWidth} height={layout.height} className={styles.edges} aria-hidden="true">
            <defs><marker id={arrowId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0L10 5L0 10z" fill="context-stroke" /></marker></defs>
            {layout.edges.map(edge => {
              const source = transitions[edge.index].source;
              const target = transitions[edge.index].target;
              const related = !!selectedNode && (source === selectedNode.diagramId || target === selectedNode.diagramId);
              return <path key={edge.index}
                className={styles.edge} data-conditional={edge.conditional} data-related={related}
                data-traversed={wasTraversed(source, target)}
                d={edge.path} markerEnd={`url(#${arrowId})`} />;
            })}
          </svg>
          {orderedNodes.map(node => {
            const point = layout.positions.get(node.diagramId)!;
            const current = node.id === execution?.currentNode;
            const selected = node.id === selectedNodeId;
            const related = relatedNodes.has(node.diagramId);
            return <button key={node.diagramId} type="button"
              className={styles.card} data-current={current} data-related={related} data-state={node.state}
              style={{ left: point.x, top: point.y, width: layout.cardWidth, height: layout.cardHeight }}
              aria-label={`Inspeccionar nodo ${node.id}`} aria-pressed={selected} aria-controls="node-inspector"
              onClick={() => onSelectNode(node.id)}>
              <strong title={node.id}>{nameOf(node.id)}</strong>
              {nodeBadge(node)}
            </button>;
          })}
        </div>
      </div> : <Message>No hay nodos disponibles.</Message>}
      <ol className={styles.nodes} role="list" aria-label={execution ? "Nodos y estados" : "Nodos y transiciones"}>
        {orderedNodes.map(node => {
          const edges = outgoing.get(node.diagramId)!;
          const current = node.id === execution?.currentNode;
          const selected = node.id === selectedNodeId;
          return <li className={styles.nodeRow} data-current={current} data-selected={selected} key={node.diagramId}>
            <div>
              <span className={styles.nodeSummary}><span className={styles.nodeText}>{nameOf(node.id)}</span>{nodeBadge(node)}</span>
              <button type="button" className={styles.nodeButton} aria-label={`Inspeccionar nodo ${node.id}`}
                aria-pressed={selected} aria-controls="node-inspector" onClick={() => onSelectNode(node.id)}>
                <span className={styles.nodeText}>{nameOf(node.id)}</span>{nodeBadge(node)}
              </button>
            </div>
            {edges.length > 0 && <ul className={styles.transitions} role="list" aria-label={`Transiciones desde ${node.id}`}>
              {edges.map(({ edge, index }) => <li className={styles.transition} data-conditional={edge.conditional}
                data-traversed={wasTraversed(edge.source, edge.target)} key={index}>
                <span aria-hidden="true">↳</span>
                <span className="sr-only">Transición{edge.conditional ? " condicional" : ""} a </span>
                <span>{nameOf(nodeById.get(edge.target)!.id)}</span>
                {wasTraversed(edge.source, edge.target) ? <span className={styles.transitionKind}>Recorrida</span>
                  : edge.conditional && <span className={styles.transitionKind} aria-hidden="true">Condicional</span>}
              </li>)}
            </ul>}
            {selected && <a className={styles.inspectorLink} href="#node-inspector" onClick={followSection}>Ver detalle del nodo</a>}
          </li>;
        })}
      </ol>
      {!!nodes.length && <footer className={styles.legend} aria-label="Leyenda del grafo">
        {execution?.currentNode && <span className={styles.legendItem}><i className={styles.legendCurrent} />Nodo actual</span>}
        {traversed.size > 0 && <span className={styles.legendItem}><i className={styles.legendRoute} />Ruta recorrida</span>}
        <span className={styles.legendItem}><i className={styles.legendSelected} />Nodo seleccionado</span>
        {transitions.some(edge => edge.conditional) &&
          <span className={styles.legendItem}><i className={styles.legendConditional} />Transición condicional</span>}
      </footer>}
    </div>
  </section>;
}
