import type { ReactNode } from "react";
import type { Ref } from "../contract";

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
export const label = (name: string) => descriptions[name] ?? name;
export const time = new Intl.DateTimeFormat("es", {
  day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit",
});
export const fieldLabel = (ref: Ref | string) =>
  typeof ref === "string" ? ref : [ref.key, ref.entity, ref.scope].join(" · ");
export const nodeLabel = (id: string) => id.replace(/[_-]+/g, " ").trim() || id;

export function Badge({ value }: { value: string }) {
  const tone = ({
    COMPLETED: "positive", committed: "positive", WAITING: "attention", conflict: "attention",
    FAILED: "negative", rejected: "negative", error: "negative", uncertain: "attention", CURRENT: "info",
  } as Record<string, string>)[value] ?? "neutral";
  return <span className={`badge badge--${tone}`}><i aria-hidden="true" />{label(value)}</span>;
}

export function Message({ kind = "empty", children }: { kind?: "error" | "loading" | "empty"; children: ReactNode }) {
  return <div className={`message message--${kind}`} role={kind === "error" ? "alert" : "status"}>{children}</div>;
}

export function PageEnd({ more, pending, error, load }: {
  more?: string | null; pending: boolean; error?: string; load: () => void;
}) {
  if (!more && !error) return null;
  return <div className="page-end">
    {error && <span role="alert">{error}</span>}
    {more && <button className="button" disabled={pending} onClick={load}>{pending ? "Cargando…" : "Cargar más"}</button>}
  </div>;
}
