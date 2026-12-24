import { useEffect, useRef, useState } from "react";
import type { MouseEvent } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter";
import "./viewer.css";
import { ExecutionDetail } from "./viewer/ExecutionDetail";
import { Listing } from "./viewer/ExecutionList";
import { executionLinkId, executionUrl, followSection, urlSelection } from "./viewer/navigation";

function Viewer() {
  const [selected, setSelected] = useState(urlSelection);
  const [listRefresh, setListRefresh] = useState(0);
  const [detailRefresh, setDetailRefresh] = useState(0);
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
      const link = document.getElementById(executionLinkId(previous));
      (link ?? document.getElementById("listing-heading"))?.focus();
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
  function refresh() {
    setListRefresh(value => value + 1);
    if (selected) setDetailRefresh(value => value + 1);
  }
  function goToListing(event: MouseEvent<HTMLAnchorElement>) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (selected) close();
    else document.getElementById("listing")?.scrollIntoView({ block: "start" });
  }

  return <div className={`viewer-shell${selected ? "" : " viewer-shell--tracking"}`}>
    <aside className="viewer-sidebar">
      <a className="brand" href="/viewer.html" onClick={goToListing}>
        <span className="brand-mark" aria-hidden="true">B</span><span>BAgentGraph</span>
      </a>
      <nav aria-label="Navegación principal">
        <a className="sidebar-link" href={selected ? "#listing" : "/viewer.html"} aria-current="page"
          onClick={selected ? followSection : goToListing}><span aria-hidden="true">▤</span>Ejecuciones</a>
      </nav>
    </aside>
    <div className="viewer-content">
      {selected && <header className="execution-toolbar">
        <nav className="execution-nav" aria-label="Secciones de ejecución">
          <a href="#listing" onClick={followSection}>Ejecuciones</a>
          <a href="#graph" onClick={followSection}>Grafo</a>
          <a href="#activity" onClick={followSection}>Actividad</a>
          <a href="#data" onClick={followSection}>Datos</a>
        </nav>
        <div className="execution-actions">
          <button className="button" aria-label="Actualizar ejecución" onClick={refresh}>
            <span aria-hidden="true">↻</span><span className="refresh-label">Actualizar</span>
          </button>
          <button className="button close-action" aria-label="Cerrar detalle de ejecución" title="Cerrar detalle de ejecución"
            onClick={close}><span aria-hidden="true">×</span></button>
        </div>
      </header>}
      <main className={`main-content${selected ? " has-execution" : ""}`}>
        {selected && <ExecutionDetail key={selected} id={selected} headingRef={headingRef} refresh={detailRefresh}
          onRetry={() => setDetailRefresh(value => value + 1)} />}
        <Listing selected={selected} onOpen={open}
          refresh={listRefresh} onRefresh={() => setListRefresh(value => value + 1)} />
      </main>
    </div>
  </div>;
}

createRoot(document.getElementById("root")!).render(<Viewer />);
