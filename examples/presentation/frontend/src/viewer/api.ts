import { useEffect, useRef, useState } from "react";
import type { Json, Ref } from "../contract";

export type Execution = {
  id: string;
  graph: string;
  version: string;
  status: string;
  revision: number;
  lastActivity: string;
};
type FieldIdentity = Ref | string;
type GraphNode = {
  id: string;
  diagramId: string;
  initial?: boolean;
  state?: string;
  action?: string | null;
};
type Transition = { source: string; target: string; conditional: boolean };
export type Diagram = {
  nodes: GraphNode[];
  transitions: Transition[];
};
export type GraphDefinition = {
  graph: string;
  version: string;
  diagram: {
    initialNode: string;
    inputFields: FieldIdentity[];
    nodes: (GraphNode & { reads: FieldIdentity[]; writes: FieldIdentity[] })[];
    transitions: (Transition & { reads: FieldIdentity[] })[];
  };
};
export type Detail = Omit<Execution, "lastActivity"> & {
  currentNode: string;
  waitingFor: string | null;
  topologyState: "available" | "unavailable";
  diagram: (Diagram & { route?: string[] }) | null;
  fields: { ref: Ref; value: Json }[];
};
export type Activity = {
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
export type Page<T> = { items: T[]; nextCursor: string | null };
export type ActivityPage = Page<Activity> & {
  revision: number;
  traceState: "available" | "disabled" | "unavailable";
  refreshRequired: boolean;
};
export type Filters = { graph: string; version: string; status: string; from: string; to: string };
type RequestState<T> = { data?: T; error?: string; loading: boolean; dataRefresh?: number };
export const ROOT = "/api/viewer/executions";
export const GRAPHS = "/api/viewer/graphs";
export const emptyFilters: Filters = { graph: "", version: "", status: "", from: "", to: "" };

export function urlFor(path: string, values: Record<string, string | number | undefined> = {}) {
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
    if (response.status === 404) throw new Error("El visor o el recurso solicitado no está disponible.");
    if (response.status === 422) throw new Error("Revisa los filtros o actualiza la consulta.");
    throw new Error("No se pudo consultar el visor. Vuelve a intentarlo.");
  }
  return await response.json() as T;
}

export function useResource<T>(url: string, refresh = 0) {
  const [state, setState] = useState<RequestState<T>>({ loading: true });
  useEffect(() => {
    const request = new AbortController();
    setState(current => ({ ...current, loading: true, error: undefined }));
    void read<T>(url, request.signal).then(data => {
      if (!request.signal.aborted) setState({ data, loading: false, dataRefresh: refresh });
    }).catch(error => {
      if (!request.signal.aborted) setState({ error: error.message, loading: false });
    });
    return () => request.abort();
  }, [url, refresh]);
  return state;
}

export function useMore<T, P extends Page<T>>(url: string, page: P | undefined) {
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
