import { useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent, ReactNode, RefObject } from "react";
import { createRoot } from "react-dom/client";
import { refKey } from "./contract";
import type { Json, Ref } from "./contract";
import "./viewer.css";

type Execution = {
  id: string;
  graph: string;
  version: string;
  status: string;
  revision: number;
  lastActivity: string;
};
type GraphNode = {
  id: string;
  diagramId: string;
  initial?: boolean;
  state?: string;
  action?: string | null;
};
type Diagram = {
  nodes: GraphNode[];
  transitions: { source: string; target: string; conditional: boolean }[];
};
type Detail = Omit<Execution, "lastActivity"> & {
  currentNode: string;
  waitingFor: string | null;
  diagram: Diagram;
  fields: { ref: Ref; value: Json }[];
};
type Activity = {
  id: string;
  type: "attempt" | "committed";
  timestamp: string;
  actor: string;
  name: string;
  outcome: string;
  revision: number | null;
  operationId: string | null;
  confirmedRevision: number | null;
  expectedRevision: number | null;
  actualRevision: number | null;
  fields: (Ref | string)[];
};
type Page<T> = { items: T[]; nextCursor: string | null };
type ActivityPage = Page<Activity> & {
  revision: number;
  traceState: "available" | "disabled" | "unavailable";
  refreshRequired: boolean;
};
type Filters = { graph: string; version: string; status: string; from: string; to: string };
type ActivityFilter = "all" | "attempts" | "committed";
type RequestState<T> = { data?: T; error?: string; loading: boolean };
type Tab = "Actividad" | "Grafo" | "Datos";

const ROOT = "/api/viewer/executions";
const tabs: Tab[] = ["Actividad", "Grafo", "Datos"];
const emptyFilters: Filters = { graph: "", version: "", status: "", from: "", to: "" };
const descriptions: Record<string, string> = {
  WAITING: "Pendiente", COMPLETED: "Completada", FAILED: "Fallida", CURRENT: "Actual",
  INVALIDATED: "Invalidado", INACTIVE: "Inactivo", NOT_VISITED: "Sin visitar",
  DATA: "Datos requeridos", ACTION: "Acción pendiente", RETRY: "Reintento pendiente",
  REVIEW: "Pendiente de revisión", CHILDREN: "Pendiente de subgrafos",
  field_provided: "Campo aportado", field_updated: "Campo corregido", node_completed: "Nodo completado",
  transition_taken: "Transición tomada", action_executed: "Acción ejecutada",
  session_created: "Ejecución iniciada", node_failed: "Nodo fallido", node_invalidated: "Nodo invalidado",
  node_retry_pending: "Reintento pendiente", validation_rejected: "Validación rechazada",
  start: "Iniciar ejecución", discover: "Consultar ejecución", provide_data: "Aportar datos",
  perform_action: "Ejecutar acción",
  committed: "Confirmado", read: "Consulta", no_change: "Sin cambios", rejected: "Rechazado",
  conflict: "Conflicto", uncertain: "Resultado incierto", cancelled: "Cancelado", error: "Error",
};
const label = (name: string) => descriptions[name] ?? name;
const time = new Intl.DateTimeFormat("es", {
  day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit",
});
const fieldLabel = (ref: Ref | string) =>
  typeof ref === "string" ? ref : [ref.key, ref.entity, ref.scope].join(" · ");

function urlFor(path: string, values: Record<string, string | number | undefined> = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  return query.size ? `${path}?${query}` : path;
}

async function read<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal, headers: { Accept: "application/json" } });
  if (!response.ok) {
    if (response.status === 401 || response.status === 403) throw new Error("Acceso al visor restringido.");
    if (response.status === 404) throw new Error("El visor o esta ejecución no está disponible.");
    if (response.status === 422) throw new Error("Revisa los filtros o actualiza la consulta.");
    throw new Error("No se pudo consultar el visor. Vuelve a intentarlo.");
  }
  return await response.json() as T;
}

function useResource<T>(url: string) {
  const [state, setState] = useState<RequestState<T>>({ loading: true });
  useEffect(() => {
    const request = new AbortController();
    void read<T>(url, request.signal).then(data => {
      if (!request.signal.aborted) setState({ data, loading: false });
    }).catch(error => {
      if (!request.signal.aborted) setState({ error: error.message, loading: false });
    });
    return () => request.abort();
  }, [url]);
  return state;
}

