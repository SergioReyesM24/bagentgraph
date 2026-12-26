from business_graph import Actor, ComposedSession, Field, FieldRef, Graph, InvalidInput, Node, NodeResult, Transition
from business_graph.presentation import FieldPresentation, Presentation
from business_graph.persistence import GraphRef

from examples.combined_insurance import (
    BIRTH_DATE, QUOTE, ROSTER, group_policy, person_name, product,
)

PEOPLE = ("Ana", "Luis", "Eva")
AREA = FieldRef("property.area_m2", "home", "application")
INPUTS = frozenset({BIRTH_DATE, AREA, ROSTER, *(person_name(person) for person in PEOPLE)})
ACTOR = Actor(
    "demo", {"confirm_quote", "confirm_policy", "approve_insured"}, INPUTS | {QUOTE}, INPUTS
)
CHAT_ACTOR = Actor("chat", read_fields={BIRTH_DATE, AREA}, write_fields={BIRTH_DATE, AREA})
CONFIG = Presentation(
    groups={
        "personal": "Datos personales", "insured": "Asegurados",
        "quotes": "Cotizaciones",
    },
    fields={
        BIRTH_DATE.key: FieldPresentation("Fecha de nacimiento", "personal", "date"),
        AREA.key: FieldPresentation("Superficie en m²", "property", "number"),
        ROSTER.key: FieldPresentation("Personas aseguradas", "insured", "text-list"),
        "person.name": FieldPresentation("Nombre", "insured"),
        QUOTE.key: FieldPresentation("Importe en euros", "quotes", "number"),
    },
    actions={
        "confirm_quote": "Confirmar cotización", "approve_insured": "Validar asegurado",
        "confirm_policy": "Confirmar póliza",
    },
    instances={("home",): "Hogar", ("life",): "Vida", ("policy",): "Póliza de grupo"},
)


def _home_product() -> Graph:
    base = product()

    def area_value(value):
        if type(value) is not int or value <= 0:
            raise InvalidInput("Provide a positive whole number")
        return value

    async def verify_area(context):
        return NodeResult()

    def needs_area(data):
        return data[BIRTH_DATE][:4] < "1950"

    return Graph(
        initial=base.initial, fields=(*base.fields.values(), Field(AREA.key, area_value)),
        input_fields=(BIRTH_DATE, AREA),
        nodes=(*base.nodes.values(), Node("property", verify_area, (AREA,), safe_to_recompute=True)),
        transitions=(
            Transition("quote", "property", needs_area, (BIRTH_DATE,)),
            Transition("quote", "confirm", lambda data: not needs_area(data), (BIRTH_DATE,)),
            Transition("property", "confirm"),
        ),
    )


HOME = GraphRef("insurance-demo-home", "1")
LIFE = GraphRef("insurance-demo-life", "1")
GROUP = GraphRef("insurance-demo-group", "1")


def demo_registry():
    return {
        HOME: _home_product(),
        LIFE: product(minimum_birth_year=1965, premium=100),
        GROUP: group_policy(),
    }


async def start_demo(store):
    registry = demo_registry()
    session = await ComposedSession.start(registry[HOME], instance_id="home", actor=ACTOR, store=store)
    await configure_demo(session, registry)
    return session


async def configure_demo(session, registry):
    view = await session.add_graph(
        registry[LIFE],
        instance_id="life", actor=ACTOR, expected_revision=0,
    )
    view = await session.add_graph(
        registry[GROUP], instance_id="policy", actor=ACTOR, expected_revision=view.revision
    )
    await session.provide_data(
        actor=ACTOR, values={ROSTER: PEOPLE}, expected_revision=view.revision
    )
