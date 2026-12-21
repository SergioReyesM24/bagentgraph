import asyncio

import pytest

from business_graph import (
    ActionUnavailable, Actor, Field, FieldRef, Graph, GraphBuilder, InvalidInput,
    MemorySessionStore, Node, NodeResult, Session, Transition, WaitReason,
)


@pytest.mark.parametrize("permitted", [False, True])
def test_field_identity_permissions_validation_and_noop(permitted):
    async def scenario():
        address = FieldRef("address", "home", "policy")
        other_entity = FieldRef("address", "office", "policy")
        other_scope = FieldRef("address", "home", "inspection")
        optionally_null = FieldRef("optional", "home", "policy")
        calls = 0

        def normalize(value):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Expected text")
            return value.strip()

        async def collect(context):
            nonlocal calls
            calls += 1
            assert address in context.inputs
            return NodeResult()

        async def finish(context):
            return NodeResult()

        builder = GraphBuilder()
        builder.node("collect", inputs=(address,), safe_to_recompute=True)(collect)
        builder.node("finish", action="finish")(finish)

        @builder.transition("collect", "finish", reads=(address,))
        def has_address(data):
            return bool(data[address])

        graph = builder.build(
            initial="collect", fields=(Field("address", normalize), Field("optional", lambda x: x)),
            input_fields=(address, other_entity, other_scope, optionally_null),
        )
        grants = {address, other_entity, optionally_null}
        if permitted:
            grants.add(other_scope)
        actor = Actor("user", read_fields=grants, write_fields=grants)
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        initial = await session.observe(actor=actor)
        assert initial.missing_inputs == (address,)

        if not permitted:
            with pytest.raises(ActionUnavailable):
                await session.provide_data(
                    actor=actor, values={address: "Madrid", other_scope: "private"},
                    expected_revision=initial.revision,
                )
            assert await session.observe(actor=actor) == initial

        with pytest.raises(InvalidInput):
            await session.provide_data(
                actor=actor, values={address: "Madrid", other_entity: ""},
                expected_revision=initial.revision,
            )
        assert await session.observe(actor=actor) == initial

        values = {address: " Madrid ", other_entity: " Paris ", optionally_null: None}
        if permitted:
            values[other_scope] = " Barcelona "
        first = await session.provide_data(
            actor=actor, values=values, expected_revision=initial.revision
        )
        assert first.data[address] == "Madrid"
        assert first.data[other_entity] == "Paris"
        assert optionally_null in first.data and first.data[optionally_null] is None
        assert first.data.get(other_scope) == ("Barcelona" if permitted else None)
        assert calls == 1

        limited = Actor("limited", read_fields={other_entity}, write_fields={other_entity})
        assert (await session.observe(actor=limited)).data == {other_entity: "Paris"}
        changed = await session.provide_data(
            actor=limited, values={other_entity: "Lyon"}, expected_revision=first.revision
        )
        assert changed.data == {other_entity: "Lyon"}
        current = await session.observe(actor=actor)
        assert current.data[address] == "Madrid"
        assert current.data.get(other_scope) == ("Barcelona" if permitted else None)
        assert current.revision == first.revision + 1
        assert calls == 1
        same = await session.provide_data(
            actor=actor, values={address: " Madrid "}, expected_revision=current.revision
        )
        assert same == current
        assert calls == 1

    asyncio.run(scenario())


def test_unauthorized_writer_cannot_see_requests_or_seed_values():
    async def scenario():
        alias = FieldRef("name", "person", "policy")

        async def handler(context):
            return NodeResult()

        graph = Graph(
            initial="read", nodes=(Node("read", handler, (alias,)),),
            fields=(Field("name", lambda value: value),), input_fields=(alias,),
        )
        actor = Actor("writer", write_fields={alias})
        observer = Actor("observer")
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        waiting = await session.observe(actor=observer)
        assert waiting.waiting_for is WaitReason.DATA
        assert waiting.missing_inputs == ()
        with pytest.raises(ActionUnavailable):
            await session.provide_data(
                actor=observer, values={alias: "Rosa"}, expected_revision=waiting.revision
            )
        completed = await session.provide_data(
            actor=actor, values={alias: "Rosa"}, expected_revision=waiting.revision
        )
        assert alias not in completed.data

    asyncio.run(scenario())


def test_rejects_bad_schema_references_and_ambiguous_producers():
    async def handler(context):
        return NodeResult()

    entry = FieldRef("entry", "person", "application")
    final = FieldRef("final", "person", "application")
    unknown = FieldRef("unknown", "person", "application")
    fields = tuple(Field(ref.key, lambda value: value) for ref in (entry, final))

    cases = (
        ({}, ValueError, "Undeclared field", (Node("a", handler, (unknown,)),)),
        ({"input_fields": (entry,)}, ValueError, "also be a derived output",
         (Node("a", handler, outputs=(entry,)),)),
        ({}, ValueError, "Multiple producers",
         (Node("a", handler, outputs=(final,)), Node("b", handler, outputs=(final,)))),
        ({}, ValueError, "Cyclic field dependencies",
         (Node("a", handler, (final,), outputs=(entry,)),
          Node("b", handler, (entry,), outputs=(final,)))),
        ({}, ValueError, "needs an input or a producer", (Node("a", handler, (entry,)),)),
    )
    for kwargs, error, message, nodes in cases:
        with pytest.raises(error, match=message):
            Graph(initial="a", nodes=nodes, fields=fields, **kwargs)
    with pytest.raises(ValueError, match="Duplicate field definition"):
        Graph(initial="a", nodes=(Node("a", handler),), fields=(fields[0], fields[0]))
    with pytest.raises(ValueError, match="Undeclared field"):
        Graph(
            initial="a", nodes=(Node("a", handler),), fields=fields,
            transitions=(Transition("a", "a", lambda data: True, reads=(unknown,)),),
        )
