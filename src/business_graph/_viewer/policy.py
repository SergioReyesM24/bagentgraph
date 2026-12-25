"""Apply application visibility on top of the database role's read scope."""

from dataclasses import dataclass

from ..fields import FieldRef, field_identity
from ..inspection import published_field_identities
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

    def readable_fields(self, projection: dict | None) -> frozenset[FieldRef]:
        return self.actor.read_fields


@dataclass(frozen=True, slots=True)
class SharedScope(ViewerScope):
    def readable_fields(self, projection: dict | None) -> frozenset[FieldRef]:
        declared = published_field_identities(projection)
        return frozenset(ref for ref in self.actor.read_fields if field_identity(ref) in declared)
