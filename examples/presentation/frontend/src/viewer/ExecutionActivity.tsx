import { useId, useRef, useState } from "react";
import type { RefObject } from "react";
import { ROOT, urlFor, useMore, useResource } from "./api";
import type { Activity, ActivityPage } from "./api";
import { Badge, Message, PageEnd, fieldLabel, label, time } from "./components";
import styles from "./ExecutionActivity.module.css";

type ActivityFilter = "all" | "attempts" | "committed";
type FollowRevision = (operation: string | null, revision: number) => void;

const filters = [["all", "Todo"], ["attempts", "Intentos"], ["committed", "Cambios guardados"]] as const;
const revisionText = (revision: number) => `r${revision}`;
const outcomeOf = (row: Activity) => row.type === "committed" ? "committed" : row.outcome;
const sourceOf = (row: Activity) => row.type === "attempt" ? "Intento" : "Evento";
const operationIcons: Record<string, readonly [string, string]> = {
  start: ["+", "flow"],
  session_created: ["+", "flow"],
  discover: ["⌕", "neutral"],
  provide_data: ["↘", "data"],
  field_provided: ["↘", "data"],
  field_updated: ["↘", "data"],
  perform_action: ["▷", "action"],
  action_executed: ["▷", "action"],
  node_completed: ["✓", "flow"],
  node_invalidated: ["↺", "flow"],
  transition_taken: ["→", "flow"],
};

function rowRevision(row: Activity) {
  const revision = row.type === "attempt" ? row.confirmedRevision : row.revision;
  if (revision !== null) return revisionText(revision);
  if (row.expectedRevision !== null && row.actualRevision !== null) {
    return `${revisionText(row.expectedRevision)} → ${revisionText(row.actualRevision)}`;
  }
  return "—";
}

function ActivityInspection({ id, row, heading, onClose, follow }: {
  id: string;
  row: Activity | undefined;
  heading: RefObject<HTMLHeadingElement | null>;
  onClose: () => void;
  follow: FollowRevision;
}) {
  const confirmed = row?.type === "attempt" ? row.confirmedRevision : null;
  const actual = row?.actualRevision ?? null;
  const confirmedOperation = row?.type === "attempt" ? row.operationId : null;
  return <section id={id} className={styles.inspector} aria-label="Detalle de actividad">
    <header className={styles.inspectorHeader}>
      <h3 tabIndex={-1} ref={heading}>Detalle de actividad</h3>
      {row && <button type="button" className={styles.close} aria-label="Cerrar detalle de actividad" onClick={onClose}>
        <span aria-hidden="true">×</span>
      </button>}
    </header>
    {row ? <>
      <div className={styles.inspectorTitle}>
        <span className={styles.secondary}>{sourceOf(row)}</span>
        <h4>{label(row.name)}</h4>
        <Badge value={outcomeOf(row)} />
      </div>
      <dl className={styles.attributes}>
        {row.actor && <div><dt>Actor</dt><dd>{row.actor}</dd></div>}
        <div><dt>Hora</dt><dd><time dateTime={row.timestamp}>{time.format(new Date(row.timestamp))}</time></dd></div>
        {row.operationId && <div className={styles.operationId}><dt>Operación</dt><dd><code>{row.operationId}</code></dd></div>}
        {row.expectedRevision !== null && <div><dt>Revisión esperada</dt><dd>{revisionText(row.expectedRevision)}</dd></div>}
        {actual !== null && <div><dt>Revisión encontrada</dt><dd>{revisionText(actual)}</dd></div>}
        {confirmed !== null && <div><dt>Revisión confirmada</dt><dd>{revisionText(confirmed)}</dd></div>}
        {row.revision !== null && <div><dt>Revisión</dt><dd>{revisionText(row.revision)}</dd></div>}
        {row.fields.length > 0 && <div><dt>Campos</dt><dd>{row.fields.map(fieldLabel).join(", ")}</dd></div>}
      </dl>
      {confirmed !== null && confirmedOperation && <button type="button" className={styles.action}
        onClick={() => follow(confirmedOperation, confirmed)}>Ver cambios guardados en {revisionText(confirmed)}</button>}
      {actual !== null && <button type="button" className={styles.action}
        onClick={() => follow(null, actual)}>Ver historial hasta {revisionText(actual)}</button>}
    </> : <p className={styles.empty}>Selecciona una operación de la cronología.</p>}
  </section>;
}

