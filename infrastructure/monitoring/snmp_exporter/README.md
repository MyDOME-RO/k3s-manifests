# SNMP exporter configuration

Run these commands from the `k3s-manifests` repository root. They require
SOPS, Ruby, and the repository's age private key. See the repository
[SOPS instructions](../../../README.md#secrets-sops--age) for key setup.
The plaintext `snmp-config.yaml` is Git-ignored; keep it private.

## Decrypt and decode

This overwrites the local plaintext configuration:

```sh
export SOPS_AGE_KEY_FILE="$PWD/.sops/age.agekey"
sops decrypt infrastructure/monitoring/snmp_exporter/snmp-config.sops.yaml |
  ruby -ryaml -rbase64 -e '
    secret = YAML.safe_load(STDIN.read)
    config = Base64.strict_decode64(secret.fetch("data").fetch("snmp.yml"))
    File.open(ARGV[0], "wb", 0600) { |file| file.write(config) }
    File.chmod(0600, ARGV[0])
  ' infrastructure/monitoring/snmp_exporter/snmp-config.yaml
```

## Encode and encrypt

After editing the local plaintext configuration, update the encrypted Secret:

```sh
(
  set -euo pipefail
  export SOPS_AGE_KEY_FILE="$PWD/.sops/age.agekey"
  secret=infrastructure/monitoring/snmp_exporter/snmp-config.sops.yaml
  config=infrastructure/monitoring/snmp_exporter/snmp-config.yaml
  tmp=$(mktemp "${TMPDIR:-/tmp}/snmp-secret.XXXXXXXX")
  trap 'rm -f "$tmp"' EXIT

  sops decrypt "$secret" |
    ruby -ryaml -rbase64 -e '
      secret = YAML.safe_load(STDIN.read)
      secret.fetch("data")["snmp.yml"] = Base64.strict_encode64(File.binread(ARGV[0]))
      print YAML.dump(secret)
    ' "$config" |
    sops encrypt --filename-override "$secret" /dev/stdin > "$tmp"
  mv "$tmp" "$secret"
)
```

SOPS uses the repository's `.sops.yaml` rule to encrypt the Secret's `data`
field for the configured age recipient. Only commit the encrypted Secret, not
the plaintext configuration.
