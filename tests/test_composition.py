import asyncio

import pytest

from business_graph import (
    ActionUnavailable, Actor, ComposedSession, Field, FieldRef, Graph, InvalidInput,
    MemorySessionStore, Node, NodeResult, RevisionConflict, Status, Transition,
)
from examples.combined_insurance import BIRTH_DATE, QUOTE, product


def test_products_share_a_request_but_keep_results_and_actions_independent():
    async def scenario():
        actor = Actor("customer", {"confirm_quote"}, {BIRTH_DATE, QUOTE}, {BIRTH_DATE})
        store = MemorySessionStore()
        session = await ComposedSession.start(product(), instance_id="home", actor=actor, store=store)
        view = await session.add_graph(
            product(minimum_birth_year=1965, premium=70), instance_id="life",
            actor=actor, expected_revision=0,
        )
        assert view.missing_inputs == (BIRTH_DATE,)
        first = await session.provide_data(
            actor=actor, values={BIRTH_DATE: "1955-05-01"}, expected_revision=view.revision
        )
        assert first.instances[("home",)].data[QUOTE] == 240
        assert first.instances[("life",)].diagnostic == "invalid_business_input"
        assert first.instances[("life",)].actions == ()
        assert first.missing_inputs == (BIRTH_DATE,)
        assert QUOTE not in first.data

        confirmed = await session.perform_action(
            instance_id=("home",), action="confirm_quote", actor=actor,
            expected_revision=first.revision,
        )
        assert confirmed.instances[("home",)].status is Status.COMPLETED
        assert confirmed.instances[("life",)].status is Status.WAITING

        revised = await session.provide_data(
            actor=actor, values={BIRTH_DATE: "1985-05-01"}, expected_revision=confirmed.revision
        )
        assert revised.revision == confirmed.revision + 1
        assert revised.instances[("home",)].data[QUOTE] == 240
        assert revised.instances[("life",)].data[QUOTE] == 70
        assert revised.instances[("home",)].actions == ("confirm_quote",)
        assert revised.instances[("life",)].actions == ("confirm_quote",)
        reader = Actor("reader", read_fields={BIRTH_DATE})
        reopened = ComposedSession(revised.id, store)
        redacted = await reopened.observe(actor=reader)
        assert redacted.instances[("home",)].data == {BIRTH_DATE: "1985-05-01"}
        assert redacted.instances[("home",)].actions == ()
        assert redacted.missing_inputs == ()
        with pytest.raises(ActionUnavailable):
            await reopened.perform_action(
                instance_id=("home",), action="confirm_quote", actor=reader,
                expected_revision=revised.revision,
            )
        with pytest.raises(ActionUnavailable):
            await reopened.perform_action(
                instance_id=("missing",), action="confirm_quote", actor=actor,
                expected_revision=revised.revision,
            )
        assert await reopened.observe(actor=actor) == revised
        for instance_id in (("home",), ("life",)):
            revised = await reopened.perform_action(
                instance_id=instance_id, action="confirm_quote", actor=actor,
                expected_revision=revised.revision,
            )
        assert revised.status is Status.COMPLETED
        with pytest.raises(ActionUnavailable):
            await reopened.provide_data(
                actor=actor, values={BIRTH_DATE: "1986-05-01"}, expected_revision=revised.revision
            )

    asyncio.run(scenario())


def test_attachment_reuses_existing_input_and_rejects_schema_and_identity_collisions():
    async def scenario():
        actor = Actor("customer", {"confirm_quote"}, {BIRTH_DATE, QUOTE}, {BIRTH_DATE})
        session = await ComposedSession.start(
            product(), instance_id="home", actor=actor, store=MemorySessionStore()
        )
        original = await session.provide_data(
            actor=actor, values={BIRTH_DATE: "1985-05-01"}, expected_revision=0
        )
        with pytest.raises(InvalidInput, match="Incompatible shared field"):
            await session.add_graph(
                product(birth_field=Field(BIRTH_DATE.key, str)), instance_id="life", actor=actor,
                expected_revision=original.revision,
            )
        with pytest.raises(InvalidInput, match="Duplicate graph instance"):
            await session.add_graph(
                product(), instance_id="home", actor=actor, expected_revision=original.revision
            )
        assert await session.observe(actor=actor) == original

        attached = await session.add_graph(
            product(premium=70), instance_id="life", actor=actor, expected_revision=original.revision
        )
        assert attached.missing_inputs == ()
        assert attached.instances[("life",)].actions == ("confirm_quote",)
        assert attached.instances[("life",)].data[QUOTE] == 70
        assert attached.instances[("home",)].data[QUOTE] == 240

    asyncio.run(scenario())


