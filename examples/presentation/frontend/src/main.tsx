import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { chatExchange, exchange, fieldKey, pathKey, refKey } from "./contract";
import type { Action, Field, Json, View } from "./contract";
import { Inspector } from "./inspection";
import "./styles.css";

const STATUS: Record<string, string> = {
  WAITING: "Pendiente", COMPLETED: "Completado", FAILED: "Requiere revisión",
};
const printValue = (value: Json | undefined) =>
  value === undefined ? "" : Array.isArray(value) ? value.join(", ") :
    value === null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);

function inputValue(field: Field, text: string): Json {
  if (field.type === "text-list") return text.split(",").map(value => value.trim()).filter(Boolean);
  if (field.type === "number") return text.trim() === "" ? null : Number(text);
  return text;
}

function App() {
  const [view, setView] = useState<View>();
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [message, setMessage] = useState("");
  const [messages, setMessages] = useState<{ role: "Tú" | "Asistente"; text: string }[]>([]);
  useEffect(() => {
    let mounted = true;
    const url = new URL(window.location.href);
    const sessionId = url.searchParams.get("session");
    const request = sessionId
      ? exchange("/api/sessions/" + encodeURIComponent(sessionId), "GET")
      : exchange("/api/sessions", "POST");
    request.then(({ view }) => {
      if (!mounted) return;
      url.searchParams.set("session", view.sessionId);
      window.history.replaceState(null, "", url);
      setView(view);
    }).catch(() => {
      if (mounted) setNotice(sessionId ? "No se pudo reabrir la solicitud." : "No se pudo iniciar la sesión.");
    });
    return () => { mounted = false; };
  }, []);

  if (!view) return (
    <main>
      <h1>Solicitud de seguros</h1><p role="status">{notice || "Cargando la solicitud…"}</p>
      {notice && <a href="./">Iniciar otra solicitud</a>}
    </main>
  );
  const current = view;
  const fields = current.groups.flatMap(group => group.fields);
  const pending = fields.filter(field => field.editable && fieldKey(field) in drafts);
  const titleOf = (id: string[] | null) =>
    current.instances.find(instance => pathKey(instance.id) === pathKey(id))?.title ?? "";

  async function mutate(route: string, method: string, data: object) {
    setBusy(true);
    setNotice("");
    try {
      const result = await exchange("/api/sessions/" + current.sessionId + route, method, {
        ...data, expectedRevision: current.revision,
      });
      setView(result.view);
      if (result.conflict) {
        keepEditableDrafts(result.view);
        setNotice("La solicitud cambió. Revisa los datos y vuelve a enviarlos si corresponde.");
      } else {
        setDrafts({});
        setNotice(route === "/data" ? "Datos guardados." : "Acción aplicada.");
      }
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "No se pudo completar la operación.");
    } finally {
      setBusy(false);
    }
  }

  function keepEditableDrafts(next: View) {
    const editable = new Set(next.groups.flatMap(group => group.fields)
      .filter(field => field.editable).map(fieldKey));
    setDrafts(previous => Object.fromEntries(
      Object.entries(previous).filter(([key]) => editable.has(key)),
    ));
  }

  async function sendChat() {
    const input = message.trim();
    if (!input || busy) return;
    setBusy(true);
    setMessage("");
    setMessages(previous => [...previous, { role: "Tú", text: input }]);
    try {
      const result = await chatExchange(current.sessionId, input, current.revision);
      setView(result.view);
      keepEditableDrafts(result.view);
      setMessages(previous => [...previous, { role: "Asistente", text: result.text }]);
    } catch (error) {
      const text = error instanceof Error ? error.message : "No se pudo completar el turno.";
      setMessages(previous => [...previous, { role: "Asistente", text }]);
    } finally {
      setBusy(false);
    }
  }

  const act = (action: Action) => mutate("/actions", "POST", {
    instanceId: action.instanceId, name: action.name,
  });

  return (
    <main>
      <header className="page-head">
        <h1>Solicitud de seguros</h1>
        <span className="status">{STATUS[current.status]}</span>
      </header>
      <div className="workspace">
        <form aria-label="Datos de la solicitud" onSubmit={event => {
          event.preventDefault();
          if (!busy && pending.length) void mutate("/data", "PATCH", {
            changes: pending.map(field => ({
              ref: field.ref, value: inputValue(field, drafts[fieldKey(field)]),
            })),
          });
        }}>
          {current.groups.map(group => (
            <section className="panel" key={group.id} aria-label={group.title}>
              <h2>{group.title}</h2>
              {group.fields.map((field, index) => {
                const key = fieldKey(field);
                const instance = titleOf(field.instanceId);
                const label = instance ? field.label + " · " + instance : field.label;
                const id = group.id + "-field-" + index;
                const issues = field.instanceId === null ? current.issues.filter(issue => issue.field &&
                  refKey(issue.field) === refKey(field.ref)) : [];
                return <div key={key} className="field">
                  {field.editable ? <>
                    <label htmlFor={id}>{label}</label>
                    <input id={id} type={field.type === "text-list" ? "text" : field.type}
                      disabled={busy} value={drafts[key] ?? printValue(field.value)}
                      aria-required={field.required} aria-invalid={issues.length > 0}
                      aria-describedby={issues.length ? id + "-issues" : undefined}
                      onChange={event => setDrafts(previous => ({ ...previous, [key]: event.target.value }))} />
                  </> : <>
                    <span className="field-label">{label}</span>
                    <span>{field.value === null ? "Sin valor" : printValue(field.value) || "Pendiente"}</span>
                  </>}
                  {issues.length > 0 && <ul id={id + "-issues"} className="issues">
                    {issues.map(issue => <li key={pathKey(issue.instanceId) + issue.code}>
                      {titleOf(issue.instanceId)}. {issue.message}
                    </li>)}
                  </ul>}
                </div>;
              })}
            </section>
          ))}
          <button type="submit" disabled={busy || pending.length === 0}>Guardar datos</button>
          <p className="feedback" role="status" aria-label="Estado del envío">{notice}</p>
        </form>
        <aside aria-label="Estado y acciones">
          <h2>Estado y acciones</h2>
          {current.instances.map(instance => (
            <section className="instance" key={pathKey(instance.id)} aria-label={instance.title}>
              <div><h3>{instance.title}</h3><span>{STATUS[instance.status]}</span></div>
              {current.issues.filter(issue => !issue.field && pathKey(issue.instanceId) === pathKey(instance.id))
                .map(issue => <p className="issues" key={issue.code}>{issue.message}</p>)}
              {current.actions.filter(action => pathKey(action.instanceId) === pathKey(instance.id))
                .map(action => <button key={action.name} type="button" className="action"
                  disabled={busy || pending.length > 0} onClick={() => void act(action)}>
                  {action.label}
                </button>)}
            </section>
          ))}
        </aside>
      </div>
      <section className="panel chat" aria-labelledby="chat-title">
        <h2 id="chat-title">Chat de la solicitud</h2>
        <div role="log" aria-label="Conversación">
          {messages.map((entry, index) => <p key={index}><strong>{entry.role}</strong> {entry.text}</p>)}
        </div>
        <form onSubmit={event => { event.preventDefault(); void sendChat(); }}>
          <label htmlFor="chat-message">Mensaje</label>
          <div className="chat-controls">
            <input id="chat-message" value={message} maxLength={2000}
              onChange={event => setMessage(event.target.value)} disabled={busy} />
            <button type="submit" disabled={busy || !message.trim()}>Enviar mensaje</button>
          </div>
        </form>
      </section>
      {new URLSearchParams(location.search).get("inspect") === "1" && <Inspector session={current} />}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
