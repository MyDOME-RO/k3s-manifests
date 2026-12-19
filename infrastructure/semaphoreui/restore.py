import json
import os
import re
import signal
import ssl
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path


class Recovery:
    def __init__(self):
        self.token = Path("/var/run/secrets/kubernetes.io/serviceaccount/token").read_text()
        self.context = ssl.create_default_context(
            cafile="/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
        )
        self.base = "https://kubernetes.default.svc"
        self.states = []

    def api(self, method, path, body=None):
        headers = {"Authorization": f"Bearer {self.token}"}
        if body is not None:
            headers["Content-Type"] = "application/merge-patch+json" if method == "PATCH" else "application/json"
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers=headers,
            method=method,
        )
        with urllib.request.urlopen(request, context=self.context, timeout=30) as response:
            return json.load(response)

    def wait(self, predicate, description, seconds=300):
        deadline = time.monotonic() + seconds
        while not predicate():
            if time.monotonic() >= deadline:
                raise TimeoutError(description)
            time.sleep(5)

    def pause(self, path):
        resource = self.api("GET", path)
        previous = resource["spec"].get("suspend", False)
        self.states.append((path, {"spec": {"suspend": previous}}))
        self.api("PATCH", path, {"spec": {"suspend": True}})
        if "/cronjobs/" not in path:
            self.wait(
                lambda: not any(
                    condition["type"] == "Reconciling" and condition["status"] == "True"
                    for condition in self.api("GET", path).get("status", {}).get("conditions", [])
                ),
                f"Reconciliation did not stop for {path}",
            )

    def execute(self):
        directory = Path("/backups/k3s-postgresql-master/sempahoreui")
        archives = sorted(
            path for path in directory.iterdir()
            if path.is_file() and re.fullmatch(r"semaphoreui-[0-9]{8}T[0-9]{6}Z\.dump", path.name)
        )
        if not archives:
            raise RuntimeError("No completed backup found on NFS")
        archive = archives[-1]
        print(f"Selected backup: {archive.name}", flush=True)
        subprocess.run(["pg_restore", "--file=/dev/null", str(archive)], check=True, timeout=1800)

        self.pause("/apis/kustomize.toolkit.fluxcd.io/v1/namespaces/flux-system/kustomizations/flux-system")
        self.pause("/apis/kustomize.toolkit.fluxcd.io/v1/namespaces/flux-system/kustomizations/semaphoreui")
        self.pause("/apis/helm.toolkit.fluxcd.io/v2/namespaces/semaphore/helmreleases/semaphoreui")
        self.pause("/apis/batch/v1/namespaces/semaphore/cronjobs/semaphoreui-db-backup")
        deployment_path = "/apis/apps/v1/namespaces/semaphore/deployments/semaphoreui"
        deployment = self.api("GET", deployment_path)
        replicas = deployment["spec"].get("replicas", 1)
        self.states.append((deployment_path, {"spec": {"replicas": replicas}}))
        self.api("PATCH", deployment_path, {"spec": {"replicas": 0}})
        labels = deployment["spec"]["selector"]["matchLabels"]
        selector = urllib.parse.urlencode({"labelSelector": ",".join(f"{k}={v}" for k, v in labels.items())})
        self.wait(
            lambda: not self.api("GET", "/api/v1/namespaces/semaphore/pods?" + selector)["items"],
            "Semaphore pods did not stop",
        )

        def backups_finished():
            jobs = self.api("GET", "/apis/batch/v1/namespaces/semaphore/jobs")["items"]
            return not any(
                any(owner["name"] == "semaphoreui-db-backup" for owner in job["metadata"].get("ownerReferences", []))
                and not any(
                    condition["type"] in ("Complete", "Failed") and condition["status"] == "True"
                    for condition in job.get("status", {}).get("conditions", [])
                )
                for job in jobs
            )

        self.wait(backups_finished, "Running backups did not finish")
        connections = subprocess.run(
            ["psql", "-At", "-v", "ON_ERROR_STOP=1", "-c",
             "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid();"],
            check=True, capture_output=True, text=True, timeout=30,
        )
        if connections.stdout.strip() != "0":
            raise RuntimeError("Other database clients are still connected; restore refused")
        print("Restoring production database in one transaction", flush=True)
        subprocess.run(
            ["pg_restore", "--dbname=" + os.environ["PGDATABASE"], "--clean", "--if-exists",
             "--single-transaction", "--no-owner", "--no-acl", "--exit-on-error", str(archive)],
            check=True, timeout=1800,
        )
        subprocess.run(["psql", "-v", "ON_ERROR_STOP=1", "-c", "ANALYZE;"], check=True, timeout=120)
        print("Restore completed", flush=True)

    def resume(self):
        errors = []
        for path, state in reversed(self.states):
            try:
                self.api("PATCH", path, state)
                print(f"Restored maintenance state: {path.rsplit('/', 1)[-1]}", flush=True)
                if "replicas" in state["spec"] and state["spec"]["replicas"]:
                    def available():
                        deployment = self.api("GET", path)
                        status = deployment.get("status", {})
                        return (
                            status.get("observedGeneration", 0) >= deployment["metadata"]["generation"]
                            and status.get("availableReplicas", 0) >= state["spec"]["replicas"]
                        )

                    self.wait(
                        available,
                        "Semaphore did not become available after restart",
                    )
            except Exception as error:
                print(f"Resume failed for {path}: {error}", flush=True)
                errors.append(path)
        if errors:
            raise RuntimeError("Could not resume all resources: " + ", ".join(errors))

    def run(self):
        lock_path = "/apis/coordination.k8s.io/v1/namespaces/semaphore/leases"
        self.api("POST", lock_path, {
            "apiVersion": "coordination.k8s.io/v1", "kind": "Lease",
            "metadata": {"name": "semaphoreui-db-restore-lock"},
            "spec": {"holderIdentity": os.environ["HOSTNAME"]},
        })
        try:
            try:
                self.execute()
            finally:
                self.resume()
        finally:
            self.api("DELETE", lock_path + "/semaphoreui-db-restore-lock")


def terminate(signum, frame):
    raise RuntimeError(f"Recovery interrupted by signal {signum}")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    Recovery().run()
