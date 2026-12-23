"""Verify durable executions and the optional viewer on isolated kind pods."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FRONTEND = ROOT / "examples" / "presentation" / "frontend"
IMAGE = "bagentgraph-durable:phase09"
NODE_IMAGE = "kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def command(*args, timeout=120, data=None, environment=None):
    return subprocess.run(
        args, check=True, text=True, timeout=timeout, input=data, stdout=subprocess.PIPE,
        env=environment, creationflags=NO_WINDOW,
    ).stdout.strip()


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


class Laboratory:
    def __init__(self, directory):
        self.name = f"bagentgraph-phase09-{secrets.token_hex(4)}"
        self.context = f"kind-{self.name}"
        self.config = str(Path(directory) / "kubeconfig.yaml")
        self.images = str(Path(directory) / "images.tar")
        self.created = False
        self.tokens = {role: secrets.token_urlsafe(24) for role in ("agent", "human", "stranger")}
        self.viewer_token = secrets.token_urlsafe(24)
        self.viewer_stranger_token = secrets.token_urlsafe(24)
        self.env = {**os.environ, "KUBECONFIG": self.config, "KIND_EXPERIMENTAL_PROVIDER": "docker"}
        self.env.pop("DOCKER_HOST", None)
        if os.name == "nt":
            self.env["DOCKER_CONTEXT"] = "desktop-linux"
        else:
            self.env["DOCKER_CONTEXT"] = "default"
        self.kube = ("kubectl", "--kubeconfig", self.config, "--context", self.context)

    def run(self, *args, **kwargs):
        return command(*args, environment=self.env, **kwargs)

    def k(self, *args, **kwargs):
        return self.run(*self.kube, *args, **kwargs)

    def provision(self, *, viewer=False):
        check(self.run("docker", "info", "--format", "{{.OSType}}") == "linux", "The lab needs Linux Docker")
        print(f"Creating isolated kind lab {self.name}", flush=True)
        architecture = self.run("docker", "info", "--format", "{{.Architecture}}")
        platform = {"x86_64": "linux/amd64", "aarch64": "linux/arm64"}.get(architecture)
        check(platform is not None, f"Unsupported Docker architecture: {architecture}")
        self.run("docker", "build", "--platform", platform, "--provenance=false", "-t", IMAGE,
                 "-f", str(HERE / "Dockerfile"), str(ROOT), timeout=600)
        self.run("docker", "pull", "postgres:17", timeout=300)
        # Docker Desktop can retain manifests for platforms outside the local image store.
        self.run("docker", "image", "save", "--platform", platform, "-o", self.images,
                 IMAGE, "postgres:17", timeout=300)
        self.created = True
        self.run("kind", "create", "cluster", "--name", self.name, "--config",
                 str(HERE / "kind.yaml"), "--kubeconfig", self.config, "--image", NODE_IMAGE, "--wait", "180s",
                 timeout=300)
        nodes = json.loads(self.k("get", "nodes", "-o", "json"))["items"]
        check([node["metadata"]["name"] for node in nodes] == [f"{self.name}-control-plane"],
              "Kubernetes context does not identify this lab")
        self.run("kind", "load", "image-archive", self.images, "--name", self.name, timeout=300)
        password = secrets.token_hex(24)
        self.secret("durable-demo-db", {
            "POSTGRES_USER": "lab", "POSTGRES_PASSWORD": password, "POSTGRES_DB": "lab",
        })
        self.secret("durable-demo-app", {
            "DATABASE_URL": f"postgresql://lab:{password}@postgres:5432/lab",
            **{f"LAB_{role.upper()}_TOKEN": token for role, token in self.tokens.items()},
            **({"LAB_VIEWER_TOKEN": self.viewer_token,
                "LAB_VIEWER_STRANGER_TOKEN": self.viewer_stranger_token} if viewer else {}),
        })
        self.k("apply", "-f", "-", data=json.dumps({
            "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "durable-demo-settings"},
            "data": {"LAB_VIEWER_ENABLED": "1" if viewer else "0", "LAB_VIEWER_TRACES": "1" if viewer else "0"},
        }))
        postgres_service, postgres, migration, demo = (HERE / "kubernetes.yaml").read_text(
            encoding="utf-8"
        ).split("\n---\n")
        self.k("apply", "-f", "-", data=postgres_service + "\n---\n" + postgres)
        self.k("rollout", "status", "deployment/postgres", "--timeout=150s", timeout=180)
        self.k("apply", "-f", "-", data=migration)
        self.k("wait", "--for=condition=complete", "job/migrate", "--timeout=120s", timeout=150)
        self.k("apply", "-f", "-", data=demo)
        self.k("rollout", "status", "deployment/durable-demo", "--timeout=150s", timeout=180)

    def secret(self, name, values):
        self.k("apply", "-f", "-", data=json.dumps({
            "apiVersion": "v1", "kind": "Secret", "metadata": {"name": name}, "stringData": values,
        }))

    def pods(self):
        items = json.loads(self.k("get", "pods", "-l", "app=durable-demo", "-o", "json"))["items"]
        return [
            {"name": pod["metadata"]["name"], "uid": pod["metadata"]["uid"]}
            for pod in items
            if not pod["metadata"].get("deletionTimestamp")
            and any(c["type"] == "Ready" and c["status"] == "True" for c in pod["status"].get("conditions", ()))
        ]

    def close(self):
        if self.created:
            self.run("kind", "delete", "cluster", "--name", self.name, "--kubeconfig", self.config)

    @contextmanager
    def viewer_variant(self, *, enabled, traces):
        """Run a separate pod with explicit flags inside this lab's cluster."""
        name = f"viewer-{secrets.token_hex(4)}"
        pod = {
            "apiVersion": "v1", "kind": "Pod", "metadata": {"name": name},
            "spec": {"containers": [{
                "name": "app", "image": IMAGE, "imagePullPolicy": "Never",
                "envFrom": [{"secretRef": {"name": "durable-demo-app"}}],
                "env": [
                    {"name": "LAB_VIEWER_ENABLED", "value": "1" if enabled else "0"},
                    {"name": "LAB_VIEWER_TRACES", "value": "1" if traces else "0"},
                    {"name": "POD_NAME", "valueFrom": {"fieldRef": {"fieldPath": "metadata.name"}}},
                    {"name": "POD_UID", "valueFrom": {"fieldRef": {"fieldPath": "metadata.uid"}}},
                ],
                "readinessProbe": {"httpGet": {"path": "/health", "port": 8000}},
            }]},
        }
        self.k("apply", "-f", "-", data=json.dumps(pod))
        try:
            self.k("wait", "--for=condition=Ready", f"pod/{name}", "--timeout=120s", timeout=150)
            metadata = json.loads(self.k("get", "pod", name, "-o", "json"))["metadata"]
            with self.route({"name": name, "uid": metadata["uid"]}) as client:
                yield client
        finally:
            self.k("delete", "pod", name, "--wait=true", "--timeout=90s", timeout=120)

    @contextmanager
    def route(self, pod):
        with subprocess.Popen(
            (*self.kube, "port-forward", "--address", "127.0.0.1", f"pod/{pod['name']}", ":8000"),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self.env, creationflags=NO_WINDOW,
        ) as process:
            lines = Queue()

            def read_lines():
                for line in process.stdout:
                    lines.put(line)
                lines.put(None)

            Thread(target=read_lines, daemon=True).start()
            try:
                deadline = time.monotonic() + 30
                while True:
                    try:
                        line = lines.get(timeout=max(0, deadline - time.monotonic()))
                    except Empty:
                        raise RuntimeError(f"No port-forward for {pod['name']}") from None
                    check(line is not None, f"Port-forward exited for {pod['name']}")
                    if match := re.search(r"Forwarding from 127\.0\.0\.1:(\d+)", line):
                        break
                yield PodClient(pod, int(match[1]), self.tokens)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


