"""Apply application visibility on top of the database role's read scope."""

from dataclasses import dataclass

from ..persistence import GraphRef
from ..session import Actor


@dataclass(frozen=True, slots=True)
class Ownership:
    """Application relation exposing execution_id and owner_id."""

    relation: str
    owner: str


@dataclass(frozen=True, slots=True)
class ViewerScope:
    actor: Actor
    graphs: tuple[GraphRef, ...] | None = None
    ownership: Ownership | None = None