function useMore<T, P extends Page<T>>(url: string, page: P | undefined) {
  const [extra, setExtra] = useState<P>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();
  const request = useRef<AbortController | undefined>(undefined);
  useEffect(() => () => request.current?.abort(), []);

  async function load() {
    const cursor = (extra ?? page)?.nextCursor;
    if (!cursor || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setPending(true);
    setError(undefined);
    try {
      const next = await read<P>(`${url}${url.includes("?") ? "&" : "?"}cursor=${encodeURIComponent(cursor)}`, controller.signal);
      if (!controller.signal.aborted) {
        setExtra(current => ({ ...next, items: [...(current ?? page)?.items ?? [], ...next.items] }));
      }
    } catch (problem) {
      if (!controller.signal.aborted && problem instanceof Error) setError(problem.message);
    } finally {
      request.current = undefined;
      if (!controller.signal.aborted) setPending(false);
    }
  }
  return { page: extra ?? page, load, pending, error };
}

function Badge({ value }: { value: string }) {
  const tone = ({
    COMPLETED: "positive", committed: "positive", WAITING: "attention", conflict: "attention",
    FAILED: "negative", rejected: "negative", error: "negative", uncertain: "attention", CURRENT: "info",
  } as Record<string, string>)[value] ?? "neutral";
  return <span className={`badge badge--${tone}`}><i aria-hidden="true" />{label(value)}</span>;
}

function Message({ kind = "empty", children }: { kind?: "error" | "loading" | "empty"; children: ReactNode }) {
  return <div className={`message message--${kind}`} role={kind === "error" ? "alert" : "status"}>{children}</div>;
}

function PageEnd({ more, pending, error, load }: {
  more?: string | null; pending: boolean; error?: string; load: () => void;
}) {
  if (!more && !error) return null;
  return <div className="page-end">
    {error && <span role="alert">{error}</span>}
    {more && <button className="button" disabled={pending} onClick={load}>{pending ? "Cargando…" : "Cargar más"}</button>}
  </div>;
}

function ListingResults({ url, selected, onOpen }: { url: string; selected: string | null; onOpen: (id: string) => void }) {
  const initial = useResource<Page<Execution>>(url);
  const more = useMore<Execution, Page<Execution>>(url, initial.data);
  if (initial.loading) return <Message kind="loading">Cargando ejecuciones…</Message>;
  if (initial.error) return <Message kind="error">{initial.error}</Message>;
  const items = more.page?.items ?? [];
  if (!items.length) return <Message>No hay ejecuciones para estos filtros.</Message>;
  return <section className="surface" aria-label="Listado">
    <div className="table-scroll"><table>
      <thead><tr><th>Ejecución</th><th>Grafo</th><th>Estado</th><th>Revisión</th><th>Última actividad</th></tr></thead>
      <tbody>{items.map(row => <tr key={row.id} className={selected === row.id ? "is-selected" : undefined}>
        <td><a className="run-link" title={row.id} data-execution-id={row.id} aria-current={selected === row.id ? "true" : undefined} href={executionUrl(row.id)} onClick={event => {
          if (!event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
            event.preventDefault();
            onOpen(row.id);
          }
        }}>{row.id}<span aria-hidden="true">↗</span></a></td>
        <td><strong title={row.graph}>{row.graph}</strong> <span className="version">v{row.version}</span></td>
        <td><Badge value={row.status} /></td>
        <td><span className="mono">r{row.revision}</span></td>
        <td className="muted"><time dateTime={row.lastActivity}>{time.format(new Date(row.lastActivity))}</time></td>
      </tr>)}</tbody>
    </table></div>
    <PageEnd more={more.page?.nextCursor} pending={more.pending} error={more.error} load={() => void more.load()} />
  </section>;
}

function Listing({ draft, setDraft, filters, setFilters, selected, onOpen }: {
  draft: Filters; setDraft: (value: Filters) => void; filters: Filters;
  setFilters: (value: Filters) => void; selected: string | null; onOpen: (id: string) => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const url = urlFor(ROOT, {
    graph: filters.graph.trim(), version: filters.version.trim(), status: filters.status,
    from: filters.from ? `${filters.from}T00:00:00Z` : undefined,
    to: filters.to ? `${filters.to}T23:59:59.999999Z` : undefined,
  });
  const change = (key: keyof Filters, value: string) => setDraft({ ...draft, [key]: value });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setFilters(draft);
    setRefresh(value => value + 1);
  };
  return <>
    <header className="page-heading">
      <div><h1 tabIndex={-1}>Ejecuciones</h1></div>
      <button className="button" onClick={() => setRefresh(value => value + 1)}><span aria-hidden="true">↻</span> Actualizar</button>
    </header>
    <form className="filter-bar surface" onSubmit={submit} aria-label="Filtrar ejecuciones">
      <label>Grafo<input value={draft.graph} onChange={event => change("graph", event.target.value)} placeholder="Todos" maxLength={100} /></label>
      <label>Versión<input value={draft.version} onChange={event => change("version", event.target.value)} placeholder="Todas" maxLength={100} /></label>
      <label>Estado<select value={draft.status} onChange={event => change("status", event.target.value)}>
        <option value="">Todos</option><option value="WAITING">Pendiente</option>
        <option value="COMPLETED">Completada</option><option value="FAILED">Fallida</option>
      </select></label>
      <label>Desde (UTC)<input type="date" value={draft.from} max={draft.to || undefined} onChange={event => change("from", event.target.value)} /></label>
      <label>Hasta (UTC)<input type="date" value={draft.to} min={draft.from || undefined} onChange={event => change("to", event.target.value)} /></label>
      <div className="filter-actions">
        <button className="button button--primary" type="submit">Aplicar filtros</button>
        {Object.values(draft).some(Boolean) && <button className="button button--plain" type="button" onClick={() => {
          setDraft(emptyFilters); setFilters(emptyFilters); setRefresh(value => value + 1);
        }}>Limpiar</button>}
      </div>
    </form>
    <ListingResults key={url + ":" + refresh} url={url} selected={selected} onOpen={onOpen} />
  </>;
}

function ActivityRows({ url, onRefresh, linked, follow }: {
  url: string; onRefresh: () => void; linked: string | null; follow: (operation: string | null, revision: number) => void;
}) {
  const initial = useResource<ActivityPage>(url);
  const more = useMore<Activity, ActivityPage>(url, initial.data);
  const [expanded, setExpanded] = useState<string | null>(null);
  if (initial.loading) return <Message kind="loading">Cargando actividad…</Message>;
  if (initial.error) return <Message kind="error">{initial.error}</Message>;
  const page = more.page;
  return <>
    {page?.traceState === "unavailable" && <div className="notice" role="status">Las trazas no están disponibles. El historial confirmado sigue accesible.</div>}
    {page?.traceState === "disabled" && <div className="notice" role="status">El registro de intentos está desactivado.</div>}
    {page?.refreshRequired && <div className="notice" role="status">
      La fuente de actividad cambió. <button className="button button--plain" onClick={onRefresh}>Actualizar actividad</button>
    </div>}
    {page && page.items.length > 0 ? <section className="surface" aria-label="Cronología">
      <ul className="activity-list">{page.items.map(row => {
        const open = expanded === row.id;
        const inspectionId = `activity-inspection-${row.id}`;
        const isLinked = linked !== null && linked === row.operationId && row.type === "committed";
        return <li key={row.id} className={`activity-item${isLinked ? " linked-event" : ""}`}>
          <div className="activity-row">
            <span className={`source source--${row.type}`}>{row.type === "attempt" ? "Intento" : "Evento"}</span>
            <strong title={row.name}>{label(row.name)}</strong>
            <Badge value={row.type === "committed" ? "committed" : row.outcome} />
          </div>
          <div className="activity-meta">
            <time className="muted" dateTime={row.timestamp}>{time.format(new Date(row.timestamp))}</time>
            <span className="actor-label">{row.actor || "—"}</span>
            {row.type === "committed" && row.revision !== null ? <span className="mono">r{row.revision}</span> :
              row.confirmedRevision != null && row.operationId ? <button className="inline-link mono" onClick={() => follow(row.operationId, row.confirmedRevision!)}>
                r{row.confirmedRevision} ↗<span className="sr-only"> Ver cambios guardados</span>
              </button> :
                row.expectedRevision != null && row.actualRevision != null ?
                  <span className="mono" title="Revisión esperada → revisión encontrada">r{row.expectedRevision} → r{row.actualRevision}</span> : null}
            <button className="activity-expand inline-link" aria-expanded={open} aria-controls={inspectionId}
              aria-label={`Inspeccionar ${row.type === "attempt" ? "intento" : "evento"}: ${label(row.name)}`}
              onClick={() => setExpanded(open ? null : row.id)}>{open ? "Ocultar detalles" : "Inspeccionar"}</button>
          </div>
          <div id={inspectionId} className="activity-inspection" hidden={!open}>
            <dl>
              <div><dt>Operación</dt><dd className="mono">{row.operationId || "—"}</dd></div>
              {row.type === "attempt" && <>
                <div><dt>Revisión esperada</dt><dd className="mono">{row.expectedRevision == null ? "—" : `r${row.expectedRevision}`}</dd></div>
                <div><dt>Revisión encontrada</dt><dd className="mono">{row.actualRevision == null ? "—" : `r${row.actualRevision}`}</dd></div>
                <div><dt>Revisión confirmada</dt><dd className="mono">{row.confirmedRevision == null ? "—" : `r${row.confirmedRevision}`}</dd></div>
              </>}
              <div><dt>Campos</dt><dd>{row.fields?.length ? row.fields.map(fieldLabel).join(", ") : "—"}</dd></div>
            </dl>
            {row.type === "attempt" && row.actualRevision != null && <button className="inline-link" onClick={() => follow(null, row.actualRevision!)}>
              Ver historial hasta r{row.actualRevision}
            </button>}
          </div>
        </li>;
      })}</ul>
      <PageEnd more={page.refreshRequired ? null : page.nextCursor} pending={more.pending} error={more.error} load={() => void more.load()} />
    </section> : <Message>No hay actividad para este filtro.</Message>}
  </>;
}

function ActivityPanel({ id, revision }: { id: string; revision: number }) {
  const [filter, setFilter] = useState<ActivityFilter>("all");
  const [linked, setLinked] = useState<{ operation: string | null; revision: number } | null>(null);
  const [refresh, setRefresh] = useState(0);
  const url = urlFor(`${ROOT}/${encodeURIComponent(id)}/activity`, { type: filter, revision: linked?.revision ?? revision });
  const options = [["all", "Todo"], ["attempts", "Intentos"], ["committed", "Cambios guardados"]] as const;
  return <>
    <div className="activity-toolbar">
      <div className="segmented" role="group" aria-label="Tipo de actividad">
        {options.map(([kind, text]) => <button key={kind} aria-pressed={kind === filter} onClick={() => {
          setLinked(null); setFilter(kind);
        }}>{text}</button>)}
      </div>
      <span className="muted">Hasta la revisión <span className="mono">{linked?.revision ?? revision}</span></span>
    </div>
    {linked && <p className="notice" role="status">{linked.operation
      ? "Se resaltan los eventos asociados a la operación seleccionada."
      : `Historial hasta r${linked.revision}. La revisión encontrada no identifica una operación asociada.`} <button className="button button--plain" onClick={() => setLinked(null)}>Ver revisión actual</button></p>}
    <ActivityRows key={url + ":" + refresh} url={url} linked={linked?.operation ?? null} follow={(operation, confirmedRevision) => {
      setLinked({ operation, revision: confirmedRevision }); setFilter("committed");
    }} onRefresh={() => setRefresh(value => value + 1)} />
  </>;
}

function GraphPanel({ detail }: { detail: Detail }) {
  const { nodes, transitions } = detail.diagram;
  const depth = new Map<string, number>();
  const first = nodes.find(node => node.initial) ?? nodes[0];
  if (first) depth.set(first.diagramId, 0);
  let frontier = first ? [first.diagramId] : [];
  while (frontier.length) {
    const next: string[] = [];
    for (const source of frontier) {
      for (const edge of transitions) {
        if (edge.source === source && !depth.has(edge.target)) {
          depth.set(edge.target, depth.get(source)! + 1);
          next.push(edge.target);
        }
      }
    }
    frontier = next;
  }
  const disconnected = Math.max(0, ...depth.values()) + 1;
  const lanes = new Map<number, number>();
  const positions = new Map(nodes.map(node => {
    const column = depth.get(node.diagramId) ?? disconnected;
    const row = lanes.get(column) ?? 0;
    lanes.set(column, row + 1);
    return [node.diagramId, { x: 28 + column * 242, y: 30 + row * 104 }];
  }));
  const width = Math.max(0, ...[...positions.values()].map(point => point.x)) + 215;
  const height = Math.max(0, ...[...positions.values()].map(point => point.y)) + 110;
  return <section className="surface graph-panel" aria-label="Grafo de ejecución">
    <header className="section-heading"><h2>Recorrido</h2>
      <p>{detail.waitingFor ? label(detail.waitingFor) : "Estado y transiciones del grafo"}</p></header>
    {nodes.length ? <div className="graph-scroll"><div className="graph-canvas" style={{ width, height }} aria-hidden="true">
      <svg width={width} height={height} className="graph-edges">
        <defs><marker id="edge-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M1 1L7 4L1 7" fill="none" stroke="#7488a5" /></marker></defs>
        {transitions.map((edge, index) => {
          const a = positions.get(edge.source);
          const b = positions.get(edge.target);
          if (!a || !b) return null;
          const start = a.x + 185;
          const end = b.x;
          return <path key={index} d={`M ${start} ${a.y + 32} C ${start + 32} ${a.y + 32}, ${end - 30} ${b.y + 32}, ${end} ${b.y + 32}`}
            stroke="#7488a5" strokeDasharray={edge.conditional ? "4 4" : undefined} strokeWidth="1.5" fill="none" markerEnd="url(#edge-arrow)" />;
        })}
      </svg>
      {nodes.map(node => {
        const point = positions.get(node.diagramId)!;
        const current = node.id === detail.currentNode;
        return <div key={node.diagramId} className={`graph-card${current ? " graph-card--current" : ""}`} style={{ left: point.x, top: point.y }}>
          <strong>{node.id}</strong><Badge value={node.state ?? "NOT_VISITED"} />
        </div>;
      })}
    </div></div> : <Message>No hay nodos disponibles.</Message>}
    <ol className="node-list" aria-label="Nodos y estados">
      {nodes.map(node => <li key={node.diagramId}><span className="mono">{node.id}</span><Badge value={node.state ?? "NOT_VISITED"} />
        {node.id === detail.currentNode && <span className="muted">Nodo actual</span>}
      </li>)}
    </ol>
  </section>;
}

function DataPanel({ detail }: { detail: Detail }) {
  if (!detail.fields.length) return <Message>No hay valores autorizados en esta revisión.</Message>;
  return <section className="surface" aria-label="Datos guardados">
    <header className="section-heading"><h2>Datos guardados</h2><p>Revisión <span className="mono">{detail.revision}</span></p></header>
    <div className="table-scroll"><table>
      <thead><tr><th>Campo</th><th>Entidad y ámbito</th><th>Valor</th></tr></thead>
      <tbody>{detail.fields.map(({ ref, value }) => <tr key={refKey(ref)}>
        <td className="mono">{ref.key}</td><td className="muted">{ref.entity} · {ref.scope}</td>
        <td><code className="data-value">{typeof value === "string" ? value : JSON.stringify(value)}</code></td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}

function ExecutionDetail({ id, onClose, headingRef }: {
  id: string; onClose: () => void; headingRef: RefObject<HTMLHeadingElement | null>;
}) {
  const [refresh, setRefresh] = useState(0);
  const [tab, setTab] = useState<Tab>("Actividad");
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  return <>
    <header className="panel-heading">
      <div><h2 ref={headingRef} tabIndex={-1}>Ejecución</h2><p className="mono execution-id">{id}</p></div>
      <div className="panel-actions">
        <button className="button" aria-label="Actualizar ejecución" title="Actualizar ejecución" onClick={() => setRefresh(value => value + 1)}><span aria-hidden="true">↻</span></button>
        <button className="button panel-close" aria-label="Cerrar detalle de ejecución" title="Cerrar detalle de ejecución" onClick={onClose}><span aria-hidden="true">×</span></button>
      </div>
    </header>
    <div className="panel-body">
      <DetailContent key={refresh} id={id} tab={tab} changeTab={setTab} tabRefs={tabRefs.current} />
    </div>
  </>;
}

function DetailContent({ id, tab, changeTab, tabRefs }: {
  id: string; tab: Tab; changeTab: (tab: Tab) => void; tabRefs: (HTMLButtonElement | null)[];
}) {
  const { data: detail, error, loading } = useResource<Detail>(`${ROOT}/${encodeURIComponent(id)}`);
  if (loading) return <Message kind="loading">Cargando ejecución…</Message>;
  if (error || !detail) return <Message kind="error">{error ?? "No se pudo consultar la ejecución."}</Message>;
  const moveTab = (event: KeyboardEvent, index: number) => {
    let next;
    if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
    if (event.key === "ArrowLeft") next = (index + tabs.length - 1) % tabs.length;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = tabs.length - 1;
    if (next === undefined) return;
    event.preventDefault();
    changeTab(tabs[next]);
    tabRefs[next]?.focus();
  };
  return <>
    <dl className="metadata surface">
      <div><dt>Grafo</dt><dd>{detail.graph} <span className="version">v{detail.version}</span></dd></div>
      <div><dt>Estado</dt><dd><Badge value={detail.status} /></dd></div>
      <div><dt>Revisión</dt><dd className="mono">r{detail.revision}</dd></div>
      <div><dt>Nodo actual</dt><dd className="mono">{detail.currentNode || "—"}</dd></div>
    </dl>
    <div className="tabs" role="tablist" aria-label="Detalle de ejecución">
      {tabs.map((item, index) => <button id={`tab-${index}`} key={item} role="tab" aria-selected={tab === item}
        aria-controls={`panel-${index}`} tabIndex={tab === item ? 0 : -1}
        ref={element => { tabRefs[index] = element; }} onClick={() => changeTab(item)}
        onKeyDown={event => moveTab(event, index)}>{item}</button>)}
    </div>
    {tabs.map((item, index) => <div className="detail-tabpanel" key={item} role="tabpanel" tabIndex={0} id={`panel-${index}`} aria-labelledby={`tab-${index}`} hidden={tab !== item}>
      {item === "Actividad" && <ActivityPanel id={id} revision={detail.revision} />}
      {item === "Grafo" && <GraphPanel detail={detail} />}
      {item === "Datos" && <DataPanel detail={detail} />}
    </div>)}
  </>;
}

const urlSelection = () => new URLSearchParams(window.location.search).get("execution");

function executionUrl(id: string | null) {
  const url = new URL(window.location.href);
  if (id === null) url.searchParams.delete("execution");
  else url.searchParams.set("execution", id);
  return `${url.pathname}${url.search}${url.hash}`;
}

function Viewer() {
  const [selected, setSelected] = useState(urlSelection);
  const [draft, setDraft] = useState(emptyFilters);
  const [filters, setFilters] = useState(emptyFilters);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const previousSelection = useRef<string | null>(null);
  useEffect(() => {
    const pop = () => setSelected(urlSelection());
    window.addEventListener("popstate", pop);
    return () => window.removeEventListener("popstate", pop);
  }, []);
  useEffect(() => {
    const previous = previousSelection.current;
    if (selected) headingRef.current?.focus();
    else if (previous) {
      const links = document.querySelectorAll<HTMLAnchorElement>(".run-link");
      const link = Array.from(links).find(element => element.dataset.executionId === previous);
      (link ?? document.querySelector<HTMLElement>(".listing-pane h1"))?.focus();
    }
    previousSelection.current = selected;
  }, [selected]);
  function open(id: string) {
    if (id === selected) return;
    const depth = selected ? window.history.state?.viewerListDepth : 0;
    window.history.pushState(
      typeof depth === "number" ? { viewerListDepth: depth + 1 } : null,
      "", executionUrl(id),
    );
    setSelected(id);
  }
  function close() {
    if (!selected) return;
    const depth = window.history.state?.viewerListDepth;
    if (typeof depth === "number" && depth > 0) window.history.go(-depth);
    else {
      window.history.replaceState(window.history.state, "", executionUrl(null));
      setSelected(null);
    }
  }

  return <div className="console-layout">
    <aside className="rail">
      <a className="brand" href="/viewer.html" onClick={event => { event.preventDefault(); close(); }}>
        <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span><span>BAgentGraph</span>
      </a>
      <nav aria-label="Navegación principal"><a href="/viewer.html" className="nav-active" aria-current="page"
        onClick={event => { event.preventDefault(); close(); }}><span aria-hidden="true">▤</span> Ejecuciones</a></nav>
    </aside>
    <main>
      <div className={`viewer-workspace${selected ? " viewer-workspace--selected" : ""}`}>
        <div className="listing-pane">
          <Listing draft={draft} setDraft={setDraft} filters={filters} setFilters={setFilters} selected={selected} onOpen={open} />
        </div>
        {selected && <aside className="execution-panel" aria-label="Detalle de ejecución">
          <ExecutionDetail key={selected} id={selected} onClose={close} headingRef={headingRef} />
        </aside>}
      </div>
    </main>
  </div>;
}

createRoot(document.getElementById("root")!).render(<Viewer />);