class PodClient:
    def __init__(self, pod, port, tokens):
        self.pod = pod
        self.url = f"http://127.0.0.1:{port}"
        self.tokens = tokens

    def call(self, path, body=None, *, role="agent", status=200):
        actual, result = self.request(path, body, token=self.tokens[role])
        accepted = (status,) if isinstance(status, int) else status
        check(actual in accepted, f"Unexpected response {actual} from {path} on {self.pod['name']}: {result}")
        check(result["pod"] == self.pod, f"Request did not reach expected pod: {path}")
        return actual, result

    def request(self, path, body=None, *, token=None, method=None):
        request = Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                          headers={"Content-Type": "application/json",
                                   **({"Authorization": f"Bearer {token}"} if token else {})}, method=method)
        try:
            with urlopen(request, timeout=20) as response:
                actual, result = response.status, json.load(response)
        except HTTPError as error:
            with error:
                actual, result = error.code, json.load(error)
        if "pod" in result:
            check(result["pod"] == self.pod, f"Request did not reach expected pod: {path}")
        return actual, result

    def start(self, graph):
        return self.call(f"/start/{graph}", {})[1]["result"]["sessionId"]

    def detail(self, execution):
        return self.call(f"/detail/{execution}")[1]

    def edit(self, execution, revision, amount, *, status=200):
        return self.call(f"/data/{execution}", {"revision": revision, "amount": amount}, status=status)

    def action(self, execution, revision, name, *, role="agent", status=200):
        return self.call(f"/action/{execution}", {"revision": revision, "name": name}, role=role, status=status)


