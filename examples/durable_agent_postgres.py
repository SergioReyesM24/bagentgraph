"""Application-owned authorization for the PostgreSQL demo."""

from collections.abc import Mapping, Set

from business_graph import Actor, Graph, Session
from business_graph.agent_tools import Execution, ExecutionCatalog
from business_graph.persistence import EventCursor, EventRecord, ExecutionRecord, GraphRef
from business_graph.postgres import PostgresExecutionStore
from business_graph.presentation import Presentation

from examples.agent_executions import AGENT, HUMAN, QUOTE, REVIEW, definitions


async def migrate_owners(store: PostgresExecutionStore) -> None:
    """Apply the demo schema after the store schema."""
    async with store.transaction() as connection:
        await connection.execute("""
            CREATE TABLE IF NOT EXISTS bagentgraph_demo_owner (
                execution_id text PRIMARY KEY REFERENCES bagentgraph_execution (id) ON DELETE CASCADE,
                owner_id text NOT NULL
            );
            CREATE INDEX IF NOT EXISTS bagentgraph_demo_owner_list
                ON bagentgraph_demo_owner (owner_id, execution_id);
            """, prepare=False)


class _OwnedExecutionStore:
    """Attach the owner's insert to creation in the same store transaction."""

    def __init__(self, store: PostgresExecutionStore, owner: str) -> None:
        self.store = store
        self.owner = owner

    async def create(self, record: ExecutionRecord, events: tuple[EventRecord, ...]) -> None:
        async def add_owner(connection):
            await connection.execute(
                "INSERT INTO bagentgraph_demo_owner (execution_id, owner_id) VALUES (%s, %s)",
                (record.id, self.owner),
            )

        await self.store.create_with(record, events, on_created=add_owner)

    async def read(self, execution_id: str) -> ExecutionRecord:
        return await self.store.read(execution_id)

    async def commit(
        self, record: ExecutionRecord, expected_revision: int, events: tuple[EventRecord, ...],
    ) -> None:
        await self.store.commit(record, expected_revision, events)

    async def read_events(
        self, execution_id: str, *, after: EventCursor | None, through: int, limit: int,
    ) -> tuple[EventRecord, ...]:
        return await self.store.read_events(execution_id, after=after, through=through, limit=limit)


class DurableDemoAccess:
    """Resolve authorized executions from the shared database, without a local ID map."""

    def __init__(
        self, store: PostgresExecutionStore, *, graphs: Mapping[str, Graph] | None = None,
    ) -> None:
        self.grants = {AGENT.id: {QUOTE, REVIEW}, HUMAN.id: {QUOTE}}
        self.principals = {AGENT.id: "account-a", HUMAN.id: "account-a"}
        self._store = store
        available = definitions() if graphs is None else graphs
        self._references = {graph_id: GraphRef(*graph_id.rsplit("@", 1)) for graph_id in available}
        self._registry = {self._references[graph_id]: graph for graph_id, graph in available.items()}
        self._presentation = Presentation()
        self._labels = {QUOTE: "Quote", REVIEW: "Review"}

    def allowed_refs(self, *, actor: Actor, graphs: Set[str] | None = None) -> tuple[GraphRef, ...]:
        if actor.id not in self.principals:
            return ()
        allowed = self.grants.get(actor.id, frozenset())
        if graphs is not None:
            allowed = allowed & graphs
        return tuple(GraphRef(*graph_id.rsplit("@", 1)) for graph_id in sorted(allowed))

    async def catalog(self, *, actor: Actor) -> ExecutionCatalog:
        principal = self.principals.get(actor.id)
        allowed = self.grants.get(actor.id, set())
        if principal is None:
            return {"graphs": [], "executions": []}
        async with self._store.transaction() as connection:
            result = await connection.execute(
                """
                SELECT e.id, e.graph_key, e.graph_version
                  FROM bagentgraph_demo_owner o JOIN bagentgraph_execution e ON e.id = o.execution_id
                 WHERE o.owner_id = %s ORDER BY e.id
                """,
                (principal,),
            )
            references = [(execution_id, f"{key}@{version}") for execution_id, key, version in await result.fetchall()]
        return {
            "graphs": [
                {"id": graph_id, "label": self._labels.get(graph_id, graph_id)}
                for graph_id in self._references if graph_id in allowed
            ],
            "executions": [
                {"id": execution_id, "graphId": graph_id}
                for execution_id, graph_id in references if graph_id in allowed
            ],
        }

    async def start(self, graph_id: str, *, actor: Actor) -> Execution | None:
        principal = self.principals.get(actor.id)
        ref = self._references.get(graph_id)
        if principal is None or ref is None or graph_id not in self.grants.get(actor.id, set()):
            return None
        session = await Session.start_durable(
            ref, registry=self._registry, actor=actor, store=_OwnedExecutionStore(self._store, principal),
        )
        return Execution(session, self._presentation)

    async def read_execution(
        self, execution_id: str, *, actor: Actor, graphs: Set[str] | None = None,
    ) -> ExecutionRecord | None:
        principal = self.principals.get(actor.id)
        allowed = self.allowed_refs(actor=actor, graphs=graphs)
        if not allowed:
            return None
        async with self._store.transaction() as connection:
            result = await connection.execute(
                """
                SELECT e.graph_key, e.graph_version, e.revision, e.snapshot, e.format_version
                  FROM bagentgraph_demo_owner o JOIN bagentgraph_execution e ON e.id = o.execution_id
                 WHERE o.execution_id = %s AND o.owner_id = %s
                """,
                (execution_id, principal),
            )
            row = await result.fetchone()
        if row is None:
            return None
        key, version, revision, snapshot, format_version = row
        ref = GraphRef(key, version)
        if ref not in allowed:
            return None
        return ExecutionRecord(execution_id, revision, ref, snapshot, format_version)

    async def resolve(
        self, execution_id: str, *, actor: Actor, graphs: Set[str] | None = None,
    ) -> Execution | None:
        if await self.read_execution(execution_id, actor=actor, graphs=graphs) is None:
            return None
        session = await Session.reopen(execution_id, registry=self._registry, store=self._store)
        return Execution(session, self._presentation)
