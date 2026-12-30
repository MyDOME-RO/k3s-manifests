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

Each volume server has a 12 GiB disk and 20 volume slots of up to 1 GiB
(`maxVolumes`). Every PVC gets its own volumes, and with `002` replication
every server holds a copy. Slots can exceed the disk size, so keep the sum of
SeaweedFS PVC requests at about 10 GiB or less, or enlarge the disks first.
"No writable volumes and no free volumes left" means the slots are exhausted;
check with `volume.list` in `weed shell`.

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
