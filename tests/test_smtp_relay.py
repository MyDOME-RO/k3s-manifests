import subprocess
import unittest
from pathlib import Path

import yaml

from scripts.validate_manifests import check_secret


ROOT = Path(__file__).resolve().parents[1]


def render(path):
    output = subprocess.run(
        ["kubectl", "kustomize", str(ROOT / path)],
        check=True, stdout=subprocess.PIPE, text=True,
    ).stdout
    return [document for document in yaml.safe_load_all(output) if document]


def resource(documents, kind, name):
    return next(
        item for item in documents
        if item.get("kind") == kind and item.get("metadata", {}).get("name") == name
    )


class SMTPRelayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.relay = render("infrastructure/smtp-relay")
        cls.vaultwarden = render("applications/vaultwarden")
        cls.namespace = render("applications/vaultwarden/namespace")

    def test_flux_decrypts_relay_and_healthcheck_is_mounted(self):
        documents = [
            item for item in yaml.safe_load_all((ROOT / "clusters/production/infrastructure.yaml").read_text())
            if item
        ]
        flux = resource(documents, "Kustomization", "smtp-relay")
        self.assertEqual(flux["spec"]["path"], "./infrastructure/smtp-relay")
        self.assertEqual(flux["spec"]["decryption"]["secretRef"]["name"], "sops-age")
        secret = resource(self.relay, "Secret", "smtp-upstream")
        check_secret(secret, "smtp relay")
        self.assertEqual(set(secret["stringData"]), {"username", "password"})
        deployment = resource(self.relay, "Deployment", "smtp-relay")
        volumes = deployment["spec"]["template"]["spec"]["volumes"]
        health_volume = next(volume for volume in volumes if volume["name"] == "healthcheck")
        config = resource(self.relay, "ConfigMap", health_volume["configMap"]["name"])
        self.assertIn("healthcheck.sh", config["data"])

    def test_vaultwarden_can_reach_relay_service_through_policy(self):
        deployment = resource(self.vaultwarden, "Deployment", "vaultwarden")
        env = {item["name"]: item.get("value") for item in deployment["spec"]["template"]["spec"]["containers"][0]["env"]}
        service = resource(self.relay, "Service", "smtp-relay")
        self.assertEqual(env["SMTP_HOST"], "smtp-relay.smtp-relay.svc.cluster.local")
        self.assertEqual(int(env["SMTP_PORT"]), service["spec"]["ports"][0]["port"])
        self.assertEqual(env["SMTP_SECURITY"], "off")
        namespace = resource(self.namespace, "Namespace", "vaultwarden")
        policy = resource(self.relay, "NetworkPolicy", "allow-approved-smtp-clients")
        labels = policy["spec"]["ingress"][0]["from"][0]["namespaceSelector"]["matchLabels"]
        self.assertTrue(labels.items() <= namespace["metadata"]["labels"].items())
        relay_deployment = resource(self.relay, "Deployment", "smtp-relay")
        pod_labels = relay_deployment["spec"]["template"]["metadata"]["labels"]
        self.assertTrue(service["spec"]["selector"].items() <= pod_labels.items())
        self.assertTrue(policy["spec"]["podSelector"]["matchLabels"].items() <= pod_labels.items())
        container = relay_deployment["spec"]["template"]["spec"]["containers"][0]
        smtp_port = next(port for port in container["ports"] if port["name"] == service["spec"]["ports"][0]["targetPort"])
        self.assertEqual(policy["spec"]["ingress"][0]["ports"][0]["port"], smtp_port["containerPort"])


if __name__ == "__main__":
    unittest.main()
