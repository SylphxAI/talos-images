#!/usr/bin/env bash
# Publish a host-ops-only Talos installer; never move a production tag.
set -euo pipefail
repo=ghcr.io/sylphxai/talos-installer
tag="v1.14.1-kata-procfs-72-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
base=ghcr.io/siderolabs/kata-containers@sha256:78286ecc928e4aaa2e95deac4cf5d83dbb8776e9136db4616915916a1dff4989
stargz=ghcr.io/siderolabs/stargz-snapshotter@sha256:fc3a523120b38a2bef9af3af811abaf71c7102f3ecab71c92687c95baf3ba74a
imager=ghcr.io/siderolabs/imager@sha256:bb74a5c4fc190997cca0930004978203f1e2e2cd637f4db1f26ef3b2eaef8338
source=b13277a953e314067f8548fb7215fcb0e53edce5
elf=a0c7c1405a116614f037e3e1a7009b8e12c921acb5437e5f94d2d218f0e705e3
old=43701715ae2885f936bbe5c66a2de7c14dc51de7d19412d04833e4bbcf205bd0
path=usr/local/share/kata-containers/vmlinux.procfs-72.container
scratch=$(mktemp -d "${RUNNER_TEMP:?}/kata-procfs-72.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
cd "$scratch"
gh api repos/SylphxAI/talos-images/actions/runs/46587152276 | jq -e --arg sha "$source"   '.head_sha == $sha and .head_branch == "main" and .event == "push" and .status == "completed" and .conclusion == "success" and .run_attempt == 1' >/dev/null
gh api repos/SylphxAI/talos-images/actions/artifacts/15458346284/zip > artifact.zip
printf '%s  %s
' 5021bc0f8be9fa4449afb6c4409abf775a6246e042110dc7d320e1a22ab26e5e artifact.zip | sha256sum -c -
printf 'source_revision=%s
kernel_release=7.2.15-kata-restricted-procfs
' "$source" > BUILD.expected
unzip -p artifact.zip BUILD | cmp BUILD.expected -
mkdir -p "layer/rootfs/${path%/*}"
unzip -p artifact.zip vmlinux.container > "layer/rootfs/$path"
chmod 0644 "layer/rootfs/$path"
printf '%s  %s
' "$elf" "layer/rootfs/$path" | sha256sum -c -
# Append one file to the exact stock userspace, kernel, CRI and metadata.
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
# No in-cluster job or access: this is the isolated artifact build runner.
mkdir installer
sudo modprobe loop
docker run --rm --privileged -v "$PWD/installer:/out" "$imager" installer   --system-extension-image "$extension" --system-extension-image "$stargz"
crane export - - < installer/installer-amd64.tar | tar -xOf - usr/install/amd64/vmlinuz.efi > installer.efi
python3 "$GITHUB_WORKSPACE/scripts/verify-restricted-procfs-uki.py" installer.efi "$old" "$elf" "$path"
crane push --image-refs installer.ref installer/installer-amd64.tar "$repo:$tag"
installer="$repo@$(crane digest "$repo:$tag")"
test "$(cat installer.ref)" = "$installer"
crane export "$installer" - | tar -xOf - usr/install/amd64/vmlinuz.efi | cmp installer.efi -
printf 'DE-1 isolated installer: %s
Kata extension: %s
Ordinary guest ELF: %s
Canary guest ELF: %s (%s)
'   "$installer" "$extension" "$old" "$elf" "$path" | tee -a "${GITHUB_STEP_SUMMARY:?}"
