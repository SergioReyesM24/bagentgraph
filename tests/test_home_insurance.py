import asyncio

import pytest

from business_graph import (
    ActionUnavailable, Actor, InvalidInput, MemorySessionStore, Session, Status, WaitReason,
)
from examples.home_insurance import home_insurance


def test_two_actors_share_the_same_rules_and_session():
    async def scenario():
        grants = frozenset({"confirm_quote"})
        human, agent, observer = Actor("human", grants), Actor("agent", grants), Actor("observer")
        session = await Session.start(home_insurance(), actor=human, store=MemorySessionStore())
        initial = await session.observe(actor=human)
        assert initial.status is Status.WAITING
        assert initial.waiting_for is WaitReason.DATA
        assert initial.missing_inputs == ("property_area_m2",)
        assert initial.actions == ()

        messages = []
        for actor in (human, agent):
            with pytest.raises(ActionUnavailable) as rejection:
                await session.perform_action(
                    actor=actor, action="confirm_quote", expected_revision=initial.revision
                )
            messages.append(str(rejection.value))
            assert await session.observe(actor=actor) == initial
        assert messages[0] == messages[1]

        for invalid in ({"property_area_m2": -1}, {"property_area_m2": True}, {"other": 120}):
            with pytest.raises(InvalidInput):
                await session.provide_data(
                    actor=human, values=invalid, expected_revision=initial.revision
                )
            assert await session.observe(actor=human) == initial

        quote = await session.provide_data(
            actor=human, values={"property_area_m2": 120}, expected_revision=initial.revision
        )
        assert quote.revision == initial.revision + 1
        assert quote.status is Status.WAITING
        assert quote.waiting_for is WaitReason.ACTION
        assert quote.data == {"property_area_m2": 120, "premium_eur": 240}
        assert quote.actions == ("confirm_quote",)

        assert (await session.observe(actor=observer)).actions == ()
        with pytest.raises(ActionUnavailable):
            await session.perform_action(
                actor=observer, action="confirm_quote", expected_revision=quote.revision
            )
        assert await session.observe(actor=agent) == quote

        completed = await session.perform_action(
            actor=agent, action="confirm_quote", expected_revision=quote.revision
        )
        assert completed.status is Status.COMPLETED
        assert completed.waiting_for is None
        assert completed.actions == ()
        assert completed.data["confirmed_by"] == "agent"
        assert await session.observe(actor=human) == completed

    asyncio.run(scenario())


def test_semantic_quote_uses_anticipated_data_and_confirms_only_current_revision():
    from business_graph import RevisionConflict
    from examples.home_insurance import AREA, CONFIRMED_BY, COUNTRY, PREMIUM, semantic_home_insurance

    async def scenario():
        inputs = frozenset({COUNTRY, AREA})
        visible = inputs | {PREMIUM, CONFIRMED_BY}
        human = Actor("human", read_fields=visible, write_fields=inputs)
        agent = Actor("agent", frozenset({"confirm_quote"}), read_fields=visible)
        session = await Session.start(
            semantic_home_insurance(), actor=human, store=MemorySessionStore()
        )
        first = await session.provide_data(actor=human, values={AREA: 120}, expected_revision=0)
        assert first.node_id == "location"
        assert first.data[AREA] == 120
        assert first.missing_inputs == (COUNTRY,)
        assert PREMIUM not in first.data
        quote = await session.provide_data(
            actor=human, values={COUNTRY: "ES"}, expected_revision=first.revision
        )
        assert quote.data[PREMIUM] == 240
        assert quote.waiting_for is WaitReason.ACTION

        invalid = await session.provide_data(
            actor=human, values={COUNTRY: "FR"}, expected_revision=quote.revision
        )
        assert invalid.data[COUNTRY] == "FR"
        assert invalid.diagnostic == "invalid_business_input"
        assert invalid.missing_inputs == (COUNTRY,)
        assert invalid.actions == ()
        assert PREMIUM not in invalid.data
        updated = await session.provide_data(
            actor=human, values={COUNTRY: "ES", AREA: 140}, expected_revision=invalid.revision
        )
        assert updated.revision == invalid.revision + 1
        assert updated.data[PREMIUM] == 280
        assert updated.waiting_for is WaitReason.ACTION
        with pytest.raises(RevisionConflict):
            await session.perform_action(
                actor=agent, action="confirm_quote", expected_revision=quote.revision
            )
        finished = await session.perform_action(
            actor=agent, action="confirm_quote", expected_revision=updated.revision
        )
        assert finished.status is Status.COMPLETED
        assert finished.data[CONFIRMED_BY] == "agent"
        assert finished.data[PREMIUM] == 280
        with pytest.raises(ActionUnavailable):
            await session.provide_data(
                actor=human, values={AREA: 150}, expected_revision=finished.revision
            )

    asyncio.run(scenario())
