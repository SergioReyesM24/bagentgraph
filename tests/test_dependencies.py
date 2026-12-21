import asyncio
from collections import Counter

import pytest

from business_graph import (
    ActionUnavailable, Actor, Field, FieldRef, Graph, MemorySessionStore, Node,
    NodeResult, RetryableNodeError, RevisionConflict, Session, Status, Transition, WaitReason,
)


def ref(key):
    return FieldRef(key, "home", "quote")


def fields(*refs):
    return tuple(Field(key, lambda value: value) for key in dict.fromkeys(item.key for item in refs))


def editor(inputs, *outputs, actions=()):
    return Actor(
        "editor", frozenset(actions), read_fields={*inputs, *outputs}, write_fields=set(inputs)
    )


def test_transitive_invalidation_preserves_independent_results():
    async def scenario():
        area, contact, base, total, verified = map(
            ref, ("area", "contact", "base", "total", "verified")
        )
        calls = Counter()

        def handler(name, output, calculate):
            async def run(context):
                calls[name] += 1
                return NodeResult({output: calculate(context.inputs)})
            return run

        async def confirm(context):
            return NodeResult()

        graph = Graph(
            initial="contact", fields=fields(area, contact, base, total, verified),
            input_fields=(area, contact),
            nodes=(
                Node("contact", handler("contact", verified, lambda data: data[contact] != ""),
                     (contact,), outputs=(verified,)),
                Node("base", handler("base", base, lambda data: 2 * data[area]),
                     (area,), outputs=(base,), safe_to_recompute=True),
                Node("total", handler("total", total, lambda data: data[base] + 10),
                     (base,), outputs=(total,), safe_to_recompute=True),
                Node("confirm", confirm, (total,), action="confirm"),
            ),
            transitions=(
                Transition("contact", "base"), Transition("base", "total"),
                Transition("total", "confirm"),
            ),
        )
        actor = editor((area, contact), base, total, verified, actions=("confirm",))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        first = await session.provide_data(
            actor=actor, values={area: 120, contact: "Ana"}, expected_revision=0
        )
        assert first.data[total] == 250
        updated = await session.provide_data(
            actor=actor, values={area: 140}, expected_revision=first.revision
        )
        assert updated.data[total] == 290
        assert updated.data[base] == 280
        assert updated.data[verified] is True
        assert calls == {"contact": 1, "base": 2, "total": 2}
        assert updated.actions == ("confirm",)

    asyncio.run(scenario())


def test_guard_changes_branch_and_hides_abandoned_results_and_actions():
    async def scenario():
        category, small, large = map(ref, ("category", "small", "large"))
        reads = []

        async def noop(context):
            return NodeResult()

        async def small_quote(context):
            return NodeResult({small: 100})

        async def large_quote(context):
            return NodeResult({large: 300})

        def matches(expected):
            def guard(data):
                assert tuple(data) == (category,)
                reads.append(expected)
                return data[category] == expected
            return guard

        graph = Graph(
            initial="choose", fields=fields(category, small, large), input_fields=(category,),
            nodes=(
                Node("choose", noop),
                Node("small", small_quote, outputs=(small,), safe_to_recompute=True),
                Node("large", large_quote, outputs=(large,), safe_to_recompute=True),
                Node("approve_small", noop, (small,), "approve_small"),
                Node("approve_large", noop, (large,), "approve_large"),
            ),
            transitions=(
                Transition("choose", "small", matches("small"), (category,)),
                Transition("choose", "large", matches("large"), (category,)),
                Transition("small", "approve_small"), Transition("large", "approve_large"),
            ),
        )
        actor = editor((category,), small, large, actions=("approve_small", "approve_large"))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        initial = await session.observe(actor=actor)
        assert initial.missing_inputs == (category,)
        assert initial.waiting_for is WaitReason.DATA
        first = await session.provide_data(actor=actor, values={category: "small"}, expected_revision=0)
        assert first.actions == ("approve_small",)
        assert first.data[small] == 100
        assert large not in first.data

        updated = await session.provide_data(
            actor=actor, values={category: "large"}, expected_revision=first.revision
        )
        assert updated.actions == ("approve_large",)
        assert small not in updated.data
        assert updated.data[large] == 300
        assert reads == ["small", "large", "small", "large"]
        with pytest.raises(ActionUnavailable):
            await session.perform_action(
                actor=actor, action="approve_small", expected_revision=updated.revision
            )

    asyncio.run(scenario())


