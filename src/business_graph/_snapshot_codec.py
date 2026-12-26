"""Encode and validate version-one execution snapshots and event records."""

from collections.abc import Mapping
from types import MappingProxyType

from ._engine import Snapshot, Status, WaitReason, _Decision, _Result
from ._events import NODE_FACT_TYPES, Event, Fact, _document
from .fields import Data, FieldKey, FieldRef, field_identity, freeze_data
from .graph import Graph
from .persistence import EventRecord, ExecutionRecord, GraphRef, InvalidExecutionRecord, JsonValue


def _json_value(value) -> JsonValue:
    if isinstance(value, Mapping):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    return value


def _data(data: Data) -> list:
    return [[field_identity(key), _json_value(value)] for key, value in data.items()]


def encode_snapshot(state: Snapshot, ref: GraphRef) -> ExecutionRecord:
    return ExecutionRecord(state.session_id, state.revision, ref, snapshot_payload(state))


def snapshot_payload(state: Snapshot) -> dict[str, JsonValue]:
    return {
        "node": state.node_id,
        "data": _data(state.data),
        "status": state.status.value,
        "wait": state.waiting_for.value if state.waiting_for is not None else None,
        "diagnostic": state.diagnostic,
        "results": {node: [_data(result.inputs), _data(result.outputs)] for node, result in state.results.items()},
        "decisions": {node: [_data(decision.inputs), decision.target] for node, decision in state.decisions.items()},
        "executed": sorted(state.executed),
        "retry_pending": sorted(state.retry_pending),
        "requested_inputs": [field_identity(key) for key in state.requested_inputs],
        "path": list(state.path),
        **({"node_facts": dict(state.node_facts)} if state.node_facts is not None else {}),
    }


def _object(value) -> dict:
    if type(value) is not dict:
        raise ValueError
    return value


def _array(value) -> list:
    if type(value) is not list:
        raise ValueError
    return value


def _ref(value) -> FieldKey:
    if type(value) is str:
        return value
    return FieldRef(**_object(value))


def _text(value) -> str:
    if type(value) is not str:
        raise ValueError
    return value


def validate_record(record: ExecutionRecord, execution_id: str) -> None:
    if (
        not isinstance(record, ExecutionRecord)
        or record.id != execution_id or not isinstance(record.graph, GraphRef)
        or type(record.revision) is not int or record.revision < 0
        or type(record.format_version) is not int or record.format_version != 1
    ):
        raise InvalidExecutionRecord("Unsupported or mismatched execution record")


def decode_snapshot(
    record: ExecutionRecord, graph: Graph, *, instance_id: tuple[str, ...] = (),
) -> Snapshot:
    fields = graph.input_fields | {key for node in graph.nodes.values() for key in node.outputs}

    def field(value) -> FieldKey:
        key = _ref(value)
        if (graph.dependencies is not None and key not in fields) or (
            graph.dependencies is None and type(key) is not str
        ):
            raise ValueError
        return key

    def data(value) -> Data:
        pairs = _array(value)
        decoded = {field(key): item for key, item in map(_array, pairs)}
        if len(decoded) != len(pairs):
            raise ValueError
        return freeze_data(decoded)

    def node(value) -> str:
        name = _text(value)
        if name not in graph.nodes:
            raise ValueError
        return name

    def decision(source: str, value) -> _Decision:
        inputs, target = _array(value)
        inputs = data(inputs)
        target = node(target)
        edges = graph.outgoing(source)
        if (
            graph.dependencies is None
            or target not in {edge.target for edge in edges}
            or inputs.keys() != {ref for edge in edges for ref in edge.reads}
        ):
            raise ValueError
        return _Decision(inputs, target)

    def result(source: str, value) -> _Result:
        inputs, outputs = map(data, _array(value))
        definition = graph.nodes[source]
        if (
            graph.dependencies is None or inputs.keys() != set(definition.inputs)
            or outputs.keys() != set(definition.outputs)
        ):
            raise ValueError
        return _Result(inputs, outputs)

    try:
        raw = _object(record.snapshot)
        status = Status(raw["status"])
        wait = WaitReason(raw["wait"]) if raw["wait"] is not None else None
        node_id = node(raw["node"])
        if (status is Status.WAITING) != (wait is not None) or (
            wait is WaitReason.CHILDREN and (not instance_id or node_id not in graph.expansions)
        ):
            raise ValueError
        facts = None
        if "node_facts" in raw:
            facts = {node(key): _text(kind) for key, kind in _object(raw["node_facts"]).items()}
            if not set(facts.values()) <= NODE_FACT_TYPES:
                raise ValueError
        return Snapshot(
            session_id=record.id,
            revision=record.revision,
            node_id=node_id,
            data=data(raw["data"]),
            status=status,
            waiting_for=wait,
            diagnostic=None if raw["diagnostic"] is None else _text(raw["diagnostic"]),
            results=MappingProxyType({
                node(key): result(key, pair) for key, pair in _object(raw["results"]).items()
            }),
            decisions=MappingProxyType({
                node(key): decision(key, pair) for key, pair in _object(raw["decisions"]).items()
            }),
            executed=frozenset(map(node, _array(raw["executed"]))),
            retry_pending=frozenset(map(node, _array(raw["retry_pending"]))),
            requested_inputs=tuple(map(field, _array(raw["requested_inputs"]))),
            path=tuple(map(node, _array(raw["path"]))),
            instance_id=instance_id,
            node_facts=None if facts is None else MappingProxyType(facts),
        )
    except (KeyError, TypeError, ValueError, RecursionError):
        raise InvalidExecutionRecord("Snapshot does not match the registered graph") from None


def encode_events(events: tuple[Event, ...]) -> tuple[EventRecord, ...]:
    return tuple(_document(event) for event in events)


def decode_event(record: EventRecord) -> Event:
    def optional(name: str) -> str | None:
        value = record[name]
        return _text(value) if value is not None else None

    try:
        revision, position = record["revision"], record["position"]
        if any(type(value) is not int or value < 0 for value in (revision, position)):
            raise ValueError
        operation_id = _text(record["operationId"]) if "operationId" in record else None
        return Event(revision, position, _text(record["timestamp"]), _text(record["actor"]), Fact(
            _text(record["type"]), tuple(map(_text, _array(record["instanceId"]))),
            optional("node"), optional("target"), _ref(record["field"]) if record["field"] is not None else None,
            optional("action"), optional("reason"),
        ), operation_id)
    except (KeyError, TypeError, ValueError):
        raise InvalidExecutionRecord("Stored event is invalid") from None
