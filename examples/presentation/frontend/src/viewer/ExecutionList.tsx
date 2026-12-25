import { useState } from "react";
import type { FormEvent, MouseEvent } from "react";
import { ROOT, emptyFilters, urlFor, useMore, useResource } from "./api";
import type { Execution, Filters, Page } from "./api";
import { Badge, Message, PageEnd } from "./components";
import { executionLinkId, executionUrl } from "./navigation";
import styles from "./ExecutionList.module.css";

const statusOptions = [
  { value: "", label: "Todos" },
  { value: "WAITING", label: "Pendientes" },
  { value: "COMPLETED", label: "Completadas" },
  { value: "FAILED", label: "Fallidas" },
];
const day = new Intl.DateTimeFormat("es", { dateStyle: "medium" });
const hour = new Intl.DateTimeFormat("es", { timeStyle: "medium" });

function ListingResults({ url, onOpen }: { url: string; onOpen: (id: string) => void }) {
  const [retry, setRetry] = useState(0);
  const initial = useResource<Page<Execution>>(url, retry);
  const more = useMore<Execution, Page<Execution>>(url, initial.data);
  if (initial.loading) return <Message kind="loading">Cargando ejecuciones…</Message>;
  if (initial.error) return <Message kind="error">
    <span>{initial.error}</span>
    <button className="button" onClick={() => setRetry(value => value + 1)}>Reintentar</button>
  </Message>;
  const items = more.page?.items ?? [];
  if (!items.length) return <Message>No hay ejecuciones para estos filtros.</Message>;
  function openExecution(event: MouseEvent<HTMLAnchorElement>, id: string) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onOpen(id);
  }
  return <section className={`surface ${styles.results}`} aria-label="Listado">
    <table>
      <thead><tr>
        <th scope="col" className={styles.identityColumn}>Ejecución</th><th scope="col" className={styles.stateColumn}>Estado</th>
        <th scope="col" className={styles.revisionColumn}>Revisión</th>
        <th scope="col" className={styles.activityColumn}>Última actividad</th>
        <th scope="col" className={styles.actionsColumn}><span className="sr-only">Acciones</span></th>
      </tr></thead>
      <tbody>{items.map(row => {
        const lastActivity = new Date(row.lastActivity);
        return <tr className={styles.run} key={row.id}>
          <th scope="row"><div className={styles.identity}>
            <span className={styles.graphMark} aria-hidden="true"><span className="viewer-icon viewer-icon--graph" /></span>
            <div className={styles.identityText}>
              <div className={styles.graphName}><strong title={row.graph}>{row.graph}</strong><span className="version">v{row.version}</span></div>
              <code className={styles.runId} title={row.id}>{row.id}</code>
              <span className={styles.mobileActivity}><code>r{row.revision}</code> · <time dateTime={row.lastActivity}>{day.format(lastActivity)}</time></span>
            </div>
          </div></th>
          <td><Badge value={row.status} /></td>
          <td className={styles.revisionColumn}><code className={styles.revision}>r{row.revision}</code></td>
          <td className={styles.activityColumn}><time dateTime={row.lastActivity}>{day.format(lastActivity)}
            <span className={styles.hour}>{hour.format(lastActivity)}</span></time></td>
          <td className={styles.actionsColumn}><a className={styles.runAction} id={executionLinkId(row.id)} href={executionUrl(row.id)}
            aria-label={`Ver detalle de ${row.id}`} onClick={event => openExecution(event, row.id)}>
            Ver detalle
          </a></td>
        </tr>;
      })}</tbody>
    </table>
    <PageEnd more={more.page?.nextCursor} pending={more.pending} error={more.error} load={() => void more.load()} />
  </section>;
}

export function Listing({ onOpen, refresh, onRefresh }: {
  onOpen: (id: string) => void;
  refresh: number; onRefresh: () => void;
}) {
  const [draft, setDraft] = useState<Filters>(emptyFilters);
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  const url = urlFor(ROOT, {
    graph: filters.graph.trim(), version: filters.version.trim(), status: filters.status,
    from: filters.from ? `${filters.from}T00:00:00Z` : undefined,
    to: filters.to ? `${filters.to}T23:59:59.999999Z` : undefined,
  });
  const change = (key: keyof Filters, value: string) => setDraft({ ...draft, [key]: value });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setFilters(draft);
    onRefresh();
    const popup = event.currentTarget.closest("details");
    if (popup) popup.open = false;
    popup?.querySelector("summary")?.focus();
  };
  function filterByStatus(status: string) {
    setDraft(previous => ({ ...previous, status }));
    setFilters(previous => ({ ...previous, status }));
  }
  const appliedFilters = [filters.graph, filters.version, filters.from, filters.to].filter(Boolean).length;
  return <section className={styles.listing} id="listing" aria-labelledby="listing-heading" tabIndex={-1}>
    <header className={styles.heading}>
      <h1 id="listing-heading" tabIndex={-1}>Ejecuciones</h1>
      <button className="button" onClick={onRefresh}><span aria-hidden="true">↻</span> Actualizar</button>
    </header>
    <div className={styles.toolbar}>
      <div className={styles.statusFilters} role="group" aria-label="Estado de la ejecución">
        {statusOptions.map(({ value, label }) => <button type="button" key={value}
          aria-pressed={filters.status === value} onClick={() => filterByStatus(value)}>{label}</button>)}
      </div>
      <details className={styles.filterPanel}>
        <summary className={`button ${styles.filterToggle}`}>
          <span className={styles.filterIcon} aria-hidden="true" /> Filtros
          {appliedFilters > 0 && <small className={styles.filterCount}>{appliedFilters}</small>}
        </summary>
        <form className={styles.filterForm} onSubmit={submit} aria-label="Filtrar ejecuciones">
          <label>
            Grafo<input value={draft.graph} onChange={event => change("graph", event.target.value)} placeholder="Todos" maxLength={100} />
          </label>
          <label>
            Versión<input value={draft.version} onChange={event => change("version", event.target.value)} placeholder="Todas" maxLength={100} />
          </label>
          <label>
            Desde (UTC)<input type="date" value={draft.from} max={draft.to || undefined} onChange={event => change("from", event.target.value)} />
          </label>
          <label>
            Hasta (UTC)<input type="date" value={draft.to} min={draft.from || undefined} onChange={event => change("to", event.target.value)} />
          </label>
          <div className={styles.filterActions}>
            <button className="button button--primary" type="submit">Aplicar filtros</button>
            {Object.values(draft).some(Boolean) && <button className="button button--plain" type="button" onClick={() => {
              setDraft(emptyFilters); setFilters(emptyFilters); onRefresh();
            }}>Limpiar</button>}
          </div>
        </form>
      </details>
    </div>
    <ListingResults key={url + ":" + refresh} url={url} onOpen={onOpen} />
  </section>;
}