def scenario(lab, full):
    pods = lab.pods()
    check(len(pods) == 2 and pods[0]["uid"] != pods[1]["uid"], "Expected two ready pod UIDs")
    origin, survivor = pods
    evidence = {"origin": origin, "survivor": survivor}
    with ExitStack() as routes:
        b_pod = routes.enter_context(lab.route(survivor))
        with lab.route(origin) as a_pod:
            a = a_pod.start("quote@1")
            a_pod.edit(a, 0, 120)
            original = a_pod.detail(a)["result"]
            observed = b_pod.detail(a)
            check(observed["result"] == original, "Cross-pod state or history differs")
            check(original["graph"] == {"key": "quote", "version": "1"}, "Wrong graph version")
            check(original["revision"] == 1 and observed["calls"] == {}, "A was replayed on read")
            evidence["crossPodRevision"] = original["revision"]
            if not full:
                return evidence
            b = b_pod.start("review@1")
            b_pod.edit(b, 0, 80)
            b_pod.action(b, 1, "triage")
            original_b = b_pod.detail(b)["result"]

        lab.k("delete", "pod", origin["name"], "--wait=true", "--timeout=90s", timeout=120)
        for _ in range(90):
            current = lab.pods()
            replacements = [pod for pod in current if pod["uid"] not in {origin["uid"], survivor["uid"]}]
            if survivor in current and len(replacements) == 1:
                break
            time.sleep(1)
        else:
            raise RuntimeError("The replacement pod did not become ready")
        replacement = replacements[0]
        evidence["replacement"] = replacement
        c_pod = routes.enter_context(lab.route(replacement))
        restored = b_pod.detail(a)
        check(restored["result"] == original, "Survivor restored a different snapshot")
        check(restored["calls"] == {"review": 1}, "A replayed on the surviving pod")
        check(c_pod.detail(a)["calls"] == {}, "A replayed on the replacement pod")
        denied = b_pod.call(f"/detail/{a}", role="stranger", status=404)[1]
        check(denied == {"pod": survivor, "error": "unavailable"}, "Owner denial leaked information")

        b_pod.edit(a, 1, 125)
        baseline = b_pod.detail(a)
        check(baseline["result"]["revision"] == 2 and baseline["result"]["status"] == "WAITING",
              "A was not continued in a mutable wait state")
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(b_pod.edit, a, 2, 130, status=(200, 409))
            second = pool.submit(c_pod.edit, a, 2, 140, status=(200, 409))
            outcomes = [first.result(), second.result()]
        check(sorted(status for status, _ in outcomes) == [200, 409], "Expected unique CAS winner")
        winner = next(body["pod"] for status, body in outcomes if status == 200)
        loser = next(body for status, body in outcomes if status == 409)
        check(loser["actual"] == 3, "Conflict did not identify committed revision")
        after = b_pod.detail(a)
        check(c_pod.detail(a)["calls"].get("calculate") == 1, "Replacement never entered the race")
        check(after["calls"].get("calculate") == 2, "Survivor never entered the race")
        result = after["result"]
        check(result["revision"] == 3 and result["fields"]["amount"] == (130 if winner == survivor else 140),
              "The winning edit was not the sole visible change")
        old_history, new_history = baseline["result"]["history"]["events"], result["history"]["events"]
        check(new_history[:len(old_history)] == old_history, "Earlier history changed")
        committed_events = new_history[len(old_history):]
        check(committed_events and {event["revision"] for event in committed_events} == {3}
              and sum(event["type"] == "field_updated" for event in committed_events) == 1,
              "Race history did not contain exactly one edit")
        denied = b_pod.action(a, 3, "confirm_quote", status=404)[1]
        check(denied["error"] == "unavailable" and b_pod.detail(a)["result"] == result,
              "Agent confirmation altered A")
        _, response = b_pod.action(a, 3, "confirm_quote", role="human")
        check(response["result"]["status"] == "COMPLETED" and response["result"]["revision"] == 4,
              "Human confirmation did not publish revision 4")
        check(c_pod.detail(b)["result"] == original_b, "B changed during operations on A")
        evidence.update(executionA=a, executionB=b, restoredRevision=1, raceRevision=3, raceWinner=winner, conflictPod=loser["pod"],
                        winnerEvents=len(committed_events), confirmedRevision=4, unchangedB=original_b["revision"])
        return evidence


