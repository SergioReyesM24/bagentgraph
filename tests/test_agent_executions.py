import asyncio

import pytest

from business_graph import ActionUnavailable, Actor, InvalidInput, RevisionConflict, Status
from business_graph.agent_tools import ExecutionTools
from examples.agent_executions import (
    AGENT, AMOUNT, CONFIRMED_BY, HUMAN, PREMIUM, PRIORITY, QUOTE, REVIEW, DemoAccess, run_demo,
)


def test_agent_operates_two_graphs_with_independent_state_and_revisions():
    async def scenario():
        access = DemoAccess()
        agent = ExecutionTools(access, AGENT)
        human = ExecutionTools(access, HUMAN)
        quote = await agent.start(QUOTE)
        review = await agent.start(REVIEW)
        quote_id, review_id = quote["sessionId"], review["sessionId"]
        assert quote_id != review_id
        initial_review = await agent.discover(review_id)

        updated_quote = await agent.provide_data(quote_id, {AMOUNT: 120}, expected_revision=0)
        assert updated_quote["revision"] == 1
        assert await agent.discover(review_id) == initial_review
        assert (await agent.list_targets())["executions"] == [
            {"id": quote_id, "graphId": QUOTE}, {"id": review_id, "graphId": REVIEW},
        ]

        await agent.provide_data(review_id, {AMOUNT: 80}, expected_revision=0)
        closed_review = await agent.perform_action(review_id, "triage", expected_revision=1)
        assert closed_review["status"] == Status.COMPLETED
        assert closed_review["revision"] == 2
        assert await agent.discover(quote_id) == updated_quote

        assert updated_quote["actions"] == []
        with pytest.raises(ActionUnavailable):
            await agent.perform_action(quote_id, "confirm_quote", expected_revision=1)
        assert await agent.discover(quote_id) == updated_quote
        assert (await human.discover(quote_id))["actions"][0]["name"] == "confirm_quote"
        confirmed = await human.perform_action(quote_id, "confirm_quote", expected_revision=1)
        assert confirmed["status"] == Status.COMPLETED

        quote_execution = await access.resolve(quote_id, actor=HUMAN)
        review_execution = await access.resolve(review_id, actor=AGENT)
        quote_view = await quote_execution.session.observe(actor=HUMAN)
        review_view = await review_execution.session.observe(actor=AGENT)
        assert quote_view.data[AMOUNT] == 120
        assert quote_view.data[PREMIUM] == 240
        assert quote_view.data[CONFIRMED_BY] == HUMAN.id
        assert review_view.data[AMOUNT] == 80
        assert review_view.data[PRIORITY] == "normal"

    asyncio.run(scenario())


def test_catalog_start_and_direct_access_require_current_application_permissions():
    async def scenario():
        access = DemoAccess()
        agent = ExecutionTools(access, AGENT)
        human = ExecutionTools(access, HUMAN)
        quote_id = (await agent.start(QUOTE))["sessionId"]
        review_id = (await agent.start(REVIEW))["sessionId"]
        assert await human.list_targets() == {
            "graphs": [{"id": QUOTE, "label": "Quote"}],
            "executions": [{"id": quote_id, "graphId": QUOTE}],
        }
        with pytest.raises(ActionUnavailable):
            await human.start(REVIEW)
        assert len((await agent.list_targets())["executions"]) == 2

        other = Actor("other", read_fields={AMOUNT}, write_fields={AMOUNT})
        access.principals[other.id] = "account-b"
        access.grants[other.id] = {QUOTE}
        other_tools = ExecutionTools(access, other)
        assert (await other_tools.list_targets())["executions"] == []
        for target in (quote_id, "unknown"):
            with pytest.raises(ActionUnavailable, match="^Execution is unavailable$"):
                await other_tools.discover(target)
        with pytest.raises(ActionUnavailable):
            await other_tools.provide_data(quote_id, {AMOUNT: 500}, expected_revision=0)

        access.grants[AGENT.id].remove(QUOTE)
        assert (await agent.list_targets())["executions"] == [{"id": review_id, "graphId": REVIEW}]
        with pytest.raises(ActionUnavailable):
            await agent.provide_data(quote_id, {AMOUNT: 500}, expected_revision=0)
        with pytest.raises(ActionUnavailable):
            await agent.perform_action(quote_id, "confirm_quote", expected_revision=0)
        assert (await human.discover(quote_id))["revision"] == 0
        assert (await agent.provide_data(review_id, {AMOUNT: 80}, expected_revision=0))["revision"] == 1

    asyncio.run(scenario())


def test_two_writes_on_one_execution_conflict_without_blocking_another():
    async def scenario():
        access = DemoAccess()
        agent = ExecutionTools(access, AGENT)
        quote_id = (await agent.start(QUOTE))["sessionId"]
        review_id = (await agent.start(REVIEW))["sessionId"]
        old_review = await agent.discover(review_id)
        candidates = await asyncio.gather(
            agent.provide_data(quote_id, {AMOUNT: 100}, expected_revision=0),
            agent.provide_data(quote_id, {AMOUNT: 200}, expected_revision=0),
            return_exceptions=True,
        )
        winner, = [item for item in candidates if isinstance(item, dict)]
        conflict, = [item for item in candidates if isinstance(item, RevisionConflict)]
        assert (conflict.expected, conflict.actual) == (0, 1)
        assert await agent.discover(quote_id) == winner
        assert await agent.discover(review_id) == old_review
        assert (await agent.provide_data(review_id, {AMOUNT: 300}, expected_revision=0))["revision"] == 1

    asyncio.run(scenario())


def test_tools_reject_invalid_targets_and_revisions():
    async def scenario():
        agent = ExecutionTools(DemoAccess(), AGENT)
        with pytest.raises(InvalidInput):
            await agent.start(" ")
        with pytest.raises(InvalidInput):
            await agent.discover("")
        quote_id = (await agent.start(QUOTE))["sessionId"]
        with pytest.raises(InvalidInput):
            await agent.provide_data(quote_id, {AMOUNT: 100}, expected_revision=True)
        with pytest.raises(InvalidInput):
            await agent.perform_action(quote_id, "confirm_quote", expected_revision=-1)
        assert (await agent.discover(quote_id))["revision"] == 0

    asyncio.run(scenario())


def test_tools_do_not_operate_a_different_execution_returned_by_the_host():
    class MisroutedAccess(DemoAccess):
        async def resolve(self, execution_id, *, actor):
            return await super().resolve(self.alternate_id, actor=actor)

    async def scenario():
        access = MisroutedAccess()
        agent = ExecutionTools(access, AGENT)
        first = await agent.start(QUOTE)
        second = await agent.start(QUOTE)
        access.alternate_id = second["sessionId"]
        with pytest.raises(ActionUnavailable):
            await agent.provide_data(first["sessionId"], {AMOUNT: 100}, expected_revision=0)
        assert await agent.discover(second["sessionId"]) == second

    asyncio.run(scenario())


def test_deterministic_multi_execution_example():
    result = asyncio.run(run_demo())
    assert result["conflictRecovered"] is True
    assert result["quote"]["sessionId"] != result["review"]["sessionId"]
    assert (result["quote"]["status"], result["quote"]["revision"]) == (Status.COMPLETED, 3)
    assert (result["review"]["status"], result["review"]["revision"]) == (Status.COMPLETED, 2)
