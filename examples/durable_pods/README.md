# Resume executions across pods

This acceptance demo runs two application pods against a shared PostgreSQL 17 database in a disposable [kind cluster](https://kind.sigs.k8s.io/docs/user/quick-start/). The database survives replacement of an application pod. The demo database and its data belong to the lifetime of the test cluster.

## Run the lab

Use Python 3.12 or later, Linux Docker with API 1.48 or later, kind v0.33.0 and kubectl v1.37.0 on your PATH. On Windows, start Docker Desktop with the Linux container engine. The test runner selects the `desktop-linux` Docker context on Windows and `default` elsewhere. It creates a separate kubeconfig in a temporary directory, verifies the cluster identity, and opens individual port-forwards on loopback.

From the repository root, run the focused check or the complete scenario.

```sh
python examples/durable_pods/smoke.py --scenario cross-pod
python examples/durable_pods/smoke.py --scenario full
```

The runner builds the application image locally, loads it into kind, creates temporary database and demo credentials, and runs an explicit migration job before deploying the application. It routes requests directly to individual pods, checks their UIDs, and removes its cluster and port-forwards at the end. Each invocation starts a new cluster. The final JSON records the pod UIDs and observed revisions. A missing runtime or a failed assertion returns a nonzero exit code.

## What the full scenario checks

1. The agent starts execution A on one pod and reads the same graph version, revision and history from another.
2. The agent advances execution B independently. The runner replaces A's original pod and checks that A reopens on the surviving pod without executing its nodes again. A different owner cannot read A's detail.
3. The surviving pod continues A and then races the replacement pod on the same revision. One write commits with its events and the other reports a conflict. B keeps its state and history.
4. The demo denies the agent's attempt to confirm A. The human actor confirms it at the next revision.

If a client loses its connection around commit, it should reopen the execution by ID and read the confirmed state before deciding whether another operation is appropriate. The revision check governs publication of state and events. External side effects require their own idempotency strategy.

The demo assigns synthetic identities through lab credentials. The integrating application supplies its production authentication and ownership policy. See the [PostgreSQL example](../durable_postgres/README.md) for running the adapter tests separately.

## Inspect the live viewer

The optional viewer scenario runs the same two-pod race against PostgreSQL, then opens Chromium through a loopback Vite proxy to the surviving pod. It checks the listing, activity, graph, authorized data, owner isolation, read-only routes, and the behavior with tracing or the viewer disabled. Install the existing frontend dependencies and Playwright Chromium before running it.

```sh
npm --prefix examples/presentation/frontend ci
npm --prefix examples/presentation/frontend exec -- playwright install chromium
python examples/durable_pods/smoke.py --scenario viewer
```

To save browser screenshots or leave the populated viewer available for inspection, use the following options. The runner prints the viewer URL after the Chromium checks pass. Press Ctrl+C in the runner to stop Vite, close the pod port-forward, and delete its isolated cluster. The default loopback port is 4174 and can be changed with `--viewer-port`.

```sh
python examples/durable_pods/smoke.py --scenario viewer --screenshots-dir ./viewer-screenshots
python examples/durable_pods/smoke.py --scenario viewer --keep-open
```

In the viewer, open **Grafos** to inspect registered definitions without starting an execution. The main lab viewer includes ten synthetic workflows with conditional branches, including refunds, order shipping, and technical support. Select a graph version to see its authorized input fields, initial node, and possible transitions. Select a node to inspect its reads, outputs, and the fields its outgoing conditions use.

Viewer routes are mounted only when `LAB_VIEWER_ENABLED=1`. The lab also enables `LAB_VIEWER_TRACES=1` and applies the trace migration after the durable-store and ownership migrations. The browser sends same-origin read requests to Vite. Its server-side proxy supplies the temporary viewer credential to the loopback pod port-forward. The token stays in the server and test environments and is never placed in the browser bundle or URL. Without tracing, confirmed events remain available and the activity response reports that attempts are disabled. The lab credentials and proxy are for local acceptance testing. A deployed viewer needs an application-managed authentication and authorization boundary.

Attempt tracing is best effort. A pod may fail to write a trace while a graph revision commits successfully. The viewer's trace status describes whether it can query traces, so an available status can still include gaps. The revision journal is the source for confirmed changes.
