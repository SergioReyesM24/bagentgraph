"""Structural graph projection shared by JSON clients and the Mermaid exporter."""

import json
import re
from collections.abc import Iterable, Mapping, Sequence, Set

from ._engine import Snapshot, Status
from ._events import Event, update_node_facts
from .fields import FieldKey, FieldRef, field_identity
from .graph import Graph
from .persistence import ExecutionRecord

type InstancePath = tuple[str, ...]

_SCHEMA_VERSION = 1


def _id(*parts: object) -> str:
    return "g_" + json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode().hex()


def _field_identities(
    refs: Iterable[FieldKey], read_fields: Set[FieldRef] | None,
) -> list[str | dict[str, str]]:
    return [field_identity(ref) for ref in refs if read_fields is None or ref in read_fields]


def _instance(
    path: InstancePath, graph: Graph, state: Snapshot | None = None,
    facts: Mapping[str, str] | None = None, *, read_fields: Set[FieldRef] | None = None,
) -> dict:
    nodes = []
    transitions = []
    for node in graph.nodes.values():
        entry = {
            "id": node.id, "diagramId": _id(path, node.id), "initial": node.id == graph.initial,
            "reads": _field_identities(node.inputs, read_fields),
            "writes": _field_identities(node.outputs, read_fields),
            "action": node.action, "safeToRecompute": node.safe_to_recompute,
        }
        if node.id in graph.expansions:
            roster = graph.expansions[node.id].roster
            if read_fields is None or roster in read_fields:
                entry["expansionRoster"] = field_identity(roster)
        nodes.append(entry)
        for transition in graph.outgoing(node.id):
            transitions.append({
                "source": _id(path, transition.source), "target": _id(path, transition.target),
                "conditional": transition.guard is not None,
                "reads": _field_identities(transition.reads, read_fields),
            })
    result = {
        "path": list(path), "diagramId": _id(path), "nodes": nodes, "transitions": transitions,
        "initialNode": graph.initial,
    }
    if state is not None:
        _add_runtime(
            result, state.node_id, state.status.value, state.waiting_for.value if state.waiting_for else None,
            state.path, facts or {},
        )
    return result


def _add_runtime(
    diagram: dict, current: str, status: str, waiting_for: str | None,
    path: Sequence[str], facts: Mapping[str, str],
) -> None:
    completed = set(path)
    for node in diagram["nodes"]:
        node["state"] = _node_state(node["id"], current, status, completed, facts)
    route = list(path)
    if status != Status.COMPLETED:
        route.append(current)
    diagram.update(status=status, currentNode=current, waitingFor=waiting_for, route=route)


def _node_state(
    node_id: str, current: str, status: str, completed: Set[str], facts: Mapping[str, str],
) -> str:
    if node_id == current and status != Status.COMPLETED:
        return "FAILED" if status == Status.FAILED else "CURRENT"
    if node_id in completed:
        return "COMPLETED"
    last = facts.get(node_id)
    if last == "node_invalidated":
        return "INVALIDATED"
    return "INACTIVE" if last else "NOT_VISITED"


def describe_graph(graph: Graph, *, read_fields: Set[FieldRef] | None = None) -> dict:
    """Describe possible paths without evaluating any handler or guard."""
    instance = _instance((), graph, read_fields=read_fields)
    inputs = sorted(graph.input_fields, key=lambda ref: (ref.key, ref.entity, ref.scope))
    instance["inputFields"] = _field_identities(inputs, read_fields)
    return {"schemaVersion": _SCHEMA_VERSION, "kind": "definition", "instances": [instance],
            "expansionLinks": []}


def _published_instance(projection: dict | None) -> dict | None:
    if not isinstance(projection, dict) or projection.get("schemaVersion") != _SCHEMA_VERSION:
        return None
    instances = projection.get("instances")
    if not isinstance(instances, list) or not instances or not isinstance(instances[0], dict):
        return None
    return instances[0]


