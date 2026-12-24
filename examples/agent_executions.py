"""A deterministic agent working with two independent executions."""

import asyncio
import json

from business_graph import (
    Actor, Field, FieldRef, Graph, MemorySessionStore, Node, NodeContext, NodeResult,
    RevisionConflict, Session, Transition,
)
from business_graph.agent_tools import AgentToolSet, Execution, ExecutionCatalog, ExecutionTools
from business_graph.fields import field_identity
from business_graph.presentation import Presentation


AMOUNT = FieldRef("amount", "request", "input")
PREMIUM = FieldRef("premium", "request", "output")
PRIORITY = FieldRef("priority", "request", "output")
CONFIRMED_BY = FieldRef("confirmed_by", "request", "output")
QUOTE = "quote@1"
REVIEW = "review@1"
AGENT = Actor("agent", {"triage"}, read_fields={AMOUNT, PREMIUM, PRIORITY}, write_fields={AMOUNT})
HUMAN = Actor(
    "customer", {"confirm_quote"},
    read_fields={AMOUNT, PREMIUM, CONFIRMED_BY}, write_fields={AMOUNT},
)


async def calculate_quote(context: NodeContext) -> NodeResult:
    return NodeResult({PREMIUM: context.inputs[AMOUNT] * 2})


async def confirm_quote(context: NodeContext) -> NodeResult:
    return NodeResult({CONFIRMED_BY: context.actor_id})


async def triage(context: NodeContext) -> NodeResult:
    return NodeResult({PRIORITY: "high" if context.inputs[AMOUNT] >= 100 else "normal"})


def definitions() -> dict[str, Graph]:
    return {
        QUOTE: Graph(
            initial="calculate",
            fields=(Field(AMOUNT.key, int), Field(PREMIUM.key, int), Field(CONFIRMED_BY.key, str)),
            input_fields=(AMOUNT,),
            nodes=(
                Node("calculate", calculate_quote, (AMOUNT,), outputs=(PREMIUM,), safe_to_recompute=True),
                Node("confirmation", confirm_quote, action="confirm_quote", outputs=(CONFIRMED_BY,)),
            ),
            transitions=(Transition("calculate", "confirmation"),),
        ),
        REVIEW: Graph(
            initial="review", fields=(Field(AMOUNT.key, int), Field(PRIORITY.key, str)),
            input_fields=(AMOUNT,),
            nodes=(Node("review", triage, (AMOUNT,), action="triage", outputs=(PRIORITY,)),),
        ),
    }


class DemoAccess:
    """Local application policy using graph grants and execution ownership."""

    def __init__(self) -> None:
        self.graphs = definitions()
        self.labels = {QUOTE: "Quote", REVIEW: "Review"}
        self.grants = {AGENT.id: {QUOTE, REVIEW}, HUMAN.id: {QUOTE}}
        self.principals = {AGENT.id: "account-a", HUMAN.id: "account-a"}
        self._executions: dict[str, tuple[str, str, Execution]] = {}
        self._store = MemorySessionStore()
        self._presentation = Presentation()

    async def catalog(self, *, actor: Actor) -> ExecutionCatalog:
        allowed = self.grants.get(actor.id, set())
        principal = self.principals.get(actor.id)
        return {
            "graphs": [
                {"id": graph_id, "label": label}
                for graph_id, label in self.labels.items() if graph_id in allowed and principal is not None
            ],
            "executions": [
                {"id": execution_id, "graphId": graph_id}
                for execution_id, (graph_id, owner, _) in self._executions.items()
                if owner == principal and graph_id in allowed
            ],
        }

    async def start(self, graph_id: str, *, actor: Actor) -> Execution | None:
        principal = self.principals.get(actor.id)
        graph = self.graphs.get(graph_id)
        if principal is None or graph is None or graph_id not in self.grants.get(actor.id, set()):
            return None
        session = await Session.start(graph, actor=actor, store=self._store)
        execution = Execution(session, self._presentation)
        self._executions[session.id] = (graph_id, principal, execution)
        return execution

    async def resolve(self, execution_id: str, *, actor: Actor) -> Execution | None:
        entry = self._executions.get(execution_id)
        if entry is None:
            return None
        graph_id, principal, execution = entry
        if principal != self.principals.get(actor.id) or graph_id not in self.grants.get(actor.id, set()):
            return None
        return execution


async def run_demo() -> dict:
    access = DemoAccess()
    lifecycle = ExecutionTools(access, AGENT)
    agent = AgentToolSet.for_executions(access, actor=AGENT)
    available = {graph["id"] for graph in (await lifecycle.list_targets())["graphs"]}
    if not {QUOTE, REVIEW} <= available:
        raise RuntimeError("The agent needs access to both demo graphs")
    quote = await lifecycle.start(QUOTE)
    review = await lifecycle.start(REVIEW)
    quote_id, review_id = quote["sessionId"], review["sessionId"]
    quote = await agent.invoke("provide_data", {"execution_id": quote_id, **_edit(120, quote["revision"])})
    review = await agent.invoke("provide_data", {"execution_id": review_id, **_edit(80, review["revision"])})
    review = await agent.invoke("perform_action", {
        "execution_id": review_id, "name": "triage", "expectedRevision": review["revision"],
    })

    target = await access.resolve(quote_id, actor=HUMAN)
    if target is None:
        raise RuntimeError("The customer needs access to the quote")
    human = AgentToolSet.for_session(target.session, actor=HUMAN, presentation=target.presentation)
    await human.invoke("provide_data", _edit(125, quote["revision"]))
    try:
        await agent.invoke("provide_data", {"execution_id": quote_id, **_edit(130, quote["revision"])})
    except RevisionConflict:
        quote = await agent.invoke("discover", {"execution_id": quote_id})
    else:
        raise RuntimeError("The stale quote update should return a conflict")

    quote = await human.invoke("perform_action", {"name": "confirm_quote", "expectedRevision": quote["revision"]})
    return {"quote": quote, "review": review, "conflictRecovered": True}


def _edit(amount: int, revision: int) -> dict:
    return {"expectedRevision": revision, "changes": [{"ref": field_identity(AMOUNT), "value": amount}]}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_demo()), indent=2))
