from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from graphlib import CycleError, TopologicalSorter
from types import MappingProxyType
from typing import TYPE_CHECKING

from .fields import FieldKey

if TYPE_CHECKING:
    from .graph import Node


class DependencyIndex:
    def __init__(self, nodes: Iterable[Node]) -> None:
        consumers = defaultdict(set)
        producers = {}
        outputs = {}
        inputs = {}
        for node in nodes:
            outputs[node.id] = node.outputs
            inputs[node.id] = node.inputs
            for key in node.inputs:
                consumers[key].add(node.id)
            for key in node.outputs:
                if key in producers:
                    raise ValueError(f"Multiple producers for {key}")
                producers[key] = node.id

        dependencies = {
            node_id: {
                producers[key] for key in reads if key in producers
            }
            for node_id, reads in inputs.items()
        }
        try:
            TopologicalSorter(dependencies).prepare()
        except CycleError as error:
            raise ValueError("Cyclic field dependencies") from error

        self._consumers = MappingProxyType(
            {key: frozenset(readers) for key, readers in consumers.items()}
        )
        self._outputs = MappingProxyType(outputs)

    def affected_nodes(self, changed: Iterable[FieldKey]) -> frozenset[str]:
        pending = list(changed)
        seen = set(pending)
        affected = set()
        while pending:
            key = pending.pop()
            for node_id in self._consumers.get(key, ()):
                if node_id not in affected:
                    affected.add(node_id)
                    for output in self._outputs[node_id]:
                        if output not in seen:
                            seen.add(output)
                            pending.append(output)
        return frozenset(affected)