def published_field_identities(projection: dict | None) -> list:
    """Return the declarative field identities available for a published version."""
    instance = _published_instance(projection)
    if instance is None:
        return []
    nodes = instance.get("nodes", [])
    return [
        *instance.get("inputFields", []),
        *(ref for node in nodes for ref in node.get("reads", [])),
        *(ref for node in nodes for ref in node.get("writes", [])),
        *(node["expansionRoster"] for node in nodes if "expansionRoster" in node),
        *(ref for edge in instance.get("transitions", []) for ref in edge.get("reads", [])),
    ]


def published_diagram(
    projection: dict | None, *, read_fields: Set[FieldRef],
    execution: ExecutionRecord | None = None, facts: Mapping[str, str] | None = None,
) -> dict | None:
    """Render a stored projection using its field identities and optional committed state."""
    source = _published_instance(projection)
    if source is None:
        return None
    allowed = [field_identity(ref) for ref in read_fields]
    nodes = []
    for node in source.get("nodes", []):
        visible = {**node, "reads": [ref for ref in node.get("reads", []) if ref in allowed],
                   "writes": [ref for ref in node.get("writes", []) if ref in allowed]}
        if visible.get("expansionRoster") not in allowed:
            visible.pop("expansionRoster", None)
        nodes.append(visible)
    diagram = {
        **source, "nodes": nodes,
        "inputFields": [ref for ref in source.get("inputFields", []) if ref in allowed],
        "transitions": [
            {**edge, "reads": [ref for ref in edge.get("reads", []) if ref in allowed]}
            for edge in source.get("transitions", [])
        ],
    }
    if execution is not None:
        raw = execution.snapshot
        _add_runtime(diagram, raw["node"], raw["status"], raw["wait"], raw["path"], facts or {})
    return diagram


def inspect_session(
    session_id: str, revision: int, instances: Mapping[InstancePath, tuple[Graph, Snapshot]],
    history: Sequence[Event], *, definition: bool = False, read_fields: Set[FieldRef] | None = None,
) -> dict:
    recent: dict[InstancePath, dict[str, str]] = {}
    if not definition:
        update_node_facts(recent, history)

    return {
        "schemaVersion": _SCHEMA_VERSION, "kind": "definition" if definition else "runtime",
        "sessionId": session_id, "revision": revision,
        "instances": [
            _instance(
                path, graph, None if definition else state,
                state.node_facts if state.node_facts is not None else recent.get(path), read_fields=read_fields,
            )
            for path, (graph, state) in instances.items()
        ],
        "expansionLinks": [
            {"source": _id(path[:-2], path[-2]), "target": _id(path, graph.initial)}
            for path, (graph, _) in instances.items() if len(path) >= 3
        ],
    }


# Mermaid decimal entities keep all user-supplied label text inside one quoted token.
_UNSAFE_LABEL = re.compile(r'[^\w .:/-]', re.UNICODE)


def _label(text: str) -> str:
    return _UNSAFE_LABEL.sub(lambda char: f"#{ord(char[0])};", text)


def to_mermaid(projection: Mapping) -> str:
    """Render the already-projected nodes and edges without inspecting the graph again."""
    lines = ["flowchart TD"]
    for instance in projection["instances"]:
        path = instance["path"]
        if path:
            lines.append(f'  subgraph {instance["diagramId"]}["{_label(" / ".join(path))}"]')
        for node in instance["nodes"]:
            label = node["id"] + (" (" + node["state"] + ")" if "state" in node else "")
            lines.append(f'    {node["diagramId"]}["{_label(label)}"]')
        for edge in instance["transitions"]:
            arrow = "-.->" if edge["conditional"] else "-->"
            lines.append(f'    {edge["source"]} {arrow} {edge["target"]}')
        if path:
            lines.append("  end")
    for link in projection["expansionLinks"]:
        lines.append(f'  {link["source"]} -.-> {link["target"]}')
    return "\n".join(lines) + "\n"
