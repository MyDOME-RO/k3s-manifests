import tempfile
import unittest
from pathlib import Path

from scripts.validate_manifests import check_flux_path, prepare_document


class PrepareDocumentTests(unittest.TestCase):
    def test_sops_secret_metadata_is_removed_without_mutating_input(self):
        secret = {
            "apiVersion": "v1",
            "kind": "Secret",
            "sops": {"mac": "ENC[encrypted]"},
            "data": {"encrypted": "ENC[encrypted]", "invalid": "not-base64!"},
        }
        result = prepare_document(secret)
        self.assertNotIn("sops", result)
        self.assertEqual(result["data"], {"encrypted": "ZW5jcnlwdGVk", "invalid": "not-base64!"})
        self.assertIn("sops", secret)
        self.assertEqual(secret["data"]["encrypted"], "ENC[encrypted]")

    def test_other_resources_are_not_modified(self):
        resource = {"apiVersion": "v1", "kind": "ConfigMap", "sops": {"unexpected": True}}
        self.assertEqual(prepare_document(resource), resource)


class FluxPathTests(unittest.TestCase):
    def test_local_flux_paths_must_exist_within_the_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "valid").mkdir()
            resource = {
                "apiVersion": "kustomize.toolkit.fluxcd.io/v1",
                "kind": "Kustomization",
                "metadata": {"namespace": "flux-system"},
                "spec": {"sourceRef": {"kind": "GitRepository", "name": "flux-system"}, "path": "./valid"},
            }
            check_flux_path(resource, root)
            for path in ("missing", "../outside", "/tmp"):
                with self.subTest(path=path):
                    resource["spec"]["path"] = path
                    with self.assertRaises(ValueError):
                        check_flux_path(resource, root)

    def test_external_source_is_not_checked_as_a_local_path(self):
        resource = {
            "apiVersion": "kustomize.toolkit.fluxcd.io/v1",
            "kind": "Kustomization",
            "metadata": {"namespace": "flux-system"},
            "spec": {"sourceRef": {"kind": "GitRepository", "name": "external"}, "path": "./missing"},
        }
        check_flux_path(resource, Path("/"))


if __name__ == "__main__":
    unittest.main()
