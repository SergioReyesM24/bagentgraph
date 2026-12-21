export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Ref = { key: string; entity: string; scope: string };
export type Field = {
  ref: Ref; instanceId: string[] | null; label: string; type: string;
  required: boolean; editable: boolean; value?: Json;
};
export type Action = { instanceId: string[]; name: string; label: string };
export type Issue = { instanceId: string[]; code: string; message: string; field?: Ref };
export type View = {
  schemaVersion: 1;
  sessionId: string;
  revision: number;
  status: string;
  instances: { id: string[]; title: string; status: string }[];
  groups: { id: string; title: string; fields: Field[] }[];
  actions: Action[];
  issues: Issue[];
};

export const refKey = ({ key, entity, scope }: Ref) => JSON.stringify([key, entity, scope]);
export const pathKey = (path: string[] | null) => JSON.stringify(path);
export const fieldKey = (field: Field) => JSON.stringify([field.instanceId, refKey(field.ref)]);

export async function exchange(path: string, method: string, body?: object): Promise<{
  view: View; conflict: boolean;
}> {
  const response = await fetch(path, {
    method,
    ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  const result = await response.json();
  if (response.status === 409 && result.view?.schemaVersion === 1) {
    return { view: result.view, conflict: true };
  }
  if (!response.ok || result.schemaVersion !== 1) {
    throw new Error(response.status === 422 ? "Revisa el formato de los datos." : "No se pudo completar la operación.");
  }
  return { view: result as View, conflict: false };
}

export async function chatExchange(sessionId: string, message: string, revision: number):
Promise<{ view: View; text: string }> {
  const response = await fetch("/api/sessions/" + sessionId + "/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, expectedRevision: revision }),
  });
  const result = await response.json();
  if (result.view?.schemaVersion !== 1) {
    throw new Error("No se pudo completar el turno de chat.");
  }
  if (response.status === 409) {
    return { view: result.view, text: "La solicitud cambió. Revisa los datos antes de volver a enviarlos." };
  }
  if (!response.ok) {
    return { view: result.view, text: "El chat no pudo terminar. La vista muestra los cambios guardados." };
  }
  return { view: result.view, text: result.reply };
}