def test_same_field_name_for_other_entity_and_scope_is_independent():
    async def scenario():
        ana = FieldRef("name", "Ana", "policy")
        luis = FieldRef("name", "Luis", "policy")
        billing = FieldRef("name", "Ana", "billing")

        async def handler(context):
            return NodeResult()

        def graph(*refs):
            return Graph(
                initial="use", fields=(Field("name", str),), input_fields=refs,
                nodes=(Node("use", handler, refs, action="accept"),),
            )

        actor = Actor("customer", {"accept"}, {ana, luis, billing}, {ana, luis})
        session = await ComposedSession.start(
            graph(ana), instance_id="A", actor=actor, store=MemorySessionStore()
        )
        attached = await session.add_graph(
            graph(luis, billing), instance_id="B", actor=actor, expected_revision=0
        )
        assert attached.missing_inputs == (ana, luis)
        with pytest.raises(ActionUnavailable):
            await session.provide_data(
                actor=actor, values={ana: "Ana", billing: "Secret"}, expected_revision=attached.revision
            )
        assert await session.observe(actor=actor) == attached
        updated = await session.provide_data(
            actor=actor, values={ana: "Ana", luis: "Luis"}, expected_revision=attached.revision
        )
        assert updated.instances[("A",)].data == {ana: "Ana"}
        assert updated.instances[("B",)].data == {luis: "Luis"}
        assert updated.instances[("B",)].actions == ()

    asyncio.run(scenario())


def test_attachment_and_correction_racing_publish_one_complete_aggregate():
    async def scenario():
        release = asyncio.Event()
        attaching = asyncio.Event()
        correcting = asyncio.Event()
        field = Field("area", int)
        area = FieldRef("area", "home", "policy")

        async def quote(context):
            if context.instance_id == ("life",):
                attaching.set()
                await release.wait()
            elif context.inputs[area] == 140:
                correcting.set()
                await release.wait()
            return NodeResult()

        async def finish(context):
            return NodeResult()

        graph = Graph(
            initial="quote", fields=(field,), input_fields=(area,),
            nodes=(Node("quote", quote, (area,), safe_to_recompute=True),
                   Node("finish", finish, action="finish")),
            transitions=(Transition("quote", "finish"),),
        )
        actor = Actor("customer", {"finish"}, {area}, {area})
        store = MemorySessionStore()
        session = await ComposedSession.start(graph, instance_id="home", actor=actor, store=store)
        first = await session.provide_data(actor=actor, values={area: 120}, expected_revision=0)
        second_handle = ComposedSession(first.id, store)

        async def as_result(awaitable):
            try:
                return await awaitable
            except RevisionConflict as error:
                return error

        async with asyncio.timeout(3):
            async with asyncio.TaskGroup() as group:
                left = group.create_task(as_result(session.add_graph(
                    graph, instance_id="life", actor=actor, expected_revision=first.revision
                )))
                right = group.create_task(as_result(second_handle.provide_data(
                    actor=actor, values={area: 140}, expected_revision=first.revision
                )))
                await attaching.wait()
                await correcting.wait()
                release.set()
        outcomes = (left.result(), right.result())
        conflict, = [item for item in outcomes if isinstance(item, RevisionConflict)]
        winner, = [item for item in outcomes if not isinstance(item, RevisionConflict)]
        assert conflict.actual == winner.revision == first.revision + 1
        assert winner == await session.observe(actor=actor)
        if ("life",) in winner.instances:
            assert winner.data[area] == 120
            assert winner.instances[("life",)].data[area] == 120
        else:
            assert winner.data[area] == 140
            assert winner.instances[("home",)].data[area] == 140

    asyncio.run(scenario())
