from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType

from ._events import Event, Recorder
from .fields import Data, FieldKey, changed_fields, freeze_data
from .graph import (
    RETRY_ACTION,
    REVIEW_ACTION,
    Graph,
    InvalidInput,
    Node,
    NodeContext,
    RetryableNodeError,
)


class Status(StrEnum):
    WAITING = "WAITING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class WaitReason(StrEnum):
    DATA = "DATA"
    ACTION = "ACTION"
    RETRY = "RETRY"
    REVIEW = "REVIEW"
    CHILDREN = "CHILDREN"


class ActionUnavailable(Exception):
    """The requested action is unavailable to this actor in the current state."""


@dataclass(frozen=True, slots=True)
class _Result:
    inputs: Data
    outputs: Data


@dataclass(frozen=True, slots=True)
class _Decision:
    inputs: Data
    target: str


@dataclass(frozen=True, slots=True)
class Snapshot:
    session_id: str
    revision: int
    node_id: str
    data: Data
    status: Status = Status.WAITING
    waiting_for: WaitReason | None = None
    diagnostic: str | None = None
    results: Mapping[str, _Result] = field(default_factory=lambda: MappingProxyType({}))
    decisions: Mapping[str, _Decision] = field(default_factory=lambda: MappingProxyType({}))
    executed: frozenset[str] = frozenset()
    retry_pending: frozenset[str] = frozenset()
    requested_inputs: tuple[FieldKey, ...] = ()
    path: tuple[str, ...] = ()
    instance_id: tuple[str, ...] = ()
    history: tuple[Event, ...] = ()
    node_facts: Mapping[str, str] | None = None


_MAX_STEPS = 64


def missing_inputs(node: Node, data: Data) -> tuple[FieldKey, ...]:
    return tuple(name for name in node.inputs if name not in data)


def available_actions(
    graph: Graph, state: Snapshot, grants: frozenset[str]
) -> tuple[str, ...]:
    if state.status is not Status.WAITING:
        return ()
    action = graph.nodes[state.node_id].action
    if state.waiting_for is WaitReason.ACTION and action is not None and action in grants:
        return (action,)
    if state.waiting_for is WaitReason.REVIEW and REVIEW_ACTION in grants:
        return (REVIEW_ACTION,)
    if state.waiting_for is WaitReason.RETRY and RETRY_ACTION in grants:
        if action is None or action in grants:
            return (RETRY_ACTION,)
    return ()


def revise(graph: Graph, state: Snapshot, updates: Data, events: Recorder) -> Snapshot:
    """Rebuild the reachable projection from inputs and up-to-date cached results."""
    current_inputs = {key: value for key, value in state.data.items() if key in graph.input_fields}
    changes = changed_fields(current_inputs, updates)
    if not changes:
        return state
    invalidated = graph.dependencies.affected_nodes(changes)
    for node in state.results:
        if node in invalidated:
            events.add("node_invalidated", state.instance_id, node=node, reason="input_changed")
    return rewind(graph, state, freeze_data({**current_inputs, **updates}), invalidated)


def rewind(
    graph: Graph, state: Snapshot, inputs: Data, invalidated: frozenset[str] = frozenset(),
) -> Snapshot:
    return replace(
        state, node_id=graph.initial, data=inputs,
        results=MappingProxyType({
            node: result for node, result in state.results.items() if node not in invalidated
        }),
        waiting_for=None, diagnostic=None, requested_inputs=(), path=(),
    )


def _project(data: Data, keys: tuple[FieldKey, ...]) -> Data:
    return freeze_data({key: data[key] for key in keys})


def _next_node(
    graph: Graph, node_id: str, data: Data, decisions: dict[str, _Decision],
) -> str | None:
    outgoing = graph.outgoing(node_id)
    if not outgoing:
        return None
    if graph.dependencies is not None:
        keys = tuple(dict.fromkeys(key for edge in outgoing for key in edge.reads))
        inputs = _project(data, keys)
        cached = decisions.get(node_id)
        if cached is not None and not changed_fields(cached.inputs, inputs):
            return cached.target
        eligible = [
            edge for edge in outgoing if edge.guard is None or edge.guard(_project(data, edge.reads))
        ]
    else:
        eligible = [edge for edge in outgoing if edge.guard is None or edge.guard(data)]
    if len(eligible) != 1:
        raise _FlowError("ambiguous_transition" if eligible else "no_eligible_transition")
    target = eligible[0].target
    if graph.dependencies is not None:
        decisions[node_id] = _Decision(inputs, target)
    return target


class _FlowError(Exception):
    pass


