#!/usr/bin/env python3
"""Render and validate the Helm charts referenced by repository manifests."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from scripts.validate_manifests import prepare_schemas, tracked_yaml_paths, validate_resources


class HelmSafeLoader(yaml.SafeLoader):
    pass


HelmSafeLoader.add_constructor("tag:yaml.org,2002:value", yaml.constructor.SafeConstructor.construct_yaml_str)


def chart_requests(documents):
    repositories = {}
    for document in documents:
        if document.get("apiVersion") == "source.toolkit.fluxcd.io/v1" and document.get("kind") == "HelmRepository":
            metadata = document["metadata"]
            repositories[(metadata["namespace"], metadata["name"])] = document["spec"]

    requests = []
    for document in documents:
        api, kind = document.get("apiVersion"), document.get("kind")
        metadata, spec = document.get("metadata", {}), document.get("spec", {})
        if api == "helm.cattle.io/v1" and kind == "HelmChart":
            if spec.get("valuesSecrets") or spec.get("set"):
                raise ValueError(f"HelmChart {metadata['name']} has unsupported external or set values")
            values = yaml.safe_load(spec.get("valuesContent", "{}")) or {}
            requests.append((metadata["name"], spec.get("targetNamespace", metadata["namespace"]),
                             spec["chart"], spec["version"], spec["repo"], values))
        elif api == "helm.toolkit.fluxcd.io/v2" and kind == "HelmRelease":
            if spec.get("valuesFrom") or "chart" not in spec:
                raise ValueError(f"HelmRelease {metadata['name']} has unsupported chart or external values")
            chart = spec["chart"]["spec"]
            if chart.get("valuesFiles"):
                raise ValueError(f"HelmRelease {metadata['name']} has unsupported chart values files")
            source = chart["sourceRef"]
            namespace = source.get("namespace", metadata["namespace"])
            if source.get("kind") != "HelmRepository":
                raise ValueError(f"HelmRelease {metadata['name']} requires a HelmRepository")
            repository = repositories[(namespace, source["name"])]
            chart_name = chart["chart"]
            repo_url = repository["url"]
            if repository.get("type") == "oci":
                chart_name = f"{repo_url.rstrip('/')}/{chart_name}"
                repo_url = None
            requests.append((spec.get("releaseName", metadata["name"]),
                             spec.get("targetNamespace", metadata["namespace"]),
                             chart_name, chart["version"], repo_url, spec.get("values", {})))
    if not requests:
        raise ValueError("No Helm charts found")
    return requests


def add_crd_schemas(documents, schema_dir):
    for document in documents:
        if document.get("apiVersion") != "apiextensions.k8s.io/v1" or document.get("kind") != "CustomResourceDefinition":
            continue
        spec = document["spec"]
        for version in spec["versions"]:
            if not version.get("served", True):
                continue
            schema = version.get("schema", {}).get("openAPIV3Schema")
            if not schema:
                raise ValueError(f"CRD {document['metadata']['name']} has no OpenAPI schema")
            target = schema_dir / spec["group"] / f"{spec['names']['kind'].lower()}_{version['name']}.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(schema), encoding="utf-8")


def main(openapi_file, kubernetes_version):
    documents = []
    for path in tracked_yaml_paths():
        if not path.is_file():
            continue
        with path.open(encoding="utf-8") as source:
            documents.extend(doc for doc in yaml.safe_load_all(source) if isinstance(doc, dict))
    requests = chart_requests(documents)
    with tempfile.TemporaryDirectory(prefix="helm-validation-") as temp:
        temp = Path(temp)
        schema_dir, cache = prepare_schemas(temp, openapi_file)
        rendered_charts = []
        for index, (name, namespace, chart, version, repo, values) in enumerate(requests):
            if not isinstance(values, dict):
                raise ValueError(f"Values for Helm chart {name} must be a mapping")
            print(f"\nRendering Helm chart {name} ({chart} {version})", flush=True)
            values_path = temp / f"values-{index}.json"
            values_path.write_text(json.dumps(values), encoding="utf-8")
            command = ["helm", "template", name, chart, "--namespace", namespace, "--version", str(version),
                       "--values", str(values_path), "--kube-version", kubernetes_version, "--include-crds"]
            if repo:
                command.extend(["--repo", repo])
            output = subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout
            rendered = [doc for doc in yaml.load_all(output, Loader=HelmSafeLoader) if doc is not None]
            if not rendered or any(not isinstance(doc, dict) for doc in rendered):
                raise ValueError(f"Helm chart {name} did not render Kubernetes resources")
            rendered_charts.append((name, rendered))
            add_crd_schemas(rendered, schema_dir)
        for name, rendered in rendered_charts:
            print(f"\nValidating Helm chart {name}", flush=True)
            validate_resources(rendered, schema_dir, cache, kubernetes_version)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python3 -m scripts.validate_helm <kubernetes-openapi.json> <kubernetes-version>")
    try:
        main(sys.argv[1], sys.argv[2])
    except (OSError, ValueError, KeyError, yaml.YAMLError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Helm validation failed: {error}") from error