def viewer_checks(lab, client, evidence):
    """Check real authorization and optional traces before starting Chromium."""
    root = "/api/viewer/executions"
    a = evidence["executionA"]
    status, listing = client.request(root, token=lab.viewer_token)
    check(status == 200 and {row["id"] for row in listing["items"]} >= {a, evidence["executionB"]},
          "Viewer did not list both executions")
    check(client.request(root)[0] == 401, "Anonymous viewer access was accepted")
    check(client.request(root, token=lab.viewer_token, method="POST")[0] == 405,
          "Viewer unexpectedly accepts writes")
    status, other = client.request(root, token=lab.viewer_stranger_token)
    check(status == 200 and not other["items"], "Another owner can list executions")
    check(client.request(f"{root}/{a}", token=lab.viewer_stranger_token)[0] == 404,
          "Another owner can read execution A")
    status, detail = client.request(f"{root}/{a}", token=lab.viewer_token)
    check(status == 200 and detail["revision"] == evidence["confirmedRevision"], "Wrong viewer revision")
    fields = {field["ref"]["key"]: field["value"] for field in detail["fields"]}
    check({"amount", "premium"} <= fields.keys() and "confirmed_by" not in fields,
          "Viewer returned incorrect authorized fields")

    deadline = time.monotonic() + 30
    while True:
        status, activity = client.request(f"{root}/{a}/activity?limit=100", token=lab.viewer_token)
        check(status == 200, "Viewer activity endpoint failed")
        rows = activity["items"]
        if any(row["type"] == "attempt" and row["outcome"] == "conflict" for row in rows):
            break
        check(time.monotonic() < deadline, "Conflict trace did not arrive")
        time.sleep(0.25)

    with lab.viewer_variant(enabled=True, traces=False) as no_traces:
        status, activity = no_traces.request(f"{root}/{a}/activity?limit=100", token=lab.viewer_token)
        check(status == 200 and activity["traceState"] == "disabled", "Trace-off mode was not reported")
        check(activity["items"] and all(row["type"] == "committed" for row in activity["items"]),
              "Committed events were unavailable without traces")
    with lab.viewer_variant(enabled=False, traces=False) as disabled:
        check(disabled.request(root, token=lab.viewer_token)[0] == 404, "Disabled viewer route is still mounted")
    return {"viewerPod": client.pod, "authorizedFields": sorted(fields), "foreignOwnerDenied": True,
            "readOnly": True, "traceOffHistory": True, "viewerDisabled": True}


