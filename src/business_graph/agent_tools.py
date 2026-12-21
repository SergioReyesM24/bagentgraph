"""Provider-independent tools bound to an authorized actor and one session."""

from collections.abc import Mapping

from ._composition import ComposedSession, ComposedView, InstanceId
from .fields import FieldRef, InvalidInput
from .presentation import Presentation, present
from .session import Actor, Session, SessionView


class AgentTools:
    def __init__(
        self, session: Session | ComposedSession, actor: Actor, presentation: Presentation,
    ) -> None:
        self._session = session
        self._actor = actor
        self._presentation = presentation

    async def discover(self) -> dict:
        return self._catalog(await self._session.observe(actor=self._actor))

    async def provide_data(self, changes: Mapping[FieldRef, object], *, expected_revision: int) -> dict:
        self._check_revision_input(expected_revision)
        if not changes or any(not isinstance(ref, FieldRef) for ref in changes):
            raise InvalidInput("Provide semantic field references")
        view = await self._session.provide_data(
            actor=self._actor, values=changes, expected_revision=expected_revision
        )
        return self._catalog(view)

    async def perform_action(
        self, instance_id: InstanceId, name: str, *, expected_revision: int,
    ) -> dict:
        self._check_revision_input(expected_revision)
        if not isinstance(instance_id, tuple) or any(
            not isinstance(part, str) or not part.strip() for part in instance_id
        ) or not isinstance(name, str) or not name.strip():
            raise InvalidInput("Provide an instance path and action name")
        if isinstance(self._session, ComposedSession):
            view = await self._session.perform_action(
                actor=self._actor, instance_id=instance_id, action=name,
                expected_revision=expected_revision,
            )
        else:
            if instance_id:
                raise InvalidInput("Use the empty instance path for a simple session")
            view = await self._session.perform_action(
                actor=self._actor, action=name, expected_revision=expected_revision
            )
        return self._catalog(view)

    @staticmethod
    def _check_revision_input(revision: int) -> None:
        if type(revision) is not int or revision < 0:
            raise InvalidInput("Provide a nonnegative expected revision")

    def _catalog(self, view: SessionView | ComposedView) -> dict:
        result = present(view, self._presentation)
        fields = [
            {key: value for key, value in item.items() if key not in {"instanceId", "editable"}}
            for group in result["groups"] for item in group["fields"] if item["editable"]
        ]
        return {
            "sessionId": result["sessionId"], "revision": result["revision"],
            "status": result["status"], "instances": result["instances"],
            "fields": fields, "actions": result["actions"], "issues": result["issues"],
        }
