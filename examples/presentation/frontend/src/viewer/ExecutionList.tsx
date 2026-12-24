import { useState } from "react";
import type { FormEvent } from "react";
import { ROOT, emptyFilters, urlFor, useMore, useResource } from "./api";
import type { Execution, Filters, Page } from "./api";
import { Badge, Message, PageEnd, time } from "./components";
import { executionLinkId, executionUrl } from "./navigation";
import "./execution-list.css";

function ListingResults({ url, selected, onOpen }: { url: string; selected: string | null; onOpen: (id: string) => void }) {
  const [retry, setRetry] = useState(0);
  const initial = useResource<Page<Execution>>(url, retry);
  const more = useMore<Execution, Page<Execution>>(url, initial.data);
  if (initial.loading) return <div className="execution-list-state">
    <Message kind="loading">Cargando ejecuciones…</Message>
  </div>;
  if (initial.error) return <div className="execution-list-state">
    <Message kind="error">
      <span>{initial.error}</span>
      <button className="button" onClick={() => setRetry(value => value + 1)}>Reintentar</button>
    </Message>
  </div>;
  const items = more.page?.items ?? [];
  if (!items.length) return <div className="execution-list-state"><Message>No hay ejecuciones para estos filtros.</Message></div>;
  return <section className="surface execution-list-results" aria-label="Listado">
    <div className="execution-list-table-scroll table-scroll"><table>
      <thead><tr>
        <th scope="col">Ejecución</th><th scope="col">Grafo</th><th scope="col">Estado</th>
        <th scope="col">Revisión</th><th scope="col">Última actividad</th>
      </tr></thead>
      <tbody>{items.map(row => <tr key={row.id} className={selected === row.id ? "is-selected" : undefined}>
        <td><a className="run-link" id={executionLinkId(row.id)} title={row.id} aria-current={selected === row.id ? "true" : undefined} href={executionUrl(row.id)} onClick={event => {
          if (!event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
            event.preventDefault();
            onOpen(row.id);
          }
        }}>{row.id}<span aria-hidden="true">↗</span></a></td>
        <td><strong title={row.graph}>{row.graph}</strong><span className="version">v{row.version}</span></td>
        <td><Badge value={row.status} /></td>
        <td><span className="mono">r{row.revision}</span></td>
        <td className="muted"><time dateTime={row.lastActivity}>{time.format(new Date(row.lastActivity))}</time></td>
      </tr>)}</tbody>
    </table></div>
    <PageEnd more={more.page?.nextCursor} pending={more.pending} error={more.error} load={() => void more.load()} />
  </section>;
}

export function Listing({ selected, onOpen, refresh, onRefresh }: {
  selected: string | null; onOpen: (id: string) => void;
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
  };
  const Heading = selected ? "h2" : "h1";
  return <section className="listing-pane" id="listing" aria-labelledby="listing-heading" tabIndex={-1}>
    <header className="execution-list-heading">
      <Heading id="listing-heading" tabIndex={-1}>Ejecuciones</Heading>
      {!selected && <button className="button" onClick={onRefresh}><span aria-hidden="true">↻</span> Actualizar</button>}
    </header>
    <form className="execution-list-filters" onSubmit={submit} aria-label="Filtrar ejecuciones">
      <label>
        Grafo<input value={draft.graph} onChange={event => change("graph", event.target.value)} placeholder="Todos" maxLength={100} />
      </label>
      <label>
        Versión<input value={draft.version} onChange={event => change("version", event.target.value)} placeholder="Todas" maxLength={100} />
      </label>
      <label>
        Estado<select value={draft.status} onChange={event => change("status", event.target.value)}>
          <option value="">Todos</option>
          <option value="WAITING">Pendiente</option>
          <option value="COMPLETED">Completada</option>
          <option value="FAILED">Fallida</option>
        </select>
      </label>
      <label>
        Desde (UTC)<input type="date" value={draft.from} max={draft.to || undefined} onChange={event => change("from", event.target.value)} />
      </label>
      <label>
        Hasta (UTC)<input type="date" value={draft.to} min={draft.from || undefined} onChange={event => change("to", event.target.value)} />
      </label>
      <div className="execution-list-filter-actions">
        <button className="button button--primary" type="submit">Aplicar filtros</button>
        {Object.values(draft).some(Boolean) && <button className="button button--plain" type="button" onClick={() => {
          setDraft(emptyFilters); setFilters(emptyFilters); onRefresh();
        }}>Limpiar</button>}
      </div>
    </form>
    <ListingResults key={url + ":" + refresh} url={url} selected={selected} onOpen={onOpen} />
  </section>;
}
