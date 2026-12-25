# Contributing

Use Python 3.12 or later and Node.js 22.19 or later on the 22.x line, as in CI. Run the core and adapter tests from the repository root.

```sh
python -m venv .venv
.venv/bin/python -m pip install -e '.[test,demo,azure,postgres]'
.venv/bin/python -X dev -m pytest -q -W error
```

On Windows use `.venv\Scripts\python.exe` in place of `.venv/bin/python`.

The test environment installs the PostgreSQL driver. Tests that need a live database run when `BAGENTGRAPH_TEST_POSTGRES_DSN` is set. Use `BAGENTGRAPH_REQUIRE_POSTGRES=1` to require those tests. See the [PostgreSQL test setup](examples/durable_postgres/README.md).

Run the browser checks from `examples/presentation/frontend`:

```sh
npm ci
npx playwright install chromium
npm run build
npm run test:e2e
npm run test:e2e -- --config playwright.viewer.config.ts viewer.spec.ts graphs.spec.ts
```

Playwright starts the local servers with the deterministic chat provider. The test suite requires no Azure credentials.

For a behavioral change, include a test at the relevant public boundary. The runtime owns transitions, permissions, and revisions. The HTTP and React adapters translate commands and render views. See [the design principles](AGENTS.md) for repository conventions.
