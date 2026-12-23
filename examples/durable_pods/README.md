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
