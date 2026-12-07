#!/usr/bin/env bash
# Publish only the run-qualified canary tags; no deployment or fleet tag updates.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
artifact=$(realpath "${1:?expected same-run artifact directory}")
proof=$(realpath -m "${2:?expected proof directory}")
readonly TALOS_VERSION=v1.14.2
readonly release=7.2.15-kata-restricted-procfs
source "$root/scripts/stock-nested-profile.sh"
repo=$STOCK_NESTED_REPO
# Preserve the FR-1 diagnostic-matched #31 extension, not Factory Kata.
readonly base="$repo@sha256:6c93e9eb0a4be192bafb7ff2603625170b2c1b09f58010c606aba34384323589"
tag="$TALOS_VERSION-kata-stargz-gvisor-procfs-72-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
ordinary_path=usr/local/share/kata-containers/vmlinux.container
path=usr/local/share/kata-containers/vmlinux.procfs-72.container
# Read back independently from the pinned #31 amd64 extension.
readonly ordinary=eb665f9d86c66786567081303b1462912a06cb95ec4e9a66296541742e1db56e
[[ "${GITHUB_SHA:?}" =~ ^[0-9a-f]{40}$ ]]
scratch=$(mktemp -d "${RUNNER_TEMP:?}/kata-procfs-72.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
cd "$scratch"
(
  cd "$artifact"
  printf 'source_revision=%s\nkernel_release=%s\n' "$GITHUB_SHA" "$release" | cmp - BUILD
  sha256sum vmlinux.container kernel.config | cmp - SHA256SUMS
)
elf=$(sha256sum "$artifact/vmlinux.container" | cut -d' ' -f1)
config=$(sha256sum "$artifact/kernel.config" | cut -d' ' -f1)
crane export "$base" - | tar -xOf - "rootfs/$ordinary_path" > ordinary.elf
printf '%s  %s\n' "$ordinary" ordinary.elf | sha256sum -c -
# Append exactly one new file, leaving the full #31 Kata layer chain intact.
install -D -m 0644 "$artifact/vmlinux.container" "layer/rootfs/$path"
tar --format=gnu --owner=0 --group=0 --numeric-owner --mtime=@0 -C layer -cf addon.tar "rootfs/$path"
extension_tag="$repo:kata-$tag"
crane append --platform linux/amd64 --base "$base" --new_layer addon.tar --new_tag "$extension_tag" > extension.ref
extension="$repo@$(crane digest "$extension_tag")"
test "$(cat extension.ref)" = "$extension"
crane config "$extension" | jq -S 'del(.rootfs,.history)' > extension.config
crane config "$base" | jq -S 'del(.rootfs,.history)' | cmp extension.config -
crane manifest "$base" > base.json
layer=$(crane manifest "$extension" | jq -er --slurpfile base base.json '
  select(.layers[:-1] == $base[0].layers) | .layers[-1].digest')
crane blob "$repo@$layer" > pulled.tar
test "$(tar -tf pulled.tar)" = "rootfs/$path"
test "$(tar -xOf pulled.tar "rootfs/$path" | sha256sum | cut -d' ' -f1)" = "$elf"
# Isolated build runner only. Preserve the stock FR-1 host composition.
mkdir installer
sudo modprobe loop
docker run --rm --privileged -v "$PWD/installer:/out" "$STOCK_NESTED_IMAGER" installer \
  --base-installer-image "$STOCK_NESTED_INSTALLER_BASE" \
  --extra-kernel-arg kvm_amd.nested=1 \
  --system-extension-image "$extension" --system-extension-image "$STOCK_NESTED_STARGZ" \
  --system-extension-image "$STOCK_NESTED_GVISOR"
uki=usr/install/amd64/vmlinuz.efi
crane export - - < installer/installer-amd64.tar | tar -xOf - "$uki" > installer.efi
verify=(python3 "$root/scripts/verify-restricted-procfs-uki.py")
"${verify[@]}" installer.efi "$ordinary" "$elf" "$artifact/kernel.config"
crane push --image-refs installer.ref installer/installer-amd64.tar "$repo:$tag"
installer="$repo@$(crane digest "$repo:$tag")"
test "$(cat installer.ref)" = "$installer"
crane export "$installer" - | tar -xOf - "$uki" > readback.efi
cmp installer.efi readback.efi
mkdir -p "$proof"
"${verify[@]}" readback.efi "$ordinary" "$elf" "$artifact/kernel.config" | tee "$proof/readback.txt"
cp "$artifact/"{BUILD,SHA256SUMS,kernel.config} "$proof/"
jq -n --arg source "$GITHUB_SHA" --arg run "$GITHUB_RUN_ID" --arg attempt "$GITHUB_RUN_ATTEMPT" \
  --arg version "$TALOS_VERSION" --arg release "$release" --arg installer "$installer" --arg tag "$repo:$tag" \
  --arg uki "$(sha256sum readback.efi | cut -d' ' -f1)" --arg extension "$extension" --arg base "$base" \
  --arg stargz "$STOCK_NESTED_STARGZ" --arg gvisor "$STOCK_NESTED_GVISOR" --arg imager "$STOCK_NESTED_IMAGER" \
  --arg installer_base "$STOCK_NESTED_INSTALLER_BASE" --arg ordinary "$ordinary" --arg elf "$elf" \
  --arg config "$config" --arg ordinary_path "$ordinary_path" --arg canary_path "$path" \
  '{source_sha:$source,run_id:$run,run_attempt:$attempt,talos_version:$version,installer:$installer,tag:$tag,
    uki_sha256:$uki, inputs:{imager:$imager,installer_base:$installer_base,kata_base:$base},
    extensions:{kata:$extension,stargz:$stargz,gvisor:$gvisor},
    ordinary_guest:{path:$ordinary_path,sha256:$ordinary},
    restricted_guest:{path:$canary_path,release:$release,sha256:$elf,resolved_config_sha256:$config}}' > "$proof/receipt.json"
{
  printf '### Isolated FR-1 canary installer (registry readback verified)\n\n```json\n'
  cat "$proof/receipt.json"
  printf '```\n'
} >> "${GITHUB_STEP_SUMMARY:?}"
