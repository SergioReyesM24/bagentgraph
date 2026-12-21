from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from math import isfinite
from types import MappingProxyType

type Value = bool | int | float | str | None | tuple[Value, ...] | Mapping[str, Value]
type Data = Mapping[FieldKey, Value]
type FieldKey = str | FieldRef


class InvalidInput(Exception):
    """Report a business or structural validation error."""


@dataclass(frozen=True, slots=True)
class Field:
    key: str
    normalize: Callable[[object], object]

    def __post_init__(self) -> None:
        _check_identifier(self.key)

    def validate(self, value: object) -> Value:
        return _freeze_value(self.normalize(value))


@dataclass(frozen=True, slots=True)
class FieldRef:
    key: str
    entity: str
    scope: str

    def __post_init__(self) -> None:
        for component in (self.key, self.entity, self.scope):
            _check_identifier(component)


def _check_identifier(value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Field identifiers must be nonempty strings")


def freeze_data(data: Mapping[FieldKey, object]) -> Data:
    frozen = {}
    for key, value in data.items():
        if not isinstance(key, (str, FieldRef)):
            raise TypeError("Data keys must be strings or field references")
        frozen[key] = _freeze_value(value)
    return MappingProxyType(frozen)


def _freeze_value(value: object) -> Value:
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and isfinite(value):
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("Nested data keys must be strings")
        return MappingProxyType({key: _freeze_value(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_value(item) for item in value)
    raise TypeError("Data values must be finite JSON values")


def changed_fields(before: Data, updates: Data) -> frozenset[FieldKey]:
    return frozenset(
        key for key, value in updates.items()
        if key not in before or not _same_value(before[key], value)
    )


def _same_value(left: Value, right: Value) -> bool:
    # Python equates True, 1, and 1.0, which handlers can distinguish.
    if type(left) is not type(right):
        return False
    if isinstance(left, Mapping):
        return left.keys() == right.keys() and all(
            _same_value(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, tuple):
        return len(left) == len(right) and all(
            _same_value(a, b) for a, b in zip(left, right, strict=True)
        )
    return left == right


def field_identity(ref: FieldKey) -> str | dict[str, str]:
    if isinstance(ref, FieldRef):
        return {"key": ref.key, "entity": ref.entity, "scope": ref.scope}
    return ref
