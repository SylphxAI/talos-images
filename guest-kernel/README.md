# Guest kernel

The x86_64 kernel that Kata build leases boot comes from the pinned Kata source
and config in `build-kernel.sh`, with local fragments:

- `qos.conf` builds in the `prio`, `htb`, `netem` and `flower` traffic-control options
  used by the etcd peer shaper.
- `nested-kvm.conf` builds in AMD and Intel KVM and vhost-net. The guest can
  create its own `/dev/kvm` when its VMM exposes SVM or VMX. This does not pass
  through the host's KVM device or change device permissions in workloads.
  It also builds in core scheduling (`PR_SCHED_CORE`); the guest still needs
  active SMT for the syscall to succeed. This does not change vCPU topology.
- `proc-children.conf` exposes read-only direct child PIDs at
  `/proc/<pid>/task/<tid>/children` for process-tree cleanup. It only requires
  `PROC_FS`, not `EXPERT` or `CHECKPOINT_RESTORE`. It uses the proc mount's PID
  namespace and existing procfs access checks; it does not change isolation policy.

Kata disables kernel modules, so these settings must be built in. The recipe
checks the Kata and Linux source hashes and uses the upstream Kata config and
patches before merging the local fragments. Compiler tools and libraries are
vendored as a fallback for build leases without system packages.

```bash
guest-kernel/build-kernel.sh setup   # merge fragments and check the resulting .config
guest-kernel/build-kernel.sh build   # compile vmlinux
guest-kernel/build-kernel.sh verify  # check .config and linked vmlinux symbols
```

On main pushes the Talos build installs this verified ELF as `vmlinux.container`
at the path already used by Kata. The build summary reports the published Kata
extension digest and the kernel's SHA-256 read back from that image. Match that
hash to the build log's `Verified guest ELF SHA-256` line, which records the
resolved `CONFIG_SCHED_CORE=y` and linked `sched_core_share_pid` checks. These are
artifact checks, not proof that a particular host and Kata lease can boot an
L2 VM.

## Restricted PID-only procfs canary

The production Kata 3.32.0 recipe stays on 6.18.35. The artifact-only
build uses the same Kata configuration fragments with pinned upstream
Linux 7.2.15. It contains [restricted procfs visibility handling](https://github.com/torvalds/linux/commit/05dab768fc2dc7eb9b827201bb39bb5be54bce49),
including the credential check for process network entries and refusal to
change the subset on reconfigure. It does not backport the VFS change by itself
or change guest security configuration, Kata userspace, or any RuntimeClass.

The **Talos v1.14.2 FR-1 restricted procfs canary** workflow runs on relevant
`main` pushes. It uses the v1.14.2 FR-1 Factory pins for the installer base and
Kata, stargz and gVisor. It appends the same-run guest ELF as
`vmlinux.procfs-72.container` alongside the byte-identical ordinary
`vmlinux.container`, without replacing Kata userspace or the selected default
kernel. Both paths are under `/usr/local/share/kata-containers/`.

Use the immutable OCI digest from the workflow receipt, not the run-qualified
`v1.14.2-kata-stargz-gvisor-procfs-72-<run-id>-<attempt>` tag. The receipt binds
the source SHA, run, versions, extension digests, UKI and both ELF hashes, and
the canary's resolved `.config`. Verification before push and against the
pulled installer checks the stock FR-1 rootfs, exact extension set and version,
and the config embedded in the ELF (not exposed via `/proc/config.gz`). It also
checks required ELF symbols including `sched_core_share_pid` and
`proc_tid_children_operations`. For independent readback, export
`usr/install/amd64/vmlinuz.efi` from the exact digest and run
`python3 scripts/verify-restricted-procfs-uki.py` with the UKI, ordinary and
canary SHA-256 hashes, and resolved config from the receipt. The workflow does
not deploy anything or modify production tags.

Boot it only through a separate handler on an isolated DE-1 worker, with the
existing Kata userspace and the same Restricted PSA, seccomp profile, parent
proc masks, credentials and network restrictions as the verifier profile.
Require process-local /proc/self/exe and namespace links, absent parent PIDs
and global proc entries, denied full procfs and mount escalation, and the
full 10/10 offline verifier receipt with a non-setuid launcher that never
falls back to parent/full procfs. This build alone cannot qualify Gate #1.
