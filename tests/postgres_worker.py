"""Subprocess participant for a PostgreSQL compare-and-swap race."""

import asyncio
from dataclasses import replace
import json
import os
import sys

from business_graph import RevisionConflict
from business_graph.postgres import PostgresExecutionStore


async def compete(name):
    async with PostgresExecutionStore(os.environ["BAGENTGRAPH_TEST_POSTGRES_DSN"]) as store:
        previous = await store.read("race")
        print("ready", flush=True)
        if (await asyncio.to_thread(sys.stdin.readline)).strip() != "go":
            raise RuntimeError("Race did not receive the barrier signal")
        record = replace(previous, revision=previous.revision + 1, snapshot={"value": name})
        events = ({"revision": record.revision, "position": 0, "actor": name},)
        try:
            await store.commit(record, previous.revision, events)
        except RevisionConflict as conflict:
            print(json.dumps({"status": "conflict", "expected": conflict.expected, "actual": conflict.actual}))
        else:
            print(json.dumps({"status": "committed", "worker": name}))


if __name__ == "__main__":
    asyncio.run(compete(sys.argv[1]), loop_factory=asyncio.SelectorEventLoop)
