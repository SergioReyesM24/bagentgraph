# Contributing

Use Python 3.12 or later and Node.js 22 for the reference demo. Run the core and adapter tests from the repository root:

```sh
python -m venv .venv
.venv/bin/python -m pip install -e '.[test,demo,azure]'
.venv/bin/python -X dev -m pytest -q -W error
```

On Windows use `.venv\Scripts\python.exe` in place of `.venv/bin/python`.

Run the browser checks from `examples/presentation/frontend`:

```sh
npm ci
npx playwright install chromium
npm run build
npm run test:e2e
```

Playwright starts the local servers with the deterministic chat provider. The test suite requires no Azure credentials.

For a behavioral change, include a test at the relevant public boundary. The runtime owns transitions, permissions, and revisions. The HTTP and React adapters translate commands and render views. See [the design principles](AGENTS.md) for repository conventions.
