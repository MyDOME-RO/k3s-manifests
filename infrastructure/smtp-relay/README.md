# SMTP relay

Flux deploys two relay replicas and decrypts `secret.sops.yaml` with
`flux-system/sops-age`. The `smtp-upstream` Secret must contain `username` and
`password`. Rotate it with SOPS, then restart the deployment so the relay
rebuilds its runtime configuration:

```sh
kubectl -n smtp-relay rollout restart deployment/smtp-relay
```

Clients connect to `smtp-relay.smtp-relay.svc.cluster.local:25` without TLS or
authentication. Only namespaces labeled `smtp-relay-access: "true"` are
allowed by the ingress NetworkPolicy; this restriction requires a working
NetworkPolicy implementation. Every pod in an approved namespace can use the
relay. Internal traffic, including email contents, is unencrypted and may be
intercepted by parties with network access. The relay authenticates to
`smtp.zoho.eu:587` using STARTTLS with certificate verification and forces the
upstream username as both the envelope sender and the visible From header.

The relay does not queue mail. If the upstream server rejects a message or is
unavailable, the client must retry. The health checks verify only the local
SMTP listener, not upstream connectivity, credentials or message delivery.
After deployment, verify an end-to-end message to an authorized mailbox and
check delivery and relay logs. Avoid enabling verbose SMTP logs containing
credentials or message contents.
