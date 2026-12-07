#!/usr/bin/env python3
"""Read both ELF hashes and the exact canary config back from the FR-1 UKI."""

import argparse
import gzip
import hashlib
import mmap
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile


SCRIPTS = Path(__file__).resolve().parent
STOCK = runpy.run_path(str(SCRIPTS / "verify-stock-nested-uki.py"))
require = STOCK["require"]
VERSION = "v1.14.2"
RELEASE = "7.2.15-kata-restricted-procfs"
KATA_DIR = "usr/local/share/kata-containers"
ORDINARY = f"{KATA_DIR}/vmlinux.container"
CANARY = f"{KATA_DIR}/vmlinux.procfs-72.container"


def verify_guest(elf, config):
    with elf.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        require(data[:6] == b"\x7fELF\x02\x01" and data[16:20] == b"\x02\x00\x3e\x00",
                "expected an executable little-endian amd64 ELF")
        require(data.find(f"Linux version {RELEASE} (".encode()) >= 0,
                f"expected Linux version {RELEASE}")
        # The marker strings can occur separately in debug data; select only
        # the kernel's gzip payload, as scripts/extract-ikconfig does.
        marker = b"IKCFG_ST\x1f\x8b\x08"
        start = data.find(marker)
        require(start >= 0 and data.find(marker, start + len(marker)) == -1,
                "expected exactly one embedded IKCONFIG payload")
        end = data.find(b"IKCFG_ED", start)
        require(end >= 0, "unterminated embedded IKCONFIG payload")
        require(gzip.decompress(data[start + 8:end]) == config.read_bytes(),
                "embedded IKCONFIG differs from resolved .config")
    builder = SCRIPTS.parent / "guest-kernel" / "build-kernel.sh"
    subprocess.run(["env", "GUEST_KERNEL_PROFILE=restricted-procfs", "bash", builder,
                    "verify-config", config], check=True)
    subprocess.run(["bash", builder, "symbols", elf], check=True)
    print(f"Canary release {RELEASE}; exact embedded config SHA-256 "
          f"{hashlib.sha256(config.read_bytes()).hexdigest()} (CONFIG_SCHED_CORE=y, CONFIG_PROC_CHILDREN=y)")


def verify(uki_path, ordinary_hash, canary_hash, config):
    with tempfile.TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        compressed = tmp / "initrd.zst"
        with uki_path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as uki:
            sections = STOCK["uki_checks"]["sections"](uki)
            for name in (b".linux", b".osrel", b".initrd"):
                require(len(sections.get(name, [])) == 1, f"missing or duplicate {name!r}")
            offset, size = sections[b".osrel"][0]
            osrel = uki[offset:offset + size].rstrip(b"\0").decode()
            version = [line for line in osrel.splitlines() if line.startswith("VERSION_ID=")]
            require(version in ([f"VERSION_ID={VERSION}"], [f'VERSION_ID="{VERSION}"']),
                    f"expected Talos {VERSION}")
            STOCK["verify_cmdlines"]("FR-1 canary installer", uki, sections)
            offset, size = sections[b".initrd"][0]
            with compressed.open("wb") as out, memoryview(uki) as view:
                out.write(view[offset:offset + size])

        layer = tmp / "kata.sqsh"
        with tempfile.TemporaryFile() as initrd:
            subprocess.run(["zstd", "-dc", compressed], stdout=initrd, check=True)
            with mmap.mmap(initrd.fileno(), 0, access=mmap.ACCESS_READ) as data, layer.open("wb") as out:
                versions = STOCK["extract_kata"](data, out, STOCK["FR1_EXTENSIONS"], True)
        require(ordinary_hash != canary_hash, "ordinary and canary must be distinct")
        for name, digest in ((ORDINARY, ordinary_hash), (CANARY, canary_hash)):
            elf = tmp / "guest.elf"
            with elf.open("wb") as out:
                subprocess.run(["unsquashfs", "-cat", layer, name], stdout=out, check=True)
            with elf.open("rb") as file:
                actual = hashlib.file_digest(file, "sha256").hexdigest()
            require(actual == digest, f"embedded ELF mismatch: {name} ({actual})")
            print(f"{name} SHA-256: {actual}")
            if name == CANARY:
                verify_guest(elf, config)
        print(f"Talos {VERSION}; extensions: {versions}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("uki", type=Path)
    parser.add_argument("ordinary_sha256")
    parser.add_argument("canary_sha256")
    parser.add_argument("resolved_config", type=Path)
    args = parser.parse_args()
    try:
        verify(args.uki, args.ordinary_sha256, args.canary_sha256, args.resolved_config)
    except (ValueError, KeyError, TypeError, struct.error, OSError, EOFError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"restricted procfs UKI verification failed: {error}\n")
