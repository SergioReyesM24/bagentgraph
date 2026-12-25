"""Compatibility imports for the durable example's optional attempt sink."""

from business_graph.postgres_activity import PostgresActivitySink, migrate_traces

__all__ = ["PostgresActivitySink", "migrate_traces"]
