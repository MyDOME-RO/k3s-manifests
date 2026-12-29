import unittest

import yaml

from scripts.validate_helm import HelmSafeLoader, chart_requests


class ChartRequestsTests(unittest.TestCase):
    def test_chart_crd_enum_accepts_plain_equals(self):
        rendered = "enum:\n  - =\n  - '!='\n"
        self.assertEqual(list(yaml.load_all(rendered, Loader=HelmSafeLoader)),
                         [{"enum": ["=", "!="]}])

    def test_flux_oci_and_k3s_chart_values_are_preserved(self):
        repository = {
            "apiVersion": "source.toolkit.fluxcd.io/v1", "kind": "HelmRepository",
            "metadata": {"name": "charts", "namespace": "flux-system"},
            "spec": {"type": "oci", "url": "oci://example.com/charts"},
        }
        release = {
            "apiVersion": "helm.toolkit.fluxcd.io/v2", "kind": "HelmRelease",
            "metadata": {"name": "runner", "namespace": "arc-system"},
            "spec": {"chart": {"spec": {"chart": "runner", "version": "1.2.3",
                     "sourceRef": {"kind": "HelmRepository", "name": "charts", "namespace": "flux-system"}}},
                     "values": {"minRunners": 0}},
        }
        chart = {
            "apiVersion": "helm.cattle.io/v1", "kind": "HelmChart",
            "metadata": {"name": "headlamp", "namespace": "kube-system"},
            "spec": {"chart": "headlamp", "version": "1.0", "repo": "https://example.com",
                     "targetNamespace": "headlamp", "valuesContent": "feature:\n  enabled: true\n"},
        }
        requests = chart_requests([repository, release, chart])
        self.assertIn(("runner", "arc-system", "oci://example.com/charts/runner", "1.2.3",
                       None, {"minRunners": 0}), requests)
        self.assertIn(("headlamp", "headlamp", "headlamp", "1.0", "https://example.com",
                       {"feature": {"enabled": True}}), requests)

    def test_external_values_are_rejected(self):
        release = {
            "apiVersion": "helm.toolkit.fluxcd.io/v2", "kind": "HelmRelease",
            "metadata": {"name": "runner", "namespace": "arc-system"},
            "spec": {"valuesFrom": [{"kind": "Secret", "name": "values"}]},
        }
        with self.assertRaises(ValueError):
            chart_requests([release])


if __name__ == "__main__":
    unittest.main()
