"""Use the packaged viewer with the durable example's identity and ownership rules."""

from dataclasses import dataclass

from business_graph import Actor
from business_graph._viewer.api import ViewerService, router
from business_graph._viewer.policy import Ownership, ViewerScope

from examples.durable_agent_postgres import DurableDemoAccess


@dataclass(frozen=True, slots=True)
class ViewerIdentity:
    owner: str
    graphs: frozenset[str]
    actor: Actor


def viewer_service(store, access: DurableDemoAccess, identities, *, trace_enabled=False, pod=None):
    def policy(identity: ViewerIdentity) -> ViewerScope:
        if access.principals.get(identity.actor.id) != identity.owner:
            return ViewerScope(identity.actor, graphs=())
        return ViewerScope(
            identity.actor,
            graphs=access.allowed_refs(actor=identity.actor, graphs=identity.graphs),
            ownership=Ownership("bagentgraph_demo_owner", identity.owner),
        )

    return ViewerService(store, identities.get, policy, trace_enabled=trace_enabled, pod=pod)
