import asyncio
import json

import pytest

from business_graph import (
    ActionUnavailable, Actor, Field, FieldRef, Graph, MemorySessionStore, Node, NodeResult, Session,
)
from business_graph.presentation import FieldPresentation, Presentation, present
from examples.combined_insurance import BIRTH_DATE, QUOTE, ROSTER
from examples.presentation.demo import ACTOR, CONFIG, start_demo


def all_fields(view):
    return [field for group in view["groups"] for field in group["fields"]]


def test_projection_groups_a_shared_field_and_preserves_local_quotes_and_actions():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        original = await session.observe(actor=ACTOR)
        current = await session.provide_data(
            actor=ACTOR, values={BIRTH_DATE: "1985-05-01"}, expected_revision=original.revision
        )
        projected = present(current, CONFIG)
        assert projected == json.loads(json.dumps(projected, allow_nan=False))
        fields = all_fields(projected)
        date_fields = [item for item in fields if item["ref"]["key"] == BIRTH_DATE.key]
        assert len(date_fields) == 1 and date_fields[0]["instanceId"] is None
        quotes = [item for item in fields if item["ref"]["key"] == QUOTE.key]
        assert {(tuple(item["instanceId"]), item["value"]) for item in quotes} == {
            (("home",), 240), (("life",), 100),
        }
        assert {tuple(item["instanceId"]) for item in projected["actions"]} == {("home",), ("life",)}
        assert "node_id" not in json.dumps(projected)

    asyncio.run(scenario())


def test_projection_distinguishes_null_from_missing_and_omits_write_only_values():
    async def scenario():
        ref = FieldRef("detail", "Ana", "policy")

        async def submit(context):
            return NodeResult()

        graph = Graph(
            initial="submit", fields=(Field(ref.key, lambda value: value),), input_fields=(ref,),
            nodes=(Node("submit", submit, (ref,), action="submit"),),
        )
        write_only = Actor("writer", write_fields={ref})
        reader = Actor("reader", read_fields={ref})
        session = await Session.start(graph, actor=write_only, store=MemorySessionStore())
        config = Presentation(fields={ref.key: FieldPresentation("Detalle")})
        initial, = all_fields(present(await session.observe(actor=write_only), config))
        assert initial["required"] and "value" not in initial
        stored = await session.provide_data(actor=write_only, values={ref: None}, expected_revision=0)
        writer_field, = all_fields(present(stored, config))
        assert writer_field["editable"] and "value" not in writer_field
        reader_field, = all_fields(present(await session.observe(actor=reader), config))
        assert not reader_field["editable"] and reader_field["value"] is None
        with pytest.raises(ActionUnavailable):
            await session.provide_data(actor=reader, values={ref: "x"}, expected_revision=stored.revision)
        anonymous = present(await session.observe(actor=Actor("anonymous")), config)
        assert all_fields(anonymous) == [] and anonymous["actions"] == []

    asyncio.run(scenario())


def test_removed_instance_has_no_visibility_in_the_new_projection():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        initial = await session.observe(actor=ACTOR)
        assert ["policy", "insured", "Luis"] in [item["id"] for item in present(initial, CONFIG)["instances"]]
        updated = await session.provide_data(
            actor=ACTOR, values={ROSTER: ["Eva", "Ana"]}, expected_revision=initial.revision
        )
        serialized = json.dumps(present(updated, CONFIG))
        assert "Luis" not in serialized
        assert "Eva" in serialized

    asyncio.run(scenario())
