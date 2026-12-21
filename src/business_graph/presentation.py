"""Versioned JSON projection of already authorized session views."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

from ._composition import ComposedView, InstanceId
from .fields import FieldRef, Value, field_identity
from .session import SessionView


@dataclass(frozen=True, slots=True)
class FieldPresentation:
    label: str
    group: str = "details"
    type: str = "text"


@dataclass(frozen=True, slots=True)
class Presentation:
    groups: Mapping[str, str] = field(default_factory=dict)
    fields: Mapping[str, FieldPresentation] = field(default_factory=dict)
    actions: Mapping[str, str] = field(default_factory=dict)
    instances: Mapping[InstanceId, str] = field(default_factory=dict)


_MESSAGES = {
    "invalid_business_input": "Revisa los datos para este producto.",
    "transient_node_error": "La operación puede volver a intentarse.",
}


def _json_value(value: Value):
    if isinstance(value, Mapping):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    return value


def present(view: SessionView | ComposedView, config: Presentation) -> dict:
    """Group once per shared reference, retaining instance-local output and action scope."""
    if isinstance(view, ComposedView):
        instances = view.instances
        data = view.data
    else:
        instances = {(): view}
        data = {}

    required = {key for instance in instances.values() for key in instance.missing_inputs}
    editable = set(view.editable_fields)
    readable = dict(data)
    if isinstance(view, SessionView):
        readable.update({key: value for key, value in view.data.items() if key in view.visible_inputs})

    groups: dict[str, dict] = {}
    actions = []
    issues = []
    instance_views = []

    def add_field(
        ref: FieldRef, *, instance_id: InstanceId | None, values: Mapping, qualifier: str = "",
    ) -> None:
        meta = config.fields.get(ref.key, FieldPresentation(ref.key))
        group = groups.setdefault(
            meta.group, {"id": meta.group, "title": config.groups.get(meta.group, "Datos"), "fields": []},
        )
        item = {
            "ref": field_identity(ref), "instanceId": list(instance_id) if instance_id is not None else None,
            "label": f"{meta.label} · {qualifier}" if qualifier else meta.label, "type": meta.type, "required": instance_id is None and ref in required,
            "editable": instance_id is None and ref in editable,
        }
        if ref in values:
            item["value"] = _json_value(values[ref])
        group["fields"].append(item)

    shared = {key for key in set(readable) | required | editable if isinstance(key, FieldRef)}
    identities = Counter(ref.key for ref in shared)
    entities = Counter((ref.key, ref.entity) for ref in shared)
    for ref in sorted(shared, key=lambda ref: (ref.key, ref.scope, ref.entity)):
        qualifier = ref.entity if identities[ref.key] > 1 else ""
        if entities[(ref.key, ref.entity)] > 1:
            qualifier = f"{ref.entity} · {ref.scope}"
        add_field(ref, instance_id=None, values=readable, qualifier=qualifier)

    for instance_id, state in instances.items():
        path = list(instance_id)
        title = config.instances.get(instance_id, instance_id[-1] if instance_id else "Proceso")
        instance_views.append({"id": path, "title": title, "status": state.status.value})
        for ref, value in state.data.items():
            if isinstance(ref, FieldRef) and ref not in state.visible_inputs:
                add_field(ref, instance_id=instance_id, values={ref: value})
        for name in state.actions:
            actions.append({"instanceId": path, "name": name, "label": config.actions.get(name, name)})
        if state.diagnostic:
            issue = {
                "instanceId": path, "code": state.diagnostic if state.diagnostic in _MESSAGES else "process_issue",
                "message": _MESSAGES.get(state.diagnostic, "El proceso requiere revisión."),
            }
            if state.issue_field in shared:
                issue["field"] = field_identity(state.issue_field)
            issues.append(issue)

    order = {group: index for index, group in enumerate(config.groups)}
    return {
        "schemaVersion": 1, "sessionId": view.id, "revision": view.revision,
        "status": view.status.value, "instances": instance_views,
        "groups": sorted(groups.values(), key=lambda group: order.get(group["id"], len(order))),
        "actions": actions, "issues": issues,
    }
