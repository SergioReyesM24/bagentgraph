# PostgreSQL for independent executions

Install the optional `postgres` extra from the repository root.

```sh
python -m pip install -e ".[test,postgres]"
```

Open one `PostgresExecutionStore` per application process and close it during shutdown. Set `max_size` and `timeout` to bound simultaneous connections and the wait for one. The pool start waits for an initial connection. Apply `await store.migrate()` as a separate deployment step before replicas serve requests. For the reference ownership policy, apply `await migrate_owners(store)` after the core migration. The two migrations are explicit and repeatable.

The adapter records the execution's pinned graph reference and the state and events committed at each revision. `Session.reopen` resolves that reference using the application's registry. A write accepts the next revision if the stored revision matches. Read the execution again when the client cannot determine whether a commit completed. The framework cannot reverse an external effect performed by a node. Use application-level idempotency where a caller may retry.

The demo inserts the owner association in the same transaction as the initial state and its events. The application supplies the actor and checks ownership before reopening. Treat the demo's identity mapping as test configuration.

On Windows, run Python code that opens a Psycopg async pool with `asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)`. The `main` argument is the application's coroutine. Linux uses its normal default asyncio loop.

## Run the PostgreSQL acceptance tests

Run a disposable PostgreSQL 17 instance bound to loopback. The values in these commands are synthetic test credentials. Wait until `pg_isready` succeeds and PostgreSQL has completed startup before running pytest. The tests create and drop a separate schema per case.

PowerShell:

```powershell
docker run -d --name bagentgraph-pg-test -e POSTGRES_USER=bagentgraph_test -e POSTGRES_PASSWORD=fixture_only -e POSTGRES_DB=bagentgraph_test -p 127.0.0.1::5432 postgres:17
docker exec bagentgraph-pg-test pg_isready -h 127.0.0.1 -U bagentgraph_test -d bagentgraph_test
$testPort = (docker port bagentgraph-pg-test 5432/tcp).Split(':')[-1]
$env:BAGENTGRAPH_TEST_POSTGRES_DSN = "postgresql://bagentgraph_test:fixture_only@127.0.0.1:$testPort/bagentgraph_test"
$env:BAGENTGRAPH_REQUIRE_POSTGRES = "1"
python -m pytest -q tests/test_postgres_store.py tests/test_durable_agent_postgres.py
docker rm -f bagentgraph-pg-test
```

POSIX shell:

```sh
docker run -d --name bagentgraph-pg-test -e POSTGRES_USER=bagentgraph_test -e POSTGRES_PASSWORD=fixture_only -e POSTGRES_DB=bagentgraph_test -p 127.0.0.1::5432 postgres:17
docker exec bagentgraph-pg-test pg_isready -h 127.0.0.1 -U bagentgraph_test -d bagentgraph_test
test_port=$(docker port bagentgraph-pg-test 5432/tcp | cut -d ':' -f 2)
BAGENTGRAPH_TEST_POSTGRES_DSN="postgresql://bagentgraph_test:fixture_only@127.0.0.1:${test_port}/bagentgraph_test" BAGENTGRAPH_REQUIRE_POSTGRES=1 python -m pytest -q tests/test_postgres_store.py tests/test_durable_agent_postgres.py
docker rm -f bagentgraph-pg-test
```

The regular suite skips these PostgreSQL integration tests when no test DSN is supplied. Set `BAGENTGRAPH_REQUIRE_POSTGRES=1` for acceptance runs so a missing DSN fails explicitly.
