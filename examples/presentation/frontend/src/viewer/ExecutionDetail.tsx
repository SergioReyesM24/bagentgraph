import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import { refKey } from "../contract";
import { ROOT, useResource } from "./api";
import type { Detail } from "./api";
import { Badge, Message, label } from "./components";
import { revealSection } from "./navigation";
import { Disclosure } from "./Disclosure";
import { ActivityPanel } from "./ExecutionActivity";
import { GraphPanel } from "./ExecutionGraph";

function DataPanel({ detail }: { detail: Detail }) {
  return <section className="surface data-panel" id="data" tabIndex={-1} aria-label="Datos guardados">
    <header className="section-heading"><h2>Datos guardados</h2><p>Revisión <span className="mono">{detail.revision}</span></p></header>
    {detail.fields.length ? <div className="table-scroll"><table>
      <thead><tr><th>Campo</th><th>Entidad y ámbito</th><th>Valor</th></tr></thead>
      <tbody>{detail.fields.map(({ ref, value }) => <tr key={refKey(ref)}>
        <td className="mono">{ref.key}</td><td className="muted">{ref.entity} · {ref.scope}</td>
        <td><code className="data-value">{typeof value === "string" ? value : JSON.stringify(value)}</code></td>
      </tr>)}</tbody>
    </table></div> : <Message>No hay valores autorizados en esta revisión.</Message>}
  </section>;
}

type ExecutionDiagram = NonNullable<Detail["diagram"]>;
type DiagramNode = ExecutionDiagram["nodes"][number];
type DiagramEdge = ExecutionDiagram["transitions"][number];

function TransitionList({ heading, edges, endpoint, nodes, emptyLabel }: {
  heading: string;
  edges: DiagramEdge[];
  endpoint: "source" | "target";
  nodes: Map<string, DiagramNode>;
  emptyLabel: string;
}) {
  return <section className="context-transitions">
    <header className="context-section-title"><h3>{heading}</h3><span className="mono">{edges.length}</span></header>
    {edges.length ? <ul>{edges.map((edge, index) => <li key={index}>
      <span className="mono">{nodes.get(edge[endpoint])!.id}</span>
      {edge.conditional && <span className="context-transition-kind">Condicional</span>}
    </li>)}</ul> : <p className="context-empty">{emptyLabel}</p>}
  </section>;
}

function NodeInspector({ detail, diagram, node }: { detail: Detail; diagram: ExecutionDiagram; node: DiagramNode }) {
  const nodeByDiagramId = new Map(diagram.nodes.map(item => [item.diagramId, item]));
  const incoming = diagram.transitions.filter(edge => edge.target === node.diagramId);
  const outgoing = diagram.transitions.filter(edge => edge.source === node.diagramId);
  return <section className="surface node-inspector" id="node-inspector" tabIndex={-1}
    aria-label="Inspección del nodo seleccionado" aria-live="polite">
      <header className="context-title"><h2>Nodo seleccionado</h2>{node.id === detail.currentNode &&
        <span className="node-current-label">{detail.status === "COMPLETED" ? "Nodo final" : "Nodo actual"}</span>}</header>
      <div className="current-node">
        <strong className="node-name">{node.id}</strong>
        <Badge value={node.state ?? "NOT_VISITED"} />
        {node.id === detail.currentNode && detail.waitingFor && <p className="node-help">{label(detail.waitingFor)}</p>}
      </div>
      {(node.initial || node.action) && <dl className="context-kv">
        {node.initial && <div><dt>Tipo</dt><dd>Nodo inicial</dd></div>}
        {node.action && <div><dt>Acción</dt><dd className="mono">{node.action}</dd></div>}
      </dl>}
      <Disclosure label="Transiciones del nodo">
        <TransitionList heading="Entrantes" edges={incoming} endpoint="source" nodes={nodeByDiagramId} emptyLabel="Sin transiciones entrantes" />
        <TransitionList heading="Salientes" edges={outgoing} endpoint="target" nodes={nodeByDiagramId} emptyLabel="Sin transiciones salientes" />
      </Disclosure>
  </section>;
}

function ExecutionMetadata({ detail }: { detail: Detail }) {
  return <dl className="execution-metadata">
    <div><dt>Estado</dt><dd><Badge value={detail.status} /></dd></div>
    <div><dt>Grafo</dt><dd>{detail.graph} <span className="version">v{detail.version}</span></dd></div>
    <div><dt>Revisión</dt><dd className="mono">r{detail.revision}</dd></div>
    {detail.currentNode && <div><dt>{detail.status === "COMPLETED" ? "Nodo final" : "Nodo actual"}</dt>
      <dd className="mono">{detail.currentNode}</dd></div>}
  </dl>;
}

export function ExecutionDetail({ id, headingRef, refresh, onRetry }: {
  id: string; headingRef: RefObject<HTMLHeadingElement | null>; refresh: number; onRetry: () => void;
}) {
  const request = useResource<Detail>(`${ROOT}/${encodeURIComponent(id)}`, refresh);
  const handledInitialHash = useRef(false);
  useEffect(() => {
    if (!request.data || handledInitialHash.current) return;
    handledInitialHash.current = true;
    const targetId = window.location.hash.slice(1);
    if (["graph", "activity", "data", "node-inspector"].includes(targetId)) {
      revealSection(targetId)?.scrollIntoView({ behavior: "auto", block: "start" });
    }
  }, [request.data]);
  return <article className="execution-panel" id="execution-detail" aria-labelledby="execution-heading">
    <header className="detail-heading">
      <p className="execution-id mono">{id}</p>
      <h1 id="execution-heading" ref={headingRef} tabIndex={-1}>Detalle de ejecución</h1>
      {request.data && <ExecutionMetadata detail={request.data} />}
    </header>
    {request.loading && (request.data
      ? <p className="refresh-status" role="status">Actualizando ejecución…</p>
      : <Message kind="loading">Cargando ejecución…</Message>)}
    {request.error && <Message kind="error">{request.error} <button className="button" onClick={onRetry}>Reintentar</button></Message>}
    {request.data && <DetailContent id={id} detail={request.data} refreshSignal={request.dataRefresh ?? 0} />}
  </article>;
}

function DetailContent({ id, detail, refreshSignal }: { id: string; detail: Detail; refreshSignal: number }) {
  const [selectedNodeOverride, setSelectedNodeOverride] = useState<string | null>(null);
  const diagram = detail.diagram;
  const selectedNode = diagram?.nodes.find(node => node.id === selectedNodeOverride)
    ?? diagram?.nodes.find(node => node.id === detail.currentNode)
    ?? diagram?.nodes.find(node => node.initial)
    ?? diagram?.nodes[0]
    ?? null;
  return <div className="execution-sections">
    {diagram ? <div className="graph-inspector-layout">
      <GraphPanel diagram={diagram} execution={{
        currentNode: detail.status === "COMPLETED" ? undefined : detail.currentNode,
        waitingFor: detail.waitingFor,
        route: diagram.route,
      }} selectedNodeId={selectedNode?.id ?? null} onSelectNode={setSelectedNodeOverride} />
      {selectedNode && <NodeInspector detail={detail} diagram={diagram} node={selectedNode} />}
    </div> : <section id="graph" className="surface" aria-label="Grafo">
      <Message>La topología de esta versión no está disponible.</Message>
    </section>}
    <Disclosure label="Registro de actividad">
      <ActivityPanel id={id} revision={detail.revision} refreshSignal={refreshSignal} />
    </Disclosure>
    <Disclosure label="Datos guardados"><DataPanel detail={detail} /></Disclosure>
  </div>;
}
