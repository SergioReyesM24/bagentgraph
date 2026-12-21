import asyncio

from business_graph import (
    Actor, Field, FieldRef, Graph, InvalidInput, MemorySessionStore, Node, NodeContext,
    NodeResult, RevisionConflict, Session,
    Transition,
)


async def validate_property(context: NodeContext) -> NodeResult:
    area = context.inputs["property_area_m2"]
    if type(area) is not int or area <= 0:
        raise InvalidInput("Property area must be a positive whole number")
    return NodeResult()


async def calculate_quote(context: NodeContext) -> NodeResult:
    return NodeResult({"premium_eur": context.inputs["property_area_m2"] * 2})


async def confirm_quote(context: NodeContext) -> NodeResult:
    return NodeResult({"confirmed_by": context.actor_id})


def home_insurance() -> Graph:
    return Graph(
        initial="property",
        nodes=(
            Node("property", validate_property, inputs=("property_area_m2",)),
            Node("quote", calculate_quote, inputs=("property_area_m2",)),
            Node("confirmation", confirm_quote, action="confirm_quote"),
        ),
        transitions=(Transition("property", "quote"), Transition("quote", "confirmation")),
    )


async def main() -> None:
    human = Actor("customer", frozenset({"confirm_quote"}))
    agent = Actor("agent", frozenset({"confirm_quote"}))
    session = await Session.start(home_insurance(), actor=human, store=MemorySessionStore())
    view = await session.observe(actor=human)
    quote = await session.provide_data(
        actor=human, values={"property_area_m2": 120}, expected_revision=view.revision
    )
    print(f"Quote: EUR {quote.data['premium_eur']}. Waiting for {quote.actions[0]}.")
    completed = await session.perform_action(
        actor=agent, action="confirm_quote", expected_revision=quote.revision
    )
    print(f"Session {completed.status}. Confirmed by {completed.data['confirmed_by']}.")


COUNTRY = FieldRef("policy.country", "policy-1", "application")
AREA = FieldRef("property.area_m2", "property-1", "application")
PREMIUM = FieldRef("policy.premium_eur", "policy-1", "quote")
CONFIRMED_BY = FieldRef("policy.confirmed_by", "policy-1", "quote")


def positive_integer(value: object) -> int:
    if type(value) is not int or value <= 0:
        raise InvalidInput("Expected a positive whole number")
    return value


def text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidInput("Expected nonempty text")
    return value.strip()


def semantic_home_insurance() -> Graph:
    async def location(context: NodeContext) -> NodeResult:
        if context.inputs[COUNTRY] != "ES":
            raise InvalidInput("This example only quotes properties in Spain")
        return NodeResult()

    async def quote(context: NodeContext) -> NodeResult:
        return NodeResult({PREMIUM: context.inputs[AREA] * 2})

    async def confirm(context: NodeContext) -> NodeResult:
        return NodeResult({CONFIRMED_BY: context.actor_id})

    return Graph(
        initial="location",
        fields=(
            Field(COUNTRY.key, text), Field(AREA.key, positive_integer),
            Field(PREMIUM.key, positive_integer), Field(CONFIRMED_BY.key, text),
        ),
        input_fields=(COUNTRY, AREA),
        nodes=(
            Node("location", location, (COUNTRY,), safe_to_recompute=True),
            Node("quote", quote, (AREA,), outputs=(PREMIUM,), safe_to_recompute=True),
            Node("confirmation", confirm, (PREMIUM,), "confirm_quote", (CONFIRMED_BY,)),
        ),
        transitions=(Transition("location", "quote"), Transition("quote", "confirmation")),
    )


async def semantic_demo() -> None:
    inputs = frozenset({COUNTRY, AREA})
    readable = inputs | {PREMIUM, CONFIRMED_BY}
    human = Actor("customer", read_fields=readable, write_fields=inputs)
    agent = Actor("agent", frozenset({"confirm_quote"}), read_fields=readable)
    session = await Session.start(semantic_home_insurance(), actor=human, store=MemorySessionStore())
    initial = await session.observe(actor=human)
    partial = await session.provide_data(
        actor=human, values={AREA: 120}, expected_revision=initial.revision
    )
    quote = await session.provide_data(
        actor=human, values={COUNTRY: "ES"}, expected_revision=partial.revision
    )
    corrected = await session.provide_data(
        actor=human, values={AREA: 140}, expected_revision=quote.revision
    )
    print(f"Corrected quote: EUR {quote.data[PREMIUM]} -> EUR {corrected.data[PREMIUM]}.")
    try:
        await session.perform_action(
            actor=agent, action="confirm_quote", expected_revision=quote.revision
        )
    except RevisionConflict:
        print("Confirmation of the previous revision was rejected.")
    completed = await session.perform_action(
        actor=agent, action="confirm_quote", expected_revision=corrected.revision
    )
    print(f"Session {completed.status}. Confirmed by {completed.data[CONFIRMED_BY]}.")


if __name__ == "__main__":
    asyncio.run(main())
    asyncio.run(semantic_demo())
