#!/usr/bin/env python3
"""Build and validate the repository's Kustomize manifests."""

import json
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
KUBERNETES_SCHEMAS = (
    "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/"
    "d1c4696e4196b30341bd6831f1eaead0585ce936/"
    "{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/"
    "{{.ResourceKind}}{{.KindSuffix}}.json"
)
CRD_SCHEMAS = (
    "https://raw.githubusercontent.com/datreeio/CRDs-catalog/"
    "3b743852b824013b4c6f16fbe7668882adb3e9af/"
    "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
)
CRD_SCHEMA_NAME = (
    "io.k8s.apiextensions-apiserver.pkg.apis.apiextensions.v1."
    "CustomResourceDefinition"
)
SOPS_VALUE = re.compile(r"^ENC\[AES256_GCM,data:[^\]]*,iv:[^\]]*,tag:[^\]]*,type:[^\]]+\]$")


def check_secret(document, source):
    if document.get("kind") == "List":
        for item in document.get("items", []):
            if isinstance(item, dict):
                check_secret(item, source)
        return
    if document.get("apiVersion") != "v1" or document.get("kind") != "Secret":
        return
    payloads = [document.get(key) for key in ("data", "stringData") if document.get(key)]
    if not payloads:
        return
    sops = document.get("sops")
    if not isinstance(sops, dict) or not SOPS_VALUE.fullmatch(str(sops.get("mac", ""))):
        raise ValueError(f"Secret payload in {source} is not SOPS-encrypted")
    for payload in payloads:
        if not isinstance(payload, dict) or any(
            not isinstance(value, str) or not SOPS_VALUE.fullmatch(value)
            for value in payload.values()
        ):
            raise ValueError(f"Secret payload in {source} contains unencrypted values")


def tracked_yaml_paths():
    files = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.yaml", "*.yml"],
        cwd=ROOT, check=True, stdout=subprocess.PIPE,
    ).stdout.decode().split("\0")
    return [ROOT / name for name in filter(None, files)]


def check_tracked_secrets():
    for path in tracked_yaml_paths():
        if not path.is_file():
            continue
        with path.open(encoding="utf-8") as source:
            for document in yaml.safe_load_all(source):
                if isinstance(document, dict):
                    check_secret(document, str(path.relative_to(ROOT)))


def prepare_document(document):
    """Normalize server-populated metadata and encrypted Secret payloads."""
    metadata = document.get("metadata")
    if isinstance(metadata, dict) and "creationTimestamp" in metadata and metadata["creationTimestamp"] is None:
        document = document.copy()
        document["metadata"] = {key: value for key, value in metadata.items() if key != "creationTimestamp"}

    if document.get("apiVersion") != "v1" or document.get("kind") != "Secret":
        return document
    if "sops" not in document:
        return document

    document = document.copy()
    document.pop("sops")
    if isinstance(document.get("data"), dict):
        document["data"] = {
            key: "ZW5jcnlwdGVk" if isinstance(value, str) and value.startswith("ENC[") else value
            for key, value in document["data"].items()
        }
    return document


def check_flux_path(document, root):
    if (
        document.get("apiVersion") != "kustomize.toolkit.fluxcd.io/v1"
        or document.get("kind") != "Kustomization"
    ):
        return
    spec = document.get("spec", {})
    source = spec.get("sourceRef", {})
    namespace = source.get("namespace", document.get("metadata", {}).get("namespace"))
    if source.get("kind") != "GitRepository" or source.get("name") != "flux-system":
        return
    if namespace != "flux-system" or "path" not in spec:
        return
    path = spec["path"]
    if not isinstance(path, str) or Path(path).is_absolute():
        raise ValueError(f"Flux Kustomization has invalid local path: {path!r}")
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_dir():
        raise ValueError(f"Flux Kustomization path is missing or outside the repository: {path}")


@contextmanager
def submodule_placeholders(root):
    """Stand in for private submodules that are not checked out, as in CI."""
    created = []
    try:
        gitmodules = root / ".gitmodules"
        if gitmodules.is_file():
            for path in re.findall(r"^\s*path\s*=\s*(.+?)\s*$", gitmodules.read_text(encoding="utf-8"), re.MULTILINE):
                directory = root / path
                if directory.is_dir() and any(directory.iterdir()):
                    continue
                directory.mkdir(parents=True, exist_ok=True)
                placeholder = directory / "kustomization.yaml"
                placeholder.write_text(
                    "apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\n"
                    "configMapGenerator:\n  - name: submodule-placeholder\n",
                    encoding="utf-8",
                )
                created.append(placeholder)
                print(f"Submodule {path} is not checked out; its contents are not validated", flush=True)
        yield
    finally:
        for placeholder in created:
            placeholder.unlink()


def prepare_schemas(temp, openapi_file):
    schema_dir = temp / "schemas"
    schema_path = schema_dir / "apiextensions.k8s.io/customresourcedefinition_v1.json"
    schema_path.parent.mkdir(parents=True)
    with open(openapi_file, encoding="utf-8") as source:
        components = json.load(source)["components"]
    if CRD_SCHEMA_NAME not in components["schemas"]:
        raise ValueError("Kubernetes OpenAPI document has no CRD schema")
    schema_path.write_text(
        json.dumps({"$ref": f"#/components/schemas/{CRD_SCHEMA_NAME}", "components": components}),
        encoding="utf-8",
    )
    cache = temp / "cache"
    cache.mkdir()
    return schema_dir, cache


def validate_resources(documents, schema_dir, cache, kubernetes_version):
    local_schema = str(schema_dir / "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json")
    normalized = "\n---\n".join(json.dumps(prepare_document(doc)) for doc in documents)
    subprocess.run(
        [
            "kubeconform", "-strict", "-summary", "-cache", str(cache),
            "-kubernetes-version", kubernetes_version,
            "-schema-location", local_schema,
            "-schema-location", KUBERNETES_SCHEMAS,
            "-schema-location", CRD_SCHEMAS,
        ],
        input=normalized, text=True, check=True,
    )


def main(openapi_file, kubernetes_version):
    check_tracked_secrets()
    with submodule_placeholders(ROOT), tempfile.TemporaryDirectory(prefix="manifest-validation-") as temp:
        schema_dir, cache = prepare_schemas(Path(temp), openapi_file)
        kustomizations = sorted(
            path for name in ("kustomization.yaml", "kustomization.yml", "Kustomization")
            for path in ROOT.rglob(name)
            if not any(part.startswith(".") for part in path.relative_to(ROOT).parts)
        )
        if not kustomizations:
            raise ValueError("No Kustomize targets found")

        for path in kustomizations:
            directory = path.parent
            print(f"\nValidating {directory.relative_to(ROOT)}", flush=True)
            rendered = subprocess.run(
                ["kubectl", "kustomize", str(directory)],
                check=True, stdout=subprocess.PIPE, text=True,
            ).stdout
            documents = [document for document in yaml.safe_load_all(rendered) if document is not None]
            for document in documents:
                if not isinstance(document, dict):
                    raise ValueError(f"Non-object resource in {directory.relative_to(ROOT)}")
                check_secret(document, str(directory.relative_to(ROOT)))
                check_flux_path(document, ROOT)
            validate_resources(documents, schema_dir, cache, kubernetes_version)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python3 scripts/validate_manifests.py <kubernetes-openapi.json> <kubernetes-version>")
    try:
        main(sys.argv[1], sys.argv[2])
    except (OSError, ValueError, KeyError, yaml.YAMLError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Manifest validation failed: {error}") from error
