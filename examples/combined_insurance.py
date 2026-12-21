import asyncio
from datetime import date

from business_graph import (
    Actor, ComposedSession, Expansion, Field, FieldRef, Graph, InvalidInput,
    MemorySessionStore, Node, NodeResult, Transition,
)

BIRTH_DATE = FieldRef("person.birth_date", "Ana", "application")
QUOTE = FieldRef("policy.premium", "policy", "quote")
ROSTER = FieldRef("policy.insured_ids", "life", "application")


def identity(value):
    return value


BIRTH_FIELD = Field(BIRTH_DATE.key, lambda value: date.fromisoformat(value).isoformat())
QUOTE_FIELD = Field(QUOTE.key, int)
ROSTER_FIELD = Field(ROSTER.key, identity)
NAME_FIELD = Field("person.name", identity)


async def finish(context):
    return NodeResult()


def product(*, minimum_birth_year=None, premium=240, birth_field=BIRTH_FIELD):
    async def quote(context):
        if minimum_birth_year and date.fromisoformat(context.inputs[BIRTH_DATE]).year < minimum_birth_year:
            raise InvalidInput("Applicant is outside this product's eligibility range")
        return NodeResult({QUOTE: premium})

    return Graph(
        initial="quote", fields=(birth_field, QUOTE_FIELD), input_fields=(BIRTH_DATE,),
        nodes=(
            Node("quote", quote, (BIRTH_DATE,), outputs=(QUOTE,), safe_to_recompute=True),
            Node("confirm", finish, (QUOTE,), action="confirm_quote"),
        ),
        transitions=(Transition("quote", "confirm"),),
    )


def person_name(person):
    return FieldRef(NAME_FIELD.key, person, "insured")


def insured_person(person):
    return Graph(
        initial="details", fields=(NAME_FIELD,), input_fields=(person_name(person),),
        nodes=(Node("details", finish, (person_name(person),), action="approve_insured"),),
    )


def group_policy(graph_for=insured_person):
    return Graph(
        initial="insured", fields=(ROSTER_FIELD,), input_fields=(ROSTER,),
        nodes=(Node("insured", finish), Node("confirm", finish, action="confirm_policy")),
        transitions=(Transition("insured", "confirm"),),
        expansions={"insured": Expansion(ROSTER, graph_for)},
    )


async def main():
    actor = Actor("customer", {"confirm_quote"}, {BIRTH_DATE, QUOTE}, {BIRTH_DATE})
    session = await ComposedSession.start(
        product(), instance_id="home", actor=actor, store=MemorySessionStore()
    )
    existing = await session.provide_data(
        actor=actor, values={BIRTH_DATE: "1955-05-01"}, expected_revision=0
    )
    attached = await session.add_graph(
        product(minimum_birth_year=1965, premium=100), instance_id="life",
        actor=actor, expected_revision=existing.revision,
    )
    print(f"Shared date. Home: {attached.instances[('home',)].actions}. "
          f"Life: {attached.instances[('life',)].diagnostic}.")
    corrected = await session.provide_data(
        actor=actor, values={BIRTH_DATE: "1985-05-01"}, expected_revision=attached.revision
    )
    confirmed = await session.perform_action(
        instance_id=("home",), action="confirm_quote", actor=actor,
        expected_revision=corrected.revision,
    )
    print(f"Home: {confirmed.instances[('home',)].status}. "
          f"Life: {confirmed.instances[('life',)].status}.")

    people = ("Ana", "Luis", "Eva")
    roster_fields = {ROSTER, *(person_name(person) for person in people)}
    actor = Actor("customer", {"approve_insured", "confirm_policy"}, roster_fields, roster_fields)
    session = await ComposedSession.start(
        group_policy(), instance_id="policy", actor=actor, store=MemorySessionStore()
    )
    expanded = await session.provide_data(actor=actor, values={ROSTER: people}, expected_revision=0)
    recorded = await session.provide_data(
        actor=actor, values={person_name("Eva"): "Eva"}, expected_revision=expanded.revision
    )
    reduced = await session.provide_data(
        actor=actor, values={ROSTER: ["Eva", "Ana"]}, expected_revision=recorded.revision
    )
    print(f"Active insured: {[key[-1] for key in reduced.instances if len(key) > 1]}. "
          f"Eva's data: {reduced.data[person_name('Eva')]}.")


if __name__ == "__main__":
    asyncio.run(main())
