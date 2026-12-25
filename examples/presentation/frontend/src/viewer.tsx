import { useEffect, useRef, useState } from "react";
import type { MouseEvent } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter";
import "./viewer.css";
import "./viewer/execution-detail.css";
import { ExecutionDetail } from "./viewer/ExecutionDetail";
import { Listing } from "./viewer/ExecutionList";
import { GraphCatalog } from "./viewer/GraphCatalog";
import { executionLinkId, executionUrl, followSection, urlSelection } from "./viewer/navigation";

const brandMark = new URL("../../../../docs-site/src/assets/brand.svg", import.meta.url).href;
const showingGraphs = new URLSearchParams(window.location.search).get("view") === "graphs";

function Viewer() {
  const [selected, setSelected] = useState(() => showingGraphs ? null : urlSelection());
  const [listVisited, setListVisited] = useState(() => !selected);
  const [listRefresh, setListRefresh] = useState(0);
  const [detailRefresh, setDetailRefresh] = useState(0);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const previousSelection = useRef<string | null>(null);
  useEffect(() => {
    if (showingGraphs) return;
    const pop = () => {
      const id = urlSelection();
      if (!id) setListVisited(true);
      setSelected(id);
    };
    window.addEventListener("popstate", pop);
    return () => window.removeEventListener("popstate", pop);
  }, [showingGraphs]);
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
    window.history.pushState({ viewerFromListing: true }, "", executionUrl(id));
    setSelected(id);
  }
  function close() {
    if (!selected) return;
    if (window.history.state?.viewerFromListing) window.history.back();
    else {
      window.history.replaceState(null, "", executionUrl(null));
      setListVisited(true);
      setSelected(null);
    }
  }
  function refresh() {
    setDetailRefresh(value => value + 1);
  }
  function goToListing(event: MouseEvent<HTMLAnchorElement>) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (selected) close();
    else document.getElementById("listing")?.scrollIntoView({ block: "start" });
  }

  return <div className={`viewer-shell${showingGraphs ? " viewer-shell--graphs" : selected ? "" : " viewer-shell--tracking"}`}>
    <aside className="viewer-sidebar">
      <a className="brand" href="/viewer.html" onClick={showingGraphs ? undefined : goToListing}>
        <span className="brand-mark"><img src={brandMark} alt="" width="25" height="25" /></span><span>BAgentGraph</span>
      </a>
      <nav aria-label="Navegación principal">
        <a className="sidebar-link" href="/viewer.html"
          aria-current={showingGraphs ? undefined : "page"}
          onClick={showingGraphs ? undefined : goToListing}>
          <span className="viewer-icon viewer-icon--executions" aria-hidden="true" />Ejecuciones
        </a>
        <a className="sidebar-link" href="/viewer.html?view=graphs" aria-current={showingGraphs ? "page" : undefined}>
          <span className="viewer-icon viewer-icon--graph" aria-hidden="true" />Grafos
        </a>
      </nav>
    </aside>
    <div className="viewer-content">
      {selected && <header className="execution-toolbar">
        <button type="button" className="button execution-back" onClick={close}>
          <span aria-hidden="true">←</span> Volver<span className="back-label"> a ejecuciones</span>
        </button>
        <nav className="execution-nav" aria-label="Secciones de ejecución">
          <a href="#graph" onClick={followSection}>Grafo</a>
          <a href="#activity" onClick={followSection}>Actividad</a>
          <a href="#data" onClick={followSection}>Datos</a>
        </nav>
        <div className="execution-actions">
          <button className="button" aria-label="Actualizar ejecución" onClick={refresh}>
            <span aria-hidden="true">↻</span><span className="refresh-label">Actualizar</span>
          </button>
        </div>
      </header>}
      <main className="main-content">
        {selected && <ExecutionDetail key={selected} id={selected} headingRef={headingRef} refresh={detailRefresh}
          onRetry={() => setDetailRefresh(value => value + 1)} />}
        {showingGraphs ? <GraphCatalog /> : listVisited && <div hidden={!!selected}>
          <Listing onOpen={open} refresh={listRefresh} onRefresh={() => setListRefresh(value => value + 1)} />
        </div>}
      </main>
    </div>
  </div>;
}

if (showingGraphs) document.title = "Grafos · BAgentGraph";
createRoot(document.getElementById("root")!).render(<Viewer />);
