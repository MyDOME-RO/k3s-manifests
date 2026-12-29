import json
import os
import ssl
import subprocess
import time
import urllib.request
from pathlib import Path

from backup_common import DATA, PREVIOUS, STAGING, database_env, validate_data_archive, validate_dump, verify


class Recovery:
    def __init__(self):
        service_account = Path("/var/run/secrets/kubernetes.io/serviceaccount")
        self.token = (service_account / "token").read_text().strip()
        self.context = ssl.create_default_context(cafile=str(service_account / "ca.crt"))
        self.states = []
        self.maintenance_started = False

    def api(self, method, path, body=None):
        headers = {"Authorization": f"Bearer {self.token}"}
        if body is not None:
            headers["Content-Type"] = "application/merge-patch+json" if method == "PATCH" else "application/json"
        request = urllib.request.Request(
            "https://kubernetes.default.svc" + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers=headers, method=method,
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
        print(f"Previous suspend state for {path.rsplit('/', 1)[-1]}: {previous}", flush=True)
        self.states.append((path, {"spec": {"suspend": previous}}))
        self.maintenance_started = True
        self.api("PATCH", path, {"spec": {"suspend": True}})
        if "/cronjobs/" not in path:
            self.wait(
                lambda: not any(
                    condition["type"] == "Reconciling" and condition["status"] == "True"
                    for condition in self.api("GET", path).get("status", {}).get("conditions", [])
                ),
                f"Reconciliation did not stop for {path}",
            )

    def backups_finished(self):
        jobs = self.api("GET", "/apis/batch/v1/namespaces/vaultwarden/jobs")["items"]
        return not any(
            any(owner.get("name") == "vaultwarden-backup" for owner in job["metadata"].get("ownerReferences", []))
            and not any(
                condition["type"] in ("Complete", "Failed") and condition["status"] == "True"
                for condition in job.get("status", {}).get("conditions", [])
            )
            for job in jobs
        )

    def execute(self):
        verify(STAGING)
        validate_dump(STAGING / "database.dump")
        validate_data_archive(STAGING / "data.tar.gz")
        if (DATA / PREVIOUS).exists() or (DATA / PREVIOUS).is_symlink():
            raise RuntimeError("Previous restore data exists; resolve it before restoring again")
        env = database_env()

        self.pause("/apis/kustomize.toolkit.fluxcd.io/v1/namespaces/flux-system/kustomizations/flux-system")
        self.pause("/apis/kustomize.toolkit.fluxcd.io/v1/namespaces/flux-system/kustomizations/vaultwarden")
        self.pause("/apis/batch/v1/namespaces/vaultwarden/cronjobs/vaultwarden-backup")
        self.wait(self.backups_finished, "Running backup jobs did not finish", seconds=3600)
        deployment_path = "/apis/apps/v1/namespaces/vaultwarden/deployments/vaultwarden"
        deployment = self.api("GET", deployment_path)
        replicas = deployment["spec"].get("replicas", 1)
        print(f"Previous Vaultwarden replica count: {replicas}", flush=True)
        self.states.append((deployment_path, {"spec": {"replicas": replicas}}))
        self.api("PATCH", deployment_path, {"spec": {"replicas": 0}})
        self.wait(
            lambda: not self.api(
                "GET", "/api/v1/namespaces/vaultwarden/pods?labelSelector=app.kubernetes.io%2Fname%3Dvaultwarden"
            )["items"],
            "Vaultwarden pods did not stop",
        )
        connections = subprocess.run(
            ["psql", "-At", "-v", "ON_ERROR_STOP=1", "-c",
             "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid();"],
            env=env, check=True, capture_output=True, text=True, timeout=30,
        )
        if connections.stdout.strip() != "0":
            raise RuntimeError("Other database clients are connected; restore refused")

        previous = DATA / PREVIOUS
        previous.mkdir(mode=0o700)
        for path in DATA.iterdir():
            if path.name != PREVIOUS:
                path.rename(previous / path.name)
        subprocess.run(
            ["tar", "-xzf", str(STAGING / "data.tar.gz"), "-C", str(DATA), "--same-owner"],
            check=True, timeout=1800,
        )
        subprocess.run(
            ["pg_restore", "--clean", "--if-exists", "--single-transaction", "--no-owner",
             "--no-acl", "--exit-on-error", "--dbname=vaultwarden", str(STAGING / "database.dump")],
            env=env, check=True, timeout=1800,
        )
        subprocess.run(["psql", "-v", "ON_ERROR_STOP=1", "-c", "ANALYZE;"], env=env, check=True, timeout=120)
        print("Database and data restored", flush=True)

    def resume(self):
        for path, state in reversed(self.states):
            self.api("PATCH", path, state)
            if state["spec"].get("replicas", 0):
                replicas = state["spec"]["replicas"]

                def available():
                    deployment = self.api("GET", path)
                    status = deployment.get("status", {})
                    return (
                        status.get("observedGeneration", 0) >= deployment["metadata"]["generation"]
                        and status.get("availableReplicas", 0) >= replicas
                    )

                self.wait(available, "Vaultwarden did not become available")
            print(f"Restored maintenance state: {path.rsplit('/', 1)[-1]}", flush=True)

    def run(self):
        lock_path = "/apis/coordination.k8s.io/v1/namespaces/vaultwarden/leases"
        self.api("POST", lock_path, {
            "apiVersion": "coordination.k8s.io/v1", "kind": "Lease",
            "metadata": {"name": "vaultwarden-restore-lock"},
            "spec": {"holderIdentity": os.environ["HOSTNAME"]},
        })
        try:
            self.execute()
            self.resume()
        except Exception:
            if self.maintenance_started:
                print("Restore failed: maintenance state and lock retained for manual recovery", flush=True)
            else:
                self.api("DELETE", lock_path + "/vaultwarden-restore-lock")
            raise
        self.api("DELETE", lock_path + "/vaultwarden-restore-lock")


if __name__ == "__main__":
    Recovery().run()
