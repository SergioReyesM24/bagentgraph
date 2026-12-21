from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from business_graph import FieldRef, InvalidInput

type Nonempty = Annotated[str, StringConstraints(min_length=1)]
type Revision = Annotated[int, Field(strict=True, ge=0)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expectedRevision: Revision


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Nonempty
    entity: Nonempty
    scope: Nonempty


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: Reference
    value: JsonValue


class DataCommand(Command):
    changes: Annotated[list[Change], Field(min_length=1)]

    def values(self) -> dict[FieldRef, JsonValue]:
        try:
            values = {FieldRef(**change.ref.model_dump()): change.value for change in self.changes}
        except ValueError as error:
            raise InvalidInput("Invalid field reference") from error
        if len(values) != len(self.changes):
            raise InvalidInput("Duplicate field reference")
        return values


class ActionCommand(Command):
    instanceId: list[Nonempty]
    name: Nonempty


class ChatCommand(Command):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
