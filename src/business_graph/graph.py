from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ._dependencies import DependencyIndex
from .fields import Data, Field, FieldKey, FieldRef, InvalidInput

type Handler = Callable[[NodeContext], Awaitable[NodeResult]]
type Guard = Callable[[Data], bool]

RETRY_ACTION = "retry"
REVIEW_ACTION = "review"


@dataclass(frozen=True, slots=True)
class NodeContext:
    session_id: str
    node_id: str
    actor_id: str
    inputs: Data
    instance_id: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class NodeResult:
    outputs: Data = field(default_factory=dict)


class RetryableNodeError(Exception):
    """Report a transient failure only when repeating this node is safe."""


@dataclass(frozen=True, slots=True)
class Node:
    id: str
    run: Handler
    inputs: tuple[FieldKey, ...] = ()
    action: str | None = None
    outputs: tuple[FieldKey, ...] = ()
    safe_to_recompute: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "inputs", tuple(self.inputs))
        object.__setattr__(self, "outputs", tuple(self.outputs))
        if self.action == RETRY_ACTION:
            raise ValueError(f"{RETRY_ACTION!r} is reserved for safe retries")


@dataclass(frozen=True, slots=True)
class Expansion:
    """At a named node, wait until each person in the roster completes a child graph."""

    roster: FieldRef
    graph_for: Callable[[str], Graph]

    def people(self, value: object) -> tuple[str, ...]:
        if not isinstance(value, tuple) or any(
            not isinstance(person, str) or not person.strip() for person in value
        ):
            raise InvalidInput("An insured roster must contain nonempty person identifiers")
        if len(set(value)) != len(value):
            raise InvalidInput("Duplicate person identifier in insured roster")
        return value


@dataclass(frozen=True, slots=True)
class Transition:
    source: str
    target: str
    guard: Guard | None = None
    reads: tuple[FieldKey, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "reads", tuple(self.reads))


@dataclass(frozen=True, slots=True, init=False)
class Graph:
    initial: str
    nodes: Mapping[str, Node]
    _outgoing: Mapping[str, tuple[Transition, ...]]
    fields: Mapping[str, Field]
    input_fields: frozenset[FieldRef]
    dependencies: DependencyIndex | None
    expansions: Mapping[str, Expansion]

    def __init__(
        self,
        *,
        initial: str,
        nodes: tuple[Node, ...],
        transitions: tuple[Transition, ...] = (),
        fields: tuple[Field, ...] = (),
        input_fields: tuple[FieldRef, ...] = (),
        expansions: Mapping[str, Expansion] | None = None,
    ) -> None:
        by_id = {}
        for node in nodes:
            if node.id in by_id:
                raise ValueError(f"Duplicate node: {node.id}")
            by_id[node.id] = node
        if initial not in by_id:
            raise ValueError(f"Unknown initial node: {initial}")
        outgoing = defaultdict(list)
        for transition in transitions:
            if transition.source not in by_id or transition.target not in by_id:
                raise ValueError(f"Unknown node in transition: {transition}")
            outgoing[transition.source].append(transition)

        catalog = {definition.key: definition for definition in fields}
        if len(catalog) != len(fields):
            raise ValueError("Duplicate field definition")
        inputs = frozenset(input_fields)
        groups = dict(expansions or {})
        for node_id, group in groups.items():
            if node_id not in by_id or by_id[node_id].action is not None:
                raise ValueError("An expansion needs a known automatic node")
            if group.roster not in inputs:
                raise ValueError("An expansion roster must be a declared input")
        outputs = {key for node in nodes for key in node.outputs}
        references = inputs | outputs | {key for node in nodes for key in node.inputs}
        references |= {key for edge in transitions for key in edge.reads}
        if catalog:
            for ref in references:
                if not isinstance(ref, FieldRef) or ref.key not in catalog:
                    raise ValueError(f"Undeclared field reference: {ref}")
            if inputs & outputs:
                raise ValueError("An input field cannot also be a derived output")
            if references - (inputs | outputs):
                raise ValueError("Every field read needs an input or a producer")
            if any(node.action == REVIEW_ACTION for node in nodes):
                raise ValueError(f"{REVIEW_ACTION!r} is reserved for reviewing invalidated nodes")
        elif input_fields or any(isinstance(ref, FieldRef) for ref in references):
            raise ValueError("Semantic references require field definitions")

        object.__setattr__(self, "initial", initial)
        object.__setattr__(self, "nodes", MappingProxyType(by_id))
        object.__setattr__(
            self, "_outgoing", MappingProxyType({key: tuple(edges) for key, edges in outgoing.items()})
        )
        object.__setattr__(self, "fields", MappingProxyType(catalog))
        object.__setattr__(self, "input_fields", inputs)
        object.__setattr__(self, "dependencies", DependencyIndex(nodes) if catalog else None)
        object.__setattr__(self, "expansions", MappingProxyType(groups))

    def outgoing(self, node_id: str) -> tuple[Transition, ...]:
        return self._outgoing.get(node_id, ())

    def validate_fields(self, values: Mapping[FieldRef, object]) -> Data:
        try:
            return MappingProxyType({
                ref: self.fields[ref.key].validate(value) for ref, value in values.items()
            })
        except (TypeError, ValueError, RecursionError) as error:
            raise InvalidInput("Invalid value for a declared field") from error

    def reachable_from(self, node_id: str) -> frozenset[str]:
        candidates = [node_id]
        seen = set()
        while candidates:
            current = candidates.pop()
            if current not in seen:
                seen.add(current)
                candidates.extend(edge.target for edge in self.outgoing(current))
        return frozenset(seen)


class GraphBuilder:
    """Collect definitions from decorators and build the same Graph model."""

    def __init__(self) -> None:
        self._nodes: list[Node] = []
        self._transitions: list[Transition] = []

    def node(
        self,
        node_id: str,
        *,
        inputs: tuple[FieldKey, ...] = (),
        action: str | None = None,
        outputs: tuple[FieldKey, ...] = (),
        safe_to_recompute: bool = False,
    ) -> Callable[[Handler], Handler]:
        def register(run: Handler) -> Handler:
            self._nodes.append(Node(node_id, run, inputs, action, outputs, safe_to_recompute))
            return run

        return register

    def transition(
        self, source: str, target: str, *, reads: tuple[FieldKey, ...] = ()
    ) -> Callable[[Guard], Guard]:
        def register(guard: Guard) -> Guard:
            self._transitions.append(Transition(source, target, guard, reads))
            return guard

        return register

    def build(
        self,
        *,
        initial: str,
        fields: tuple[Field, ...] = (),
        input_fields: tuple[FieldRef, ...] = (),
        expansions: Mapping[str, Expansion] | None = None,
    ) -> Graph:
        return Graph(
            initial=initial, nodes=tuple(self._nodes), transitions=tuple(self._transitions),
            fields=fields, input_fields=input_fields, expansions=expansions,
        )
