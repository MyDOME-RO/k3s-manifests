# SeaweedFS

Flux installs SeaweedFS after OpenEBS and node labels, then installs the
SeaweedFS CSI driver. Vaultwarden waits for the CSI HelmRelease. The CSI chart
creates `seaweedfs-storage` with three-copy (`002`) replication and a `Retain`
reclaim policy. Its node and mount DaemonSets must run on every node where a
SeaweedFS volume may be mounted.

The three volume servers and masters use node-local OpenEBS LVM volumes.
The single filer stores metadata on a node-local volume; it is a single point
of failure. Replication does not back up filer metadata or replace backups.
Back up and test recovery of both filer metadata and volume data before use.
Each labeled node needs sufficient free space in `vg_k3s_openebs`.

The CSI mount service uses `OnDelete` updates: follow the upstream CSI driver's
safe rollout instructions when upgrading it, because restarting a mount
service can disrupt active mounts. FUSE and `/var/lib/kubelet` must be
available on workload nodes.

Verify after Flux reconciliation:

```sh
kubectl -n seaweedfs get statefulsets,deployments,daemonsets,pvc
kubectl get storageclass seaweedfs-storage
kubectl -n vaultwarden get pvc vaultwarden-data
```