function ActivityRows({ url, onRefresh, linked, follow }: {
  url: string; onRefresh: () => void; linked: string | null; follow: FollowRevision;
}) {
  const initial = useResource<ActivityPage>(url);
  const more = useMore<Activity, ActivityPage>(url, initial.data);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const inspectorId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const activeRow = useRef<HTMLButtonElement | null>(null);
  const page = more.page;
  const selected = page?.items.find(row => row.id === selectedId);

  function inspect(rowId: string, trigger: HTMLButtonElement) {
    activeRow.current = trigger;
    setSelectedId(rowId);
    requestAnimationFrame(() => {
      heading.current?.focus({ preventScroll: true });
      if (window.matchMedia("(max-width: 760px)").matches) heading.current?.scrollIntoView({ block: "start" });
    });
  }

  if (initial.loading) return <Message kind="loading">Cargando actividad…</Message>;
  if (initial.error) return <Message kind="error">{initial.error}</Message>;

  return <>
    {page?.traceState === "unavailable" && <div className="notice" role="status">Las trazas no están disponibles. El historial confirmado sigue accesible.</div>}
    {page?.traceState === "disabled" && <div className="notice" role="status">El registro de intentos está desactivado.</div>}
    {page?.refreshRequired && <div className="notice" role="status">
      La fuente de actividad cambió. <button className="button button--plain" onClick={onRefresh}>Actualizar actividad</button>
    </div>}
    {page && page.items.length > 0 ? <div className={styles.workspace} data-inspecting={!!selected}>
      <section className={styles.timeline} aria-label="Cronología">
        <div className={styles.columns} aria-hidden="true">
          <span>Operación</span><span>Resultado</span><span>Revisión</span>
        </div>
        <ul className={styles.rows} role="list">{page.items.map(row => {
          const isLinked = linked !== null && linked === row.operationId && row.type === "committed";
          const rowId = `${inspectorId}-${row.id}`;
          const [icon, kind] = operationIcons[row.name] ?? ["·", "neutral"];
          return <li key={row.id} data-linked={isLinked}>
            <button type="button" className={styles.row} aria-pressed={selectedId === row.id}
              aria-controls={inspectorId} aria-label={`Inspeccionar ${sourceOf(row).toLowerCase()}: ${label(row.name)}`}
              aria-describedby={`${rowId}-meta ${rowId}-outcome ${rowId}-revision`}
              onClick={event => inspect(row.id, event.currentTarget)}>
              <span className={styles.operation}>
                <span className={styles.sourceIcon} data-kind={kind} title={sourceOf(row)} aria-hidden="true">{icon}</span>
                <span className={styles.description}>
                  <strong>{label(row.name)}</strong>
                  <span id={`${rowId}-meta`} className={styles.secondary}><time dateTime={row.timestamp}>
                    {time.format(new Date(row.timestamp))}
                  </time>{row.actor && <> · {row.actor}</>}</span>
                </span>
              </span>
              <span id={`${rowId}-outcome`}><Badge value={outcomeOf(row)} /></span>
              <span className={styles.revision} id={`${rowId}-revision`}>{rowRevision(row)}</span>
            </button>
          </li>;
        })}</ul>
        <PageEnd more={page.refreshRequired ? null : page.nextCursor} pending={more.pending} error={more.error} load={() => void more.load()} />
      </section>
      <ActivityInspection id={inspectorId} row={selected} heading={heading} follow={follow} onClose={() => {
        setSelectedId(null);
        activeRow.current?.focus();
      }} />
    </div> : <Message>No hay actividad para este filtro.</Message>}
  </>;
}

export function ActivityPanel({ id, revision, refreshSignal = 0 }: { id: string; revision: number; refreshSignal?: number }) {
  const [filter, setFilter] = useState<ActivityFilter>("all");
  const [linked, setLinked] = useState<{ operation: string | null; revision: number } | null>(null);
  const [refresh, setRefresh] = useState(0);
  const url = urlFor(`${ROOT}/${encodeURIComponent(id)}/activity`, {
    type: filter, revision: linked?.revision ?? revision, limit: 10,
  });
  return <section className={styles.panel} id="activity" tabIndex={-1} aria-label="Actividad reciente">
    <header className={styles.heading}>
      <h2>Actividad reciente</h2>
      <span className={styles.secondary}>Hasta la revisión <code>{linked?.revision ?? revision}</code></span>
    </header>
    <div className={styles.filters} role="group" aria-label="Tipo de actividad">
      {filters.map(([kind, text]) => <button key={kind} aria-pressed={kind === filter} onClick={() => {
        setLinked(null); setFilter(kind);
      }}>{text}</button>)}
    </div>
    {linked && <p className="notice" role="status">{linked.operation
      ? "Se resaltan los eventos asociados a la operación seleccionada."
      : `Historial hasta r${linked.revision}. La revisión encontrada no identifica una operación asociada.`} <button className="button button--plain" onClick={() => setLinked(null)}>Ver revisión actual</button></p>}
    <ActivityRows key={url + ":" + refresh + ":" + refreshSignal} url={url} linked={linked?.operation ?? null} follow={(operation, confirmedRevision) => {
      setLinked({ operation, revision: confirmedRevision }); setFilter("committed");
    }} onRefresh={() => setRefresh(value => value + 1)} />
  </section>;
}