def test_invalidation_waits_for_explicit_review_before_repeating_unsafe_node():
    async def scenario():
        area, quote = ref("area"), ref("quote")
        calls = []

        async def external(context):
            calls.append(context.inputs[area])
            return NodeResult({quote: context.inputs[area] * 2})

        async def finish(context):
            return NodeResult()

        graph = Graph(
            initial="external", fields=fields(area, quote), input_fields=(area,),
            nodes=(
                Node("external", external, (area,), outputs=(quote,)),
                Node("finish", finish, (quote,), "finish"),
            ),
            transitions=(Transition("external", "finish"),),
        )
        actor = editor((area,), quote, actions=("review", "finish"))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        first = await session.provide_data(actor=actor, values={area: 120}, expected_revision=0)
        pending = await session.provide_data(
            actor=actor, values={area: 140}, expected_revision=first.revision
        )
        assert pending.waiting_for is WaitReason.REVIEW
        assert pending.actions == ("review",)
        assert quote not in pending.data
        assert calls == [120]
        with pytest.raises(ActionUnavailable):
            await session.perform_action(
                actor=Actor("no-review"), action="review", expected_revision=pending.revision
            )
        updated = await session.perform_action(
            actor=actor, action="review", expected_revision=pending.revision
        )
        assert updated.data[quote] == 280
        assert updated.actions == ("finish",)
        assert calls == [120, 140]

    asyncio.run(scenario())


def test_initial_transient_failure_is_not_retried_on_an_unrelated_data_edit():
    async def scenario():
        area, note = ref("area"), ref("note")
        attempts = 0

        async def quote(context):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RetryableNodeError()
            return NodeResult()

        graph = Graph(
            initial="quote", fields=fields(area, note), input_fields=(area, note),
            nodes=(Node("quote", quote, (area,), safe_to_recompute=True),),
        )
        actor = editor((area, note), actions=("retry",))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        waiting = await session.provide_data(actor=actor, values={area: 10}, expected_revision=0)
        assert waiting.waiting_for is WaitReason.RETRY
        updated = await session.provide_data(
            actor=actor, values={note: "note"}, expected_revision=waiting.revision
        )
        assert updated.waiting_for is WaitReason.RETRY
        assert attempts == 1
        completed = await session.perform_action(
            actor=actor, action="retry", expected_revision=updated.revision
        )
        assert attempts == 2
        assert completed.status is Status.COMPLETED

    asyncio.run(scenario())


def test_concurrent_semantic_corrections_publish_only_one_version():
    async def scenario():
        area, quote = ref("area"), ref("quote")
        entered = {value: asyncio.Event() for value in (130, 140)}
        release = asyncio.Event()

        async def calculate(context):
            value = context.inputs[area]
            if value in entered:
                entered[value].set()
                await release.wait()
            return NodeResult({quote: value * 2})

        async def finish(context):
            return NodeResult()

        graph = Graph(
            initial="quote", fields=fields(area, quote), input_fields=(area,),
            nodes=(
                Node("quote", calculate, (area,), outputs=(quote,), safe_to_recompute=True),
                Node("finish", finish, (quote,), action="finish"),
            ),
            transitions=(Transition("quote", "finish"),),
        )
        actor = editor((area,), quote, actions=("finish",))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        original = await session.provide_data(actor=actor, values={area: 120}, expected_revision=0)
        async with asyncio.timeout(3):
            async with asyncio.TaskGroup() as pending:
                async def apply(value):
                    try:
                        return await session.provide_data(
                            actor=actor, values={area: value}, expected_revision=original.revision
                        )
                    except RevisionConflict as error:
                        return error

                outcomes = [pending.create_task(apply(value)) for value in (130, 140)]
                await entered[130].wait()
                await entered[140].wait()
                release.set()

        winner, = [task.result() for task in outcomes if not isinstance(task.result(), RevisionConflict)]
        loser, = [task.result() for task in outcomes if isinstance(task.result(), RevisionConflict)]
        assert winner.revision == original.revision + 1
        assert winner.data[quote] == winner.data[area] * 2
        assert loser.actual == winner.revision
        assert await session.observe(actor=actor) == winner

    asyncio.run(scenario())


def test_correction_invalidates_an_earlier_confirmation_until_actor_confirms_again():
    async def scenario():
        area, accepted = ref("area"), ref("accepted")
        confirmations = []

        async def confirm(context):
            confirmations.append(context.inputs[area])
            return NodeResult({accepted: context.inputs[area]})

        async def finish(context):
            return NodeResult()

        graph = Graph(
            initial="confirm", fields=fields(area, accepted), input_fields=(area,),
            nodes=(
                Node("confirm", confirm, (area,), "confirm", (accepted,), safe_to_recompute=True),
                Node("finish", finish, (accepted,), "finish"),
            ),
            transitions=(Transition("confirm", "finish"),),
        )
        actor = editor((area,), accepted, actions=("confirm", "finish"))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        pending = await session.provide_data(actor=actor, values={area: 120}, expected_revision=0)
        first = await session.perform_action(
            actor=actor, action="confirm", expected_revision=pending.revision
        )
        assert first.actions == ("finish",)
        assert first.data[accepted] == 120
        updated = await session.provide_data(
            actor=actor, values={area: 140}, expected_revision=first.revision
        )
        assert updated.actions == ("confirm",)
        assert accepted not in updated.data
        assert confirmations == [120]
        final = await session.perform_action(
            actor=actor, action="confirm", expected_revision=updated.revision
        )
        assert final.data[accepted] == 140
        assert final.actions == ("finish",)
        assert confirmations == [120, 140]

    asyncio.run(scenario())
