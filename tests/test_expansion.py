import asyncio

import pytest

from business_graph import (
    ActionUnavailable, Actor, ComposedSession, Expansion, Field, Graph, InvalidInput,
    MemorySessionStore, Node, NodeResult, RevisionConflict, Status, Transition, WaitReason,
)
from examples.combined_insurance import ROSTER, group_policy, insured_person, person_name


def test_reorder_shrink_and_grow_preserve_surviving_people_and_remove_stale_actions():
    async def scenario():
        started = []

        def graph_for(person):
            started.append(person)
            return insured_person(person)

        ana, luis, eva = (person_name(person) for person in ("Ana", "Luis", "Eva"))
        people = {ROSTER, ana, luis, eva}
        actor = Actor("customer", {"approve_insured", "confirm_policy"}, people, people)
        session = await ComposedSession.start(
            group_policy(graph_for), instance_id="policy", actor=actor, store=MemorySessionStore()
        )
        initial = await session.observe(actor=actor)
        assert initial.missing_inputs == (ROSTER,)
        assert started == []
        with pytest.raises(InvalidInput, match="Duplicate person"):
            await session.provide_data(
                actor=actor, values={ROSTER: ["Ana", "Ana"]}, expected_revision=initial.revision
            )
        assert started == []
        assert await session.observe(actor=actor) == initial

        expanded = await session.provide_data(
            actor=actor, values={ROSTER: ["Ana", "Luis", "Eva"]}, expected_revision=initial.revision
        )
        insured_ids = {person: ("policy", "insured", person) for person in ("Ana", "Luis", "Eva")}
        assert started == ["Ana", "Luis", "Eva"]
        assert expanded.instances[("policy",)].waiting_for is WaitReason.CHILDREN
        data = await session.provide_data(
            actor=actor, values={ana: "Ana", luis: "Luis", eva: "Eva"},
            expected_revision=expanded.revision,
        )
        ready = await session.perform_action(
            actor=actor, instance_id=insured_ids["Eva"], action="approve_insured",
            expected_revision=data.revision,
        )
        reduced = await session.provide_data(
            actor=actor, values={ROSTER: ["Eva", "Ana"]}, expected_revision=ready.revision
        )
        assert list(reduced.instances) == [("policy",), insured_ids["Eva"], insured_ids["Ana"]]
        assert reduced.instances[insured_ids["Eva"]].status is Status.COMPLETED
        assert reduced.instances[insured_ids["Ana"]].actions == ("approve_insured",)
        assert reduced.instances[insured_ids["Ana"]].data == {ana: "Ana"}
        assert reduced.instances[insured_ids["Eva"]].data == {eva: "Eva"}
        assert reduced.instances[("policy",)].waiting_for is WaitReason.CHILDREN
        assert luis not in reduced.data
        assert started == ["Ana", "Luis", "Eva"]
        with pytest.raises(ActionUnavailable):
            await session.perform_action(
                actor=actor, instance_id=insured_ids["Luis"], action="approve_insured",
                expected_revision=reduced.revision,
            )

        parent_ready = await session.perform_action(
            actor=actor, instance_id=insured_ids["Ana"], action="approve_insured",
            expected_revision=reduced.revision,
        )
        assert parent_ready.instances[("policy",)].actions == ("confirm_policy",)

        regrown = await session.provide_data(
            actor=actor, values={ROSTER: ["Eva", "Ana", "Luis"]}, expected_revision=parent_ready.revision
        )
        assert started == ["Ana", "Luis", "Eva", "Luis"]
        assert regrown.instances[insured_ids["Luis"]].missing_inputs == (luis,)
        assert regrown.instances[insured_ids["Ana"]].status is Status.COMPLETED
        assert regrown.instances[insured_ids["Eva"]].status is Status.COMPLETED
        assert regrown.instances[("policy",)].actions == ()
        with pytest.raises(RevisionConflict):
            await session.perform_action(
                actor=actor, instance_id=("policy",), action="confirm_policy",
                expected_revision=parent_ready.revision,
            )

        shrunk = await session.provide_data(
            actor=actor, values={ROSTER: ["Ana", "Eva"]}, expected_revision=regrown.revision
        )
        assert shrunk.instances[("policy",)].actions == ("confirm_policy",)
        completed = await session.perform_action(
            actor=actor, instance_id=("policy",), action="confirm_policy", expected_revision=shrunk.revision
        )
        assert completed.status is Status.COMPLETED

    asyncio.run(scenario())


