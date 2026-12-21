import { useEffect, useState } from "react";
import type { Ref, View } from "./contract";

type FieldId = Ref | string;
type NodeInfo = {
  id: string;
  diagramId: string;
  reads: FieldId[];
  writes: FieldId[];
  state?: string;
  expansionRoster?: FieldId;
};
type Instance = {
  path: string[];
  status?: string;
  currentNode?: string;
  waitingFor?: string | null;
  nodes: NodeInfo[];
  transitions: { source: string; target: string; conditional: boolean; reads: FieldId[] }[];
};
type GraphExport = {
  projection: { revision: number; instances: Instance[] };
  mermaid: string;
};
type Cursor = { revision: number; position: number };
type AuditEvent = Cursor & {
  type: string;
  instanceId: string[];
  node: string | null;
  target: string | null;
  field: FieldId | null;
  action: string | null;
  reason: string | null;
};
type History = { throughRevision: number; events: AuditEvent[]; nextCursor: Cursor | null };
const keyOf = (path: string[]) => JSON.stringify(path);
const fieldText = (ref: FieldId) => typeof ref === "string" ? ref : [ref.key, ref.entity, ref.scope].join(" · ");
const translations: Record<string, string> = {
  WAITING: "Pendiente", CURRENT: "Actual", COMPLETED: "Completado", FAILED: "Fallido",
  INVALIDATED: "Invalidado", INACTIVE: "Inactivo", NOT_VISITED: "Sin visitar",
  DATA: "Datos", ACTION: "Acción", RETRY: "Reintento", REVIEW: "Revisión", CHILDREN: "Subgrafos",
  session_created: "Sesión creada", instance_added: "Instancia añadida", instance_removed: "Instancia retirada",
  field_provided: "Campo aportado", field_updated: "Campo corregido", node_completed: "Nodo completado",
  transition_taken: "Transición tomada", action_executed: "Acción ejecutada",
  node_invalidated: "Nodo invalidado", node_failed: "Nodo fallido",
  node_retry_pending: "Reintento pendiente", validation_rejected: "Validación rechazada",
  input_changed: "Cambió una entrada", route_changed: "Cambió la ruta", group_changed: "Cambió el grupo",
};
const label = (value: string) => translations[value] ?? value;

async function get<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(response.status === 403 ?
    "El acceso de inspección está desactivado." : "No se pudo consultar la inspección.");
  return await response.json() as T;
}

export function Inspector({ session }: { session: View }) {
  const [mode, setMode] = useState<"runtime" | "definition">("runtime");
  const [graph, setGraph] = useState<GraphExport>();
  const [history, setHistory] = useState<History>();
  const [instanceKey, setInstanceKey] = useState("");
  const [nodeKey, setNodeKey] = useState("");
  const [problem, setProblem] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const base = "/api/sessions/" + session.sessionId + "/inspection";

  useEffect(() => {
    const controller = new AbortController();
    setProblem("");
    setHistory(undefined);
    setGraph(undefined);
    async function load() {
      const current = await get<GraphExport>(base + "?view=" + mode, controller.signal);
      const events = await get<History>(
        base + "/events?through=" + current.projection.revision, controller.signal,
      );
      if (!controller.signal.aborted) {
        setGraph(current);
        setHistory(events);
      }
    }
    void load().catch(error => {
      if (!controller.signal.aborted) setProblem(error.message);
    });
    return () => controller.abort();
  }, [base, mode, session.revision]);

  const instances = graph?.projection.instances ?? [];
  const selected = instances.find(instance => keyOf(instance.path) === instanceKey) ?? instances[0];
  const node = selected?.nodes.find(item => item.id === nodeKey) ?? selected?.nodes[0];
  const names = new Map(session.instances.map(instance => [keyOf(instance.id), instance.title]));
  const name = (path: string[]) => names.get(keyOf(path)) ?? (path.join(" / ") || "Sesión");

  async function loadMore() {
    if (!history?.nextCursor || loadingMore) return;
    const { revision, position } = history.nextCursor;
    setLoadingMore(true);
    try {
      const page = await get<History>(base + "/events?through=" + history.throughRevision +
        "&afterRevision=" + revision + "&afterPosition=" + position);
      setHistory(current => current === history ?
        { ...page, events: [...history.events, ...page.events] } : current);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "No se pudo cargar el historial.");
    } finally {
      setLoadingMore(false);
    }
  }

  return <section className="panel inspector" aria-labelledby="inspector-title">
    <h2 id="inspector-title">Inspector de sesión</h2>
    <div className="inspector-controls">
      <label>Vista <select value={mode} onChange={event => {
        setMode(event.target.value === "definition" ? "definition" : "runtime");
      }}>
        <option value="runtime">Ejecución</option><option value="definition">Definición</option>
      </select></label>
      {selected && <label>Instancia <select value={keyOf(selected.path)} onChange={event => {
        setInstanceKey(event.target.value); setNodeKey("");
      }}>
        {instances.map(instance => <option value={keyOf(instance.path)} key={keyOf(instance.path)}>
          {name(instance.path)}
        </option>)}
      </select></label>}
      {node && <label>Nodo <select value={node.id} onChange={event => setNodeKey(event.target.value)}>
        {selected?.nodes.map(item => <option value={item.id} key={item.id}>{item.id}</option>)}
      </select></label>}
    </div>
    {problem && <p role="alert">{problem}</p>}
    {graph && selected && node && <>
      <p>Revisión {graph.projection.revision}{selected.waitingFor ? " · Espera de " +
        label(selected.waitingFor).toLowerCase() : ""}</p>
      <dl>
        {node.state && <><dt>Estado del nodo</dt><dd>{label(node.state)}</dd></>}
        <dt>Lecturas</dt><dd>{node.reads.map(fieldText).join(", ") || "Ninguna"}</dd>
        <dt>Salidas</dt><dd>{node.writes.map(fieldText).join(", ") || "Ninguna"}</dd>
        <dt>Lecturas de guardas</dt><dd>{[...new Set(selected.transitions
          .filter(edge => edge.source === node.diagramId)
          .flatMap(edge => edge.reads.map(fieldText)))].join(", ") || "Ninguna"}</dd>
        {node.expansionRoster && <><dt>Expansión</dt><dd>{fieldText(node.expansionRoster)}</dd></>}
      </dl>
      <details><summary>Diagrama Mermaid</summary>
        <textarea readOnly aria-label="Código Mermaid" rows={8} value={graph.mermaid} />
      </details>
    </>}
    {history && <section aria-label="Historial de eventos">
      <h3>Historial de eventos</h3>
      <ol className="inspection-events">
        {history.events.map(event => <li key={event.revision + ":" + event.position}>
          <strong>{label(event.type)}</strong>
          <span>{[
            "Revisión " + event.revision, name(event.instanceId), event.node,
            event.target, event.field && fieldText(event.field), event.action,
            event.reason && label(event.reason),
          ].filter(Boolean).join(" · ")}</span>
        </li>)}
      </ol>
      {history.nextCursor && <button type="button" disabled={loadingMore} onClick={() => void loadMore()}>
        Ver más eventos
      </button>}
    </section>}
  </section>;
}