async def advance(
    graph: Graph, state: Snapshot, actor_id: str, events: Recorder, *,
    authorized_action: str | None = None,
    action_node: str | None = None, ready_expansions: frozenset[str] = frozenset(),
) -> Snapshot:
    """Run only on private state. The caller publishes the returned snapshot."""
    semantic = graph.dependencies is not None
    if authorized_action is not None and action_node is None:
        action_node = state.node_id
    results = dict(state.results)
    decisions = dict(state.decisions)
    executed = set(state.executed)
    retry_pending = set(state.retry_pending)
    path = list(state.path)
    data = state.data
    node_id = state.node_id

    def stop(
        status: Status, waiting: WaitReason | None = None, diagnostic: str | None = None,
        requested_inputs: tuple[FieldKey, ...] = (),
    ) -> Snapshot:
        if semantic:
            # Discard caches from abandoned branches, while preserving downstream
            # caches behind a temporary wait. Only visited results are in data.
            keep = set(path) | graph.reachable_from(node_id)
            for abandoned in sorted(results.keys() - keep):
                events.add("node_invalidated", state.instance_id, node=abandoned, reason="route_changed")
            valid_results = MappingProxyType({key: value for key, value in results.items() if key in keep})
            valid_decisions = MappingProxyType({
                key: value for key, value in decisions.items() if key in keep
            })
        else:
            valid_results, valid_decisions = state.results, state.decisions
        if status is Status.FAILED:
            events.add("node_failed", state.instance_id, node=node_id, reason=diagnostic)
        return replace(
            state, node_id=node_id, data=data, status=status, waiting_for=waiting,
            diagnostic=diagnostic, results=valid_results, decisions=valid_decisions,
            executed=frozenset(executed), retry_pending=frozenset(retry_pending),
            requested_inputs=requested_inputs, path=tuple(path),
        )

    for _ in range(_MAX_STEPS):
        await asyncio.sleep(0)
        node = graph.nodes[node_id]
        missing = missing_inputs(node, data)
        expansion = graph.expansions.get(node_id)
        if expansion is not None and expansion.roster not in data:
            missing = tuple(dict.fromkeys((*missing, expansion.roster)))
        if missing:
            if semantic and any(key not in graph.input_fields for key in missing):
                return stop(Status.FAILED, diagnostic="missing_derived_input")
            return stop(Status.WAITING, WaitReason.DATA, requested_inputs=missing)
        if expansion is not None and node_id not in ready_expansions:
            return stop(Status.WAITING, WaitReason.CHILDREN)

        inputs = _project(data, node.inputs)
        cached = results.get(node_id)
        reused = cached is not None and not changed_fields(cached.inputs, inputs)
        if reused:
            outputs = cached.outputs
        else:
            if results.pop(node_id, None) is not None:
                events.add("node_invalidated", state.instance_id, node=node_id, reason="input_changed")
            if authorized_action is None or node_id != action_node:
                if node_id in retry_pending:
                    return stop(Status.WAITING, WaitReason.RETRY, "transient_node_error")
                if node.action is not None:
                    return stop(Status.WAITING, WaitReason.ACTION)
                if semantic and node_id in executed and not node.safe_to_recompute:
                    return stop(Status.WAITING, WaitReason.REVIEW)

            if semantic:
                executed.add(node_id)
            context = NodeContext(state.session_id, node_id, actor_id, inputs, state.instance_id)
            try:
                result = await node.run(context)
            except InvalidInput:
                if not semantic:
                    raise
                events.add("validation_rejected", state.instance_id, node=node_id, reason="business_input")
                editable = tuple(key for key in node.inputs if key in graph.input_fields)
                if not editable:
                    return stop(Status.FAILED, diagnostic="business_validation_failed")
                return stop(Status.WAITING, WaitReason.DATA, "invalid_business_input", editable)
            except RetryableNodeError:
                events.add("node_retry_pending", state.instance_id, node=node_id, reason="transient_error")
                if semantic:
                    retry_pending.add(node_id)
                return stop(Status.WAITING, WaitReason.RETRY, "transient_node_error")
            except Exception:
                return stop(Status.FAILED, diagnostic="node_execution_failed")

            try:
                if semantic:
                    if result.outputs.keys() != set(node.outputs):
                        raise InvalidInput("Node outputs differ from its declaration")
                    outputs = graph.validate_fields(result.outputs)
                else:
                    if any(not isinstance(key, str) for key in result.outputs):
                        raise InvalidInput("Legacy nodes must use string output keys")
                    outputs = freeze_data(result.outputs)
            except Exception:
                return stop(Status.FAILED, diagnostic="invalid_node_result_or_guard")

            if node_id == action_node and authorized_action is not None:
                events.add("action_executed", state.instance_id, node=node_id, action=authorized_action)
            events.add("node_completed", state.instance_id, node=node_id)
            if semantic:
                retry_pending.discard(node_id)
                results[node_id] = _Result(inputs, outputs)

        # Authorization applies to this invocation only, even when an edge loops back.
        if node_id == action_node:
            authorized_action = None
        try:
            next_data = freeze_data({**data, **outputs})
            if semantic:
                guard_missing = tuple(dict.fromkeys(
                    key for edge in graph.outgoing(node_id) for key in edge.reads
                    if key not in next_data
                ))
                if guard_missing:
                    if any(key not in graph.input_fields for key in guard_missing):
                        return stop(Status.FAILED, diagnostic="missing_derived_guard_input")
                    data = next_data
                    return stop(Status.WAITING, WaitReason.DATA, requested_inputs=guard_missing)
            previous_decision = decisions.get(node_id)
            target = _next_node(graph, node_id, next_data, decisions)
        except _FlowError as error:
            return stop(Status.FAILED, diagnostic=str(error))
        except Exception:
            return stop(Status.FAILED, diagnostic="invalid_node_result_or_guard")

        path.append(node_id)
        data = next_data
        if target is None:
            return stop(Status.COMPLETED)
        if not reused or previous_decision is None or previous_decision.target != target:
            events.add("transition_taken", state.instance_id, node=node_id, target=target)
        node_id = target

    return stop(Status.FAILED, diagnostic="automatic_step_limit")