def test_removed_child_values_survive_only_when_an_active_graph_still_declares_them():
    async def scenario():
        ref = person_name("Luis")
        actor = Actor("customer", {"approve_insured"}, {ROSTER, ref}, {ROSTER, ref})
        session = await ComposedSession.start(
            group_policy(), instance_id="policy", actor=actor, store=MemorySessionStore()
        )
        another_consumer = insured_person("Luis")
        attached = await session.add_graph(
            another_consumer, actor=actor, instance_id="another", expected_revision=0
        )
        expanded = await session.provide_data(
            actor=actor, values={ROSTER: ["Luis"], ref: "Luis"},
            expected_revision=attached.revision,
        )
        # The second graph declared the shared name before the child was instantiated.
        assert expanded.instances[("policy", "insured", "Luis")].data[ref] == "Luis"
        assert expanded.instances[("another",)].data[ref] == "Luis"
        reduced = await session.provide_data(
            actor=actor, values={ROSTER: []}, expected_revision=expanded.revision
        )
        assert ("policy", "insured", "Luis") not in reduced.instances
        assert reduced.data[ref] == "Luis"
        assert reduced.instances[("another",)].data[ref] == "Luis"
        assert reduced.instances[("policy",)].node_id == "confirm"

    asyncio.run(scenario())


def test_expansion_stays_inactive_until_parent_reaches_it():
    async def scenario():
        calls = []

        def factory(person):
            calls.append(person)
            return insured_person(person)

        group = group_policy()
        parent_input = person_name("parent")

        async def handler(context):
            return NodeResult()

        graph = Graph(
            initial="before", fields=(*group.fields.values(), Field(parent_input.key, str)),
            input_fields=(ROSTER, parent_input), nodes=(Node("before", handler, (parent_input,)),
            *group.nodes.values()),
            transitions=(Transition("before", "insured"), *group.outgoing("insured")),
            expansions={"insured": Expansion(ROSTER, factory)},
        )
        actor = Actor("customer", read_fields={ROSTER, parent_input}, write_fields={ROSTER, parent_input})
        session = await ComposedSession.start(graph, instance_id="policy", actor=actor, store=MemorySessionStore())
        partial = await session.provide_data(actor=actor, values={ROSTER: ["Ana"]}, expected_revision=0)
        assert calls == []
        assert list(partial.instances) == [("policy",)]
        expanded = await session.provide_data(
            actor=actor, values={parent_input: "yes"}, expected_revision=partial.revision
        )
        assert calls == ["Ana"]
        assert ("policy", "insured", "Ana") in expanded.instances

    asyncio.run(scenario())


def test_group_change_requires_a_new_confirmation_of_the_parent():
    async def scenario():
        confirmations = []

        async def handler(context):
            confirmations.append(context.instance_id)
            return NodeResult()

        group = group_policy()
        graph = Graph(
            initial=group.initial, fields=tuple(group.fields.values()), input_fields=(ROSTER,),
            nodes=(group.nodes["insured"], Node("confirm", handler, action="confirm_policy"),
                   Node("issue", handler, action="issue")),
            transitions=(Transition("insured", "confirm"), Transition("confirm", "issue")),
            expansions=group.expansions,
        )
        ana = person_name("Ana")
        actor = Actor("customer", {"confirm_policy", "approve_insured", "issue"}, {ROSTER, ana}, {ROSTER, ana})
        session = await ComposedSession.start(graph, instance_id="policy", actor=actor, store=MemorySessionStore())
        empty = await session.provide_data(actor=actor, values={ROSTER: []}, expected_revision=0)
        approved = await session.perform_action(
            actor=actor, instance_id=("policy",), action="confirm_policy", expected_revision=empty.revision
        )
        assert approved.instances[("policy",)].actions == ("issue",)
        expanded = await session.provide_data(
            actor=actor, values={ROSTER: ["Ana"]}, expected_revision=approved.revision
        )
        assert expanded.instances[("policy",)].actions == ()
        data = await session.provide_data(actor=actor, values={ana: "Ana"}, expected_revision=expanded.revision)
        child_done = await session.perform_action(
            actor=actor, instance_id=("policy", "insured", "Ana"), action="approve_insured",
            expected_revision=data.revision,
        )
        assert child_done.instances[("policy",)].actions == ("confirm_policy",)
        assert confirmations == [("policy",)]

    asyncio.run(scenario())
