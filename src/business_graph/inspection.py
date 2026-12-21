"""Structural graph projection shared by JSON clients and the Mermaid exporter."""

import json
import re
from collections.abc import Mapping, Sequence

from ._engine import Snapshot, Status
from ._events import Event
from .fields import field_identity
from .graph import Graph

type InstancePath = tuple[str, ...]


def _id(*parts: object) -> str:
    return "g_" + json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode().hex()


def _instance(
    path: InstancePath, graph: Graph, state: Snapshot | None = None,
    facts: Mapping[str, str] | None = None,
) -> dict:
    nodes = []
    transitions = []
    for node in graph.nodes.values():
        entry = {
            "id": node.id, "diagramId": _id(path, node.id), "initial": node.id == graph.initial,
            "reads": [field_identity(ref) for ref in node.inputs],
            "writes": [field_identity(ref) for ref in node.outputs],
            "action": node.action, "safeToRecompute": node.safe_to_recompute,
        }
        if node.id in graph.expansions:
            entry["expansionRoster"] = field_identity(graph.expansions[node.id].roster)
        if state is not None:
            entry["state"] = _node_state(node.id, state, facts or {})
        nodes.append(entry)
        for transition in graph.outgoing(node.id):
            transitions.append({
                "source": _id(path, transition.source), "target": _id(path, transition.target),
                "conditional": transition.guard is not None,
                "reads": [field_identity(ref) for ref in transition.reads],
            })
    result = {
        "path": list(path), "diagramId": _id(path), "nodes": nodes, "transitions": transitions,
        "initialNode": graph.initial,
    }
    if state is not None:
        result.update(status=state.status.value, currentNode=state.node_id,
                      waitingFor=state.waiting_for.value if state.waiting_for else None)
    return result


def _node_state(node_id: str, state: Snapshot, facts: Mapping[str, str]) -> str:
    if node_id == state.node_id and state.status is not Status.COMPLETED:
        return "FAILED" if state.status is Status.FAILED else "CURRENT"
    if node_id in state.path:
        return "COMPLETED"
    last = facts.get(node_id)
    if last == "node_invalidated":
        return "INVALIDATED"
    return "INACTIVE" if last else "NOT_VISITED"


def describe_graph(graph: Graph) -> dict:
    """Describe possible paths without evaluating any handler or guard."""
    return {"schemaVersion": 1, "kind": "definition", "instances": [_instance((), graph)],
            "expansionLinks": []}


def inspect_session(
    session_id: str, revision: int, instances: Mapping[InstancePath, tuple[Graph, Snapshot]],
    history: Sequence[Event], *, definition: bool = False,
) -> dict:
    recent: dict[InstancePath, dict[str, str]] = {}
    if not definition:
        for event in history:
            fact = event.fact
            if fact.type == "instance_added":
                recent.pop(fact.instance, None)
            if fact.node is not None and fact.type in {
                "node_completed", "node_invalidated", "node_failed",
                "node_retry_pending", "validation_rejected",
            }:
                recent.setdefault(fact.instance, {})[fact.node] = fact.type

    return {
        "schemaVersion": 1, "kind": "definition" if definition else "runtime",
        "sessionId": session_id, "revision": revision,
        "instances": [
            _instance(path, graph, None if definition else state, recent.get(path))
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
