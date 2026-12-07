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

The **Kata restricted procfs canary ELF** workflow produces only the x86_64
ELF, config, hashes, and source/release identity as an Actions artifact. It
does not deploy anything. Match the GitHub run SHA,
SHA256SUMS, and guest release 7.2.15-kata-restricted-procfs before recording
any boot evidence.

Boot it only through a separate handler on an isolated DE-1 worker, with the
existing Kata userspace and the same Restricted PSA, seccomp profile, parent
proc masks, credentials and network restrictions as the verifier profile.
Require process-local /proc/self/exe and namespace links, absent parent PIDs
and global proc entries, denied full procfs and mount escalation, and the
full 10/10 offline verifier receipt with a non-setuid launcher that never
falls back to parent/full procfs. This build alone cannot qualify Gate #1.

Manual dispatch packages the exact ELF beside the untouched ordinary Kata
kernel in a separately tagged DE-1 Talos v1.14.1 installer. It verifies both
ELFs in the installer and pulls back the published digest. This installer is
for a single isolated worker under host-ops custody, never the fleet.
