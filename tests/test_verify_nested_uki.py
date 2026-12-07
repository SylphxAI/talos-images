from pathlib import Path
import runpy
import unittest

verify_cmdline = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/verify-nested-uki.py"))["verify_cmdline"]


class NestedUKICmdlineTest(unittest.TestCase):
    def test_single_exact_parameter(self):
        self.assertEqual(verify_cmdline(b"quiet kvm_amd.nested=1\0"), "quiet kvm_amd.nested=1")

    def test_missing_duplicate_conflicting_or_malformed_parameter(self):
        for suffix in (b"", b"kvm_amd.nested=0", b"foo=kvm_amd.nested=1", b"kvm_amd.nested=11",
                       b"kvm_amd.nested=1 kvm_amd.nested=1", b"kvm_amd.nested=1 kvm-amd.nested=0",
                       b"kvm_amd.nested=1\0 kvm_amd.nested=0"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                verify_cmdline(b"quiet " + suffix)


class StockNestedInitrdTest(unittest.TestCase):
    @staticmethod
    def entry(name, content):
        fields = [0] * 13
        fields[6], fields[11] = len(content), len(name) + 1
        header = b"070701" + b"".join(f"{n:08x}".encode() for n in fields)
        name_record = header + name.encode() + b"\0"
        return name_record + b"\0" * (-len(name_record) % 4) + content + b"\0" * (-len(content) % 4)

    def test_checks_exact_extension_set_and_core_rootfs(self):
        import hashlib
        import io
        import json
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch

        verifier = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/verify-stock-nested-uki.py"))
        extract = verifier["extract_kata"]
        expected = verifier["FR1_EXTENSIONS"]
        layers = [{"metadata": {"name": name, "version": version}, "image": f"{i}.sqsh"}
                  for i, (name, version) in enumerate(expected.items())]
        # JSON is a YAML subset; stub its loader so the unit test needs no PyYAML.
        def initrd(root, manifest, extra=b""):
            return (self.entry("rootfs.sqsh", root) + self.entry("extensions.yaml", json.dumps({"layers": manifest}).encode()) +
                    b"".join(self.entry(layer["image"], layer["metadata"]["name"].encode()) for layer in manifest) + extra)

        with patch.dict(sys.modules, yaml=SimpleNamespace(safe_load=json.loads)), patch.dict(
            extract.__globals__, FR1_ROOTFS_SHA256=hashlib.sha256(b"stock rootfs").hexdigest()
        ):
            output = io.BytesIO()
            self.assertEqual(extract(initrd(b"stock rootfs", layers), output, expected, True), expected)
            self.assertEqual(output.getvalue(), b"kata-containers")
            for payload in (initrd(b"modified rootfs", layers), initrd(b"stock rootfs", layers[:-1]),
                            initrd(b"stock rootfs", layers, self.entry("3.sqsh", b"unknown extension"))):
                with self.subTest(payload=payload[:20]), self.assertRaises(ValueError):
                    extract(payload, io.BytesIO(), expected, True)


class RestrictedProcfsUKITest(unittest.TestCase):
    def test_requires_both_exact_embedded_guests(self):
        import hashlib
        import tempfile
        from unittest.mock import patch

        verify = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                    "scripts/verify-restricted-procfs-uki.py"))["verify"]
        checks = verify.__globals__["STOCK"]
        osrel, initrd = b'VERSION_ID="v1.14.2"\0\0', b"compressed initrd"
        table = {b".linux": [(0, 0)], b".osrel": [(0, len(osrel))], b".initrd": [(len(osrel), len(initrd))]}
        default = b"quiet kvm_amd.nested=1\0"
        maintenance = b"quiet kvm_amd.nested=1 reset\0"
        cmdline_offset = len(osrel) + len(initrd)
        table[b".cmdline"] = [(cmdline_offset, len(default)),
                              (cmdline_offset + len(default), len(maintenance))]
        ordinary = "usr/local/share/kata-containers/vmlinux.container"
        canary = "usr/local/share/kata-containers/vmlinux.procfs-72.container"
        images = {ordinary: b"stock guest", canary: b"canary guest"}
        good = tuple(hashlib.sha256(images[p]).hexdigest() for p in (ordinary, canary))

        def decompress(args, *, stdout, check):
            if args[0] == "unsquashfs":
                self.assertEqual(Path(args[2]).read_bytes(), b"fake squashfs")
                stdout.write(images[args[3]])
                read.append(args[3])
                return
            self.assertEqual((args[:2], args[2].read_bytes(), check), (["zstd", "-dc"], initrd, True))
            stdout.write(b"initrd")
            stdout.flush()

        def squashfs(data, layer, extensions, strict):
            self.assertTrue(strict)
            self.assertEqual(data[:], b"initrd")
            self.assertEqual(extensions, {"kata-containers": "3.32.0", "stargz-snapshotter": "v0.18.2", "gvisor": "20260831.0"})
            layer.write(b"fake squashfs")

        read = []

        with tempfile.TemporaryDirectory() as work, patch.dict(checks["uki_checks"], sections=lambda _: table), \
             patch.dict(checks, extract_kata=squashfs), patch("subprocess.run", side_effect=decompress), \
             patch.dict(verify.__globals__, verify_guest=lambda elf, _: self.assertEqual(elf.read_bytes(), images[canary])):
            uki = Path(work) / "installer.efi"
            uki.write_bytes(osrel + initrd + default + maintenance)
            verify(uki, *good, canary)
            self.assertEqual(read, [ordinary, canary])
            for i, path in enumerate((ordinary, canary)):
                expected = list(good)
                expected[i] = "0" * 64
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "embedded ELF mismatch"):
                    verify(uki, *expected, canary)
            for first, second in ((default.replace(b"=1", b"=0"), maintenance),
                                  (default, maintenance.replace(b"=1", b"=0"))):
                uki.write_bytes(osrel + initrd + first + second)
                with self.assertRaisesRegex(ValueError, "exactly one kvm_amd.nested=1"):
                    verify(uki, *good, canary)
            uki.write_bytes(osrel.replace(b"1.14.2", b"1.14.1") + initrd)
            with self.assertRaisesRegex(ValueError, "expected Talos v1.14.2"):
                verify(uki, *good, canary)

    def test_binds_config_and_release_to_amd64_elf(self):
        import gzip
        import tempfile
        from unittest.mock import patch

        verify = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                    "scripts/verify-restricted-procfs-uki.py"))["verify_guest"]
        config_bytes = b"CONFIG_SCHED_CORE=y\nCONFIG_PROC_CHILDREN=y\n"
        header = b"\x7fELF\x02\x01" + bytes(10) + b"\x02\x00\x3e\x00"
        release = b"Linux version 7.2.15-kata-restricted-procfs (build@runner)\0"
        payload = b"IKCFG_ST" + gzip.compress(config_bytes) + b"IKCFG_ED"
        with tempfile.TemporaryDirectory() as work, patch("subprocess.run") as run:
            elf, config = (Path(work) / name for name in ("guest.elf", "kernel.config"))
            elf.write_bytes(header + release + payload)
            config.write_bytes(config_bytes)
            verify(elf, config)
            self.assertEqual([call.args[0][-2] for call in run.call_args_list], ["verify-config", "symbols"])
            config.write_bytes(config_bytes.replace(b"=y", b"=n"))
            with self.assertRaisesRegex(ValueError, "differs from resolved .config"):
                verify(elf, config)
            elf.write_bytes(header + release.replace(b"restricted-procfs", b"wrong") + payload)
            with self.assertRaisesRegex(ValueError, "expected Linux version"):
                verify(elf, config)
