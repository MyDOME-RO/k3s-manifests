import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.validate_manifests import (check_flux_path, check_secret, check_tracked_secrets, prepare_document,
                                        submodule_placeholders)


class SecretTests(unittest.TestCase):
    def test_plaintext_and_base64_secret_payloads_fail(self):
        for field in ("data", "stringData"):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    check_secret({"apiVersion": "v1", "kind": "Secret", field: {"key": "c2VjcmV0"}}, "test")

    def test_sops_secret_rejects_mixed_plaintext(self):
        encrypted = "ENC[AES256_GCM,data:a,iv:b,tag:c,type:str]"
        secret = {"apiVersion": "v1", "kind": "Secret", "sops": {"mac": encrypted},
                  "stringData": {"encrypted": encrypted}}
        check_secret(secret, "test")
        secret["stringData"]["plaintext"] = "value"
        with self.assertRaises(ValueError):
            check_secret(secret, "test")

    def test_nested_list_secret_is_checked(self):
        resource = {"kind": "List", "items": [
            {"apiVersion": "v1", "kind": "Secret", "stringData": {"key": "value"}}
        ]}
        with self.assertRaises(ValueError):
            check_secret(resource, "test")

    def test_tracked_secret_not_referenced_by_kustomize_is_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "unreferenced.yaml"
            path.write_text("apiVersion: v1\nkind: Secret\nstringData:\n  key: plaintext\n")
            with patch("scripts.validate_manifests.ROOT", root), \
                    patch("scripts.validate_manifests.tracked_yaml_paths", return_value=[path]):
                with self.assertRaises(ValueError):
                    check_tracked_secrets()


class PrepareDocumentTests(unittest.TestCase):
    def test_null_creation_timestamp_is_omitted_without_mutating_input(self):
        resource = {"apiVersion": "v1", "kind": "ConfigMap",
                    "metadata": {"name": "example", "creationTimestamp": None}}
        result = prepare_document(resource)
        self.assertEqual(result["metadata"], {"name": "example"})
        self.assertIsNone(resource["metadata"]["creationTimestamp"])

    def test_non_null_creation_timestamp_is_preserved(self):
        resource = {"metadata": {"creationTimestamp": "invalid"}}
        self.assertEqual(prepare_document(resource), resource)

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


class SubmodulePlaceholderTests(unittest.TestCase):
    def test_only_missing_submodules_get_a_temporary_kustomization(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".gitmodules").write_text(
                '[submodule "a"]\n\tpath = absent\n[submodule "b"]\n\tpath = present\n')
            (root / "absent").mkdir()
            (root / "present").mkdir()
            (root / "present" / "file").write_text("real")
            with submodule_placeholders(root):
                self.assertTrue((root / "absent" / "kustomization.yaml").is_file())
                self.assertFalse((root / "present" / "kustomization.yaml").exists())
            self.assertEqual(list((root / "absent").iterdir()), [])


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
