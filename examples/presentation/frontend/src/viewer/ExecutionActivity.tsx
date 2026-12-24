import { useState } from "react";
import { ROOT, urlFor, useMore, useResource } from "./api";
import type { Activity, ActivityPage } from "./api";
import { Badge, Message, PageEnd, fieldLabel, label, time } from "./components";

type ActivityFilter = "all" | "attempts" | "committed";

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
        return <li key={row.id} className={`activity-item activity-item--${row.type}${isLinked ? " linked-event" : ""}`}>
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

export function ActivityPanel({ id, revision, refreshSignal = 0 }: { id: string; revision: number; refreshSignal?: number }) {
  const [filter, setFilter] = useState<ActivityFilter>("all");
  const [linked, setLinked] = useState<{ operation: string | null; revision: number } | null>(null);
  const [refresh, setRefresh] = useState(0);
  const url = urlFor(`${ROOT}/${encodeURIComponent(id)}/activity`, { type: filter, revision: linked?.revision ?? revision });
  const options = [["all", "Todo"], ["attempts", "Intentos"], ["committed", "Cambios guardados"]] as const;
  return <section className="activity-panel" id="activity" tabIndex={-1} aria-label="Actividad reciente">
    <header className="activity-panel-heading">
      <h2>Actividad reciente</h2>
      <span className="muted">Hasta la revisión <span className="mono">{linked?.revision ?? revision}</span></span>
    </header>
    <div className="activity-toolbar">
      <div className="segmented" role="group" aria-label="Tipo de actividad">
        {options.map(([kind, text]) => <button key={kind} aria-pressed={kind === filter} onClick={() => {
          setLinked(null); setFilter(kind);
        }}>{text}</button>)}
      </div>
    </div>
    {linked && <p className="notice" role="status">{linked.operation
      ? "Se resaltan los eventos asociados a la operación seleccionada."
      : `Historial hasta r${linked.revision}. La revisión encontrada no identifica una operación asociada.`} <button className="button button--plain" onClick={() => setLinked(null)}>Ver revisión actual</button></p>}
    <ActivityRows key={url + ":" + refresh + ":" + refreshSignal} url={url} linked={linked?.operation ?? null} follow={(operation, confirmedRevision) => {
      setLinked({ operation, revision: confirmedRevision }); setFilter("committed");
    }} onRefresh={() => setRefresh(value => value + 1)} />
  </section>;
}
