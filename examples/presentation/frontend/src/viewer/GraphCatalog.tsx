import { useRef, useState } from "react";
import { refKey } from "../contract";
import { GRAPHS, useResource } from "./api";
import type { GraphDefinition } from "./api";
import { fieldLabel, Message, nodeLabel } from "./components";
import { GraphPanel } from "./ExecutionGraph";
import { Disclosure } from "./Disclosure";
import { ViewerSelect } from "./ViewerSelect";
import styles from "./GraphCatalog.module.css";

type DefinitionDiagram = GraphDefinition["diagram"];
type DefinitionNode = DefinitionDiagram["nodes"][number];
type FieldIdentity = DefinitionDiagram["inputFields"][number];

const fieldName = (ref: FieldIdentity) => typeof ref === "string" ? ref : ref.key;
const fieldId = (ref: FieldIdentity) => typeof ref === "string" ? ref : refKey(ref);

const fieldDirections = {
  input: { arrow: "↘", label: "Lee" },
  output: { arrow: "↗", label: "Produce" },
};

type FieldDirection = keyof typeof fieldDirections;

function FieldArrow({ direction }: { direction: FieldDirection }) {
  return <span className={styles.fieldArrow} data-direction={direction} aria-hidden="true">
    {fieldDirections[direction].arrow}
  </span>;
}

function graphId({ graph, version }: GraphDefinition) {
  return JSON.stringify([graph, version]);
}

function GraphInputs({ fields }: { fields: FieldIdentity[] }) {
  if (!fields.length) return <p className={styles.empty}>No hay campos de entrada visibles.</p>;
  return <table className={`${styles.fields} ${styles.inputs}`}>
    <thead><tr><th scope="col">Campo</th><th scope="col">Entidad</th><th scope="col">Ámbito</th></tr></thead>
    <tbody>{fields.map(ref => <tr key={fieldId(ref)}>
      <th scope="row"><code>{fieldName(ref)}</code></th>
      <td>{typeof ref === "string" ? "—" : ref.entity}</td>
      <td>{typeof ref === "string" ? "—" : ref.scope}</td>
    </tr>)}</tbody>
  </table>;
}

function NodeFields({ node }: { node: DefinitionNode }) {
  const fields = [
    ...node.reads.map(ref => ({ ref, direction: "input" as const })),
    ...node.writes.map(ref => ({ ref, direction: "output" as const })),
  ];
  if (!fields.length) return <p className={styles.empty}>Sin lecturas ni salidas visibles.</p>;
  return <table className={styles.fields}>
    <thead><tr><th scope="col">Campo</th><th scope="col">Uso</th></tr></thead>
    <tbody>{fields.map(({ ref, direction }) => <tr key={JSON.stringify([direction, fieldId(ref)])}>
      <th scope="row"><code>{fieldName(ref)}</code>
        {typeof ref !== "string" && <span className={styles.fieldContext}>{ref.entity} · {ref.scope}</span>}
      </th>
      <td><span className={styles.fieldUsage}>
        <FieldArrow direction={direction} />{fieldDirections[direction].label}
      </span></td>
    </tr>)}</tbody>
  </table>;
}

function DefinitionNodeInspector({ diagram, node, onSelect }: {
  diagram: DefinitionDiagram;
  node: DefinitionNode;
  onSelect: (id: string) => void;
}) {
  const name = nodeLabel(node.id);
  const title = useRef<HTMLHeadingElement>(null);
  const nodeByDiagramId = new Map(diagram.nodes.map(item => [item.diagramId, item]));
  const outgoing = diagram.transitions.filter(edge => edge.source === node.diagramId);

  function followRoute(target: string) {
    onSelect(target);
    requestAnimationFrame(() => title.current?.focus());
  }

  return <section className={styles.inspector} id="node-inspector" tabIndex={-1}
    aria-label="Inspección del nodo seleccionado">
    <header className={styles.inspectorHeader} aria-live="polite">
      <p className={styles.inspectorLabel}>Nodo seleccionado</p>
      <h2 tabIndex={-1} ref={title}>{name}</h2>
      {(name !== node.id || node.initial) && <p className={styles.nodeMeta}>
        {name !== node.id && <code>{node.id}</code>}{node.initial && <span>Nodo inicial</span>}
      </p>}
      {node.action && <p className={styles.nodeMeta}>Acción requerida <code>{node.action}</code></p>}
    </header>
    <div className={styles.inspectorSections}>
      <Disclosure label="Campos del nodo">
        <section aria-label="Campos del nodo"><NodeFields node={node} /></section>
      </Disclosure>
      <Disclosure label="Rutas de salida">
        {outgoing.length ? <ul className={styles.routes} role="list">
          {outgoing.map((edge, index) => {
            const target = nodeByDiagramId.get(edge.target)!.id;
            return <li key={index}>
              <button type="button" className={styles.routeButton} aria-label={`Ir a ${nodeLabel(target)}`}
                onClick={() => followRoute(target)}>
                <strong title={target}>{nodeLabel(target)}</strong>
                <span aria-hidden="true">→</span>
              </button>
              {edge.conditional && <p className={styles.guard}>
                <span className={styles.condition}>Condicional</span>
                {edge.reads.length ? <span>Consulta {edge.reads.map((ref, fieldIndex) =>
                  <code key={fieldId(ref)} title={fieldLabel(ref)}>
                    {fieldIndex > 0 && ", "}{fieldName(ref)}
                  </code>)}</span> : "Sin campos de condición visibles"}
              </p>}
            </li>;
          })}
        </ul> : <p className={styles.empty}>Sin transiciones salientes</p>}
      </Disclosure>
    </div>
  </section>;
}

function Definition({ diagram }: { diagram: DefinitionDiagram }) {
  const [selectedId, setSelectedId] = useState(diagram.initialNode);
  const node = diagram.nodes.find(item => item.id === selectedId);
  return <div className={styles.workspace}>
    <div className={styles.overview}>
      <GraphPanel diagram={diagram} selectedNodeId={node?.id ?? null} onSelectNode={setSelectedId} />
      <Disclosure label={<><FieldArrow direction="input" />Campos de entrada del grafo</>}>
        <section aria-label="Campos de entrada del grafo"><GraphInputs fields={diagram.inputFields} /></section>
      </Disclosure>
    </div>
    {node && <DefinitionNodeInspector diagram={diagram} node={node} onSelect={setSelectedId} />}
  </div>;
}

export function GraphCatalog() {
  const [selectedId, setSelectedId] = useState("");
  const [refresh, setRefresh] = useState(0);
  const { data, loading, error } = useResource<{ items: GraphDefinition[] }>(GRAPHS, refresh);
  const graphs = data?.items ?? [];
  const selected = graphs.find(graph => graphId(graph) === selectedId) ?? graphs[0];

  return <section className={styles.catalog} aria-labelledby="graph-catalog-heading">
    <header className={styles.catalogHeader}>
      <h1 id="graph-catalog-heading">Grafos</h1>
      {selected && <div className={styles.graphChoice}>
        <ViewerSelect label="Definición" value={graphId(selected)} onChange={setSelectedId}
          options={graphs.map(graph => ({ value: graphId(graph), label: `${graph.graph} · v${graph.version}` }))} />
      </div>}
    </header>
    {loading && <Message kind="loading">Cargando grafos…</Message>}
    {error && <Message kind="error">{error}
      <button className="button" onClick={() => setRefresh(value => value + 1)}>Reintentar</button>
    </Message>}
    {data && !selected && <Message>No hay grafos disponibles.</Message>}
    {selected && <Definition key={graphId(selected)} diagram={selected.diagram} />}
  </section>;
}