def viewer_environment(lab, client, port):
    return {**lab.env, "BAGENTGRAPH_VIEWER_API_URL": client.url,
            "BAGENTGRAPH_VIEWER_TOKEN": lab.viewer_token, "BAGENTGRAPH_VIEWER_PORT": str(port)}


def node_executable():
    node = shutil.which("node")
    check(node is not None, "Node.js is required for the viewer scenario")
    return node


def live_browser_test(lab, client, evidence, *, port, screenshots):
    cli = FRONTEND / "node_modules" / "@playwright" / "test" / "cli.js"
    check(cli.is_file(), "Install the frontend dependencies and Playwright Chromium before running the viewer")
    environment = {
        **viewer_environment(lab, client, port), "BAGENTGRAPH_LIVE_EVIDENCE": json.dumps(evidence),
        "BAGENTGRAPH_LIVE_STRANGER_TOKEN": lab.viewer_stranger_token,
    }
    if screenshots:
        environment["BAGENTGRAPH_SCREENSHOTS_DIR"] = str(screenshots.resolve())
    print("Running Chromium against the surviving pod and PostgreSQL", flush=True)
    subprocess.run((node_executable(), str(cli), "test", "--config", "playwright.viewer.config.ts", "live.spec.ts"),
                   cwd=FRONTEND, env=environment, check=True, timeout=180, creationflags=NO_WINDOW)


@contextmanager
def keep_viewer(lab, client, evidence, *, port):
    vite = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
    check(vite.is_file(), "Install the frontend dependencies before starting the viewer")
    process = subprocess.Popen(
        (node_executable(), str(vite), "--host", "127.0.0.1", "--port", str(port), "--strictPort"),
        cwd=FRONTEND, env=viewer_environment(lab, client, port), creationflags=NO_WINDOW,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 30
        while True:
            check(process.poll() is None, "The viewer server exited before becoming ready")
            try:
                with urlopen(f"{base}/api/viewer/executions", timeout=2) as response:
                    result = json.load(response)
                check(result["pod"] == client.pod, "The viewer proxy reached the wrong pod")
                break
            except (OSError, ValueError):
                check(time.monotonic() < deadline, "The viewer proxy did not become ready")
                time.sleep(0.25)
        print(f"Viewer available at {base}/viewer.html?execution={evidence['executionA']}", flush=True)
        yield process
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=("cross-pod", "full", "viewer"), required=True)
    parser.add_argument("--screenshots-dir", type=Path, help="Save Chromium viewer screenshots in this directory")
    parser.add_argument("--keep-open", action="store_true", help="Keep the viewer and its isolated lab running")
    parser.add_argument("--viewer-port", type=int, default=4174, help="Loopback port for Chromium and the viewer")
    args = parser.parse_args()
    if args.scenario != "viewer" and (args.screenshots_dir or args.keep_open):
        parser.error("--screenshots-dir and --keep-open require --scenario viewer")
    if not 1 <= args.viewer_port <= 65535:
        parser.error("--viewer-port must be between 1 and 65535")
    with TemporaryDirectory(prefix="bagentgraph-kind-") as directory:
        lab = Laboratory(directory)
        try:
            lab.provision(viewer=args.scenario == "viewer")
            evidence = scenario(lab, args.scenario != "cross-pod")
            if args.scenario == "viewer":
                with lab.route(evidence["survivor"]) as client:
                    evidence["viewerChecks"] = viewer_checks(lab, client, evidence)
                    live_browser_test(lab, client, evidence, port=args.viewer_port, screenshots=args.screenshots_dir)
                    print(json.dumps({"scenario": args.scenario, **evidence}, indent=2), flush=True)
                    if args.keep_open:
                        with keep_viewer(lab, client, evidence, port=args.viewer_port) as process:
                            print("Press Ctrl+C to stop the viewer and remove the lab.", flush=True)
                            try:
                                while process.poll() is None:
                                    time.sleep(1)
                            except KeyboardInterrupt:
                                pass
                            check(process.poll() is None, "The viewer server stopped unexpectedly")
                return
            print(json.dumps({"scenario": args.scenario, **evidence}, indent=2))
        finally:
            lab.close()


if __name__ == "__main__":
    main()
