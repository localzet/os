"""Dry Secure Boot preview tests; no QEMU, keys, or hardware."""
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))


def source(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


host = source("sb_preview_host", "scripts/qemu-secure-boot-preview.py")
guest = source("sb_preview_guest", "packaging/live/localzet-secure-boot-preview.py")


class Qmp:
    def __init__(self, media):
        self.commands = []
        self.rows, self.nodes = [], []
        for item in media:
            leaf = item.name + "-file"
            common = {"ro": item.read_only, "active": True, "encrypted": False, "backing_file_depth": 0}
            raw = {**common, "node-name": item.name, "drv": "raw",
                   "children": [{"child": "file", "node-name": leaf}]}
            self.rows.append({"qdev": item.frontend, "inserted": raw.copy()})
            self.nodes += [{**common, "node-name": leaf, "drv": "file", "file": str(item.path),
                            "children": []}, raw]
        self.pci = [{"devices": [{"class_info": {"class": 0x0100}}]}]

    def request(self, name):
        self.commands.append(name)
        return {
            "query-status": {"running": False, "status": "prelaunch"},
            "query-block": self.rows, "query-named-block-nodes": self.nodes, "query-pci": self.pci,
        }.get(name)


class SecureBootPreviewTests(unittest.TestCase):
    def test_timeout_serial_stage_is_bounded_and_exact(self):
        self.assertEqual(host.preview_serial_phase([]), 0)
        self.assertEqual(host.preview_serial_phase([None, b"private text"]), 1)
        self.assertEqual(host.preview_serial_phase([host.PREVIEW_READY + b" extra"]), 1)
        self.assertEqual(host.preview_serial_phase([b"boot", host.PREVIEW_READY]), 2)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def variable(self, name, namespace, data, attrs=0x27):
        return self.put(f"sys/firmware/efi/efivars/{name}-{namespace}",
                        struct.pack("<I", attrs) + data)

    def guest_fixture(self):
        self.put("usr/lib/localzet/live-installer-mode", b"none\n")
        self.put("proc/cmdline", b"boot=casper localzet.visual-test=1 cloud-init=disabled BOOT_IMAGE=/casper/vmlinuz")
        self.put("proc/self/mountinfo",
                 b"1 0 0:1 / /sys/firmware/efi/efivars ro - efivarfs efivarfs ro\n"
                 b"2 0 0:2 / /sys/kernel/security ro - securityfs securityfs ro\n")
        self.put("sys/kernel/security/lockdown", b"none [integrity] confidentiality\n")
        self.variable("SecureBoot", guest.GLOBAL, b"\x01", attrs=6)
        self.variable("SetupMode", guest.GLOBAL, b"\x00", attrs=6)
        variables = []
        for idx, (name, guid) in enumerate(guest.KEYS, 1):
            value = bytes([idx]) * 64
            self.variable(name, guid, value)
            variables.append({"name": name, "guid": guid, "attr": 0x27, "data": value.hex()})
        return {"version": 2, "variables": variables}

    def test_db_refusal_classifies_only_fixed_post_stop_states(self):
        trusted = {name: "0" * 64 for name, _ in host.KEYS}
        root = Path("/not-accessed")
        cases = [
            (trusted, "post-stop-varstore-matches-stock"),
            ({**trusted, "db": "1" * 64}, "post-stop-varstore-db-differs"),
            ({**trusted, "PK": "1" * 64}, "post-stop-varstore-other-difference"),
        ]
        for store, expected in cases:
            with patch.object(host, "varstore_keys", return_value=store) as decode:
                self.assertEqual(host.db_refusal_detail(root, trusted), expected)
                decode.assert_called_once_with(root, root / "ovmf-vars.fd", "db-refusal")
        with patch.object(host, "varstore_keys", side_effect=ValueError("not for logs")):
            self.assertEqual(host.db_refusal_detail(root, trusted), "post-stop-varstore-unreadable")

    def test_signature_db_change_reports_only_structural_categories(self):
        def make_list(*records):
            return b"t" * 16 + struct.pack("<III", 28 + 20 * len(records), 0, 20) + b"".join(records)

        a = b"a" * 20
        b = b"b" * 20
        c = b"c" * 20
        baseline = make_list(a, b)
        cases = (
            (baseline, "db-bytes-identical"),
            (make_list(b, a), "db-order-or-grouping-changed"),
            (make_list(a) + make_list(b), "db-order-or-grouping-changed"),
            (make_list(a, b, b), "db-records-added"),
            (make_list(a), "db-records-removed"),
            (make_list(a, c), "db-records-added-and-removed"),
            (baseline[:-1], "db-structure-unreadable"),
            (baseline + b"x", "db-structure-unreadable"),
            (b"t" * 16 + struct.pack("<III", 28, 0, 0), "db-structure-unreadable"),
            (b"t" * 16 + struct.pack("<III", 28, 1, 20), "db-structure-unreadable"),
        )
        for observed, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(host.signature_db_change(baseline, observed), expected)


    def test_guest_observes_runtime_and_host_binds_the_stock_auth_variables(self):
        trusted = host.enrolled_keys(self.guest_fixture())
        evidence = guest.attest(self.root, "7.0.0-30-generic").encode()
        self.assertEqual(host.preview_evidence([host.PREVIEW_READY, evidence], b"7.0.0-30-generic", trusted),
                         "integrity")
        self.assertIsNone(host.preview_evidence([host.PREVIEW_READY], b"7.0.0-30-generic", trusted))
        for lines in ([evidence], [evidence, host.PREVIEW_READY], [host.PREVIEW_READY, evidence, evidence]):
            with self.assertRaisesRegex(host.Refused, "unexpected-preview-evidence-order"):
                host.preview_evidence(lines, b"7.0.0-30-generic", trusted)
        with self.assertRaisesRegex(host.Refused, "^guest-kernel-or-enrollment-mismatch:kernel$"):
            host.preview_evidence([host.PREVIEW_READY, evidence], b"7.0.0-31-generic", trusted)
        with self.assertRaisesRegex(host.Refused, "^guest-kernel-or-enrollment-mismatch:db$"):
            host.preview_evidence([host.PREVIEW_READY, evidence], b"7.0.0-30-generic",
                                  {**trusted, "db": "0" * 64})
        with self.assertRaisesRegex(host.Refused, "^guest-kernel-or-enrollment-mismatch:kernel,db$"):
            host.preview_evidence([host.PREVIEW_READY, evidence], b"7.0.0-31-generic",
                                  {**trusted, "db": "0" * 64})

    def test_guest_fails_closed_on_disabled_setup_audit_mok_lockdown_and_key_shape(self):
        for case in range(7):
            with self.subTest(case=case):
                self.guest_fixture()
                if case == 0:
                    self.variable("SecureBoot", guest.GLOBAL, b"\x00")
                elif case == 1:
                    self.variable("SetupMode", guest.GLOBAL, b"\x01")
                elif case == 2:
                    self.put("sys/kernel/security/lockdown", b"[none] integrity confidentiality\n")
                elif case == 3:
                    self.variable("db", guest.IMAGE_DB, b"\x01" * 64, attrs=7)
                elif case == 4:
                    self.put("proc/self/mountinfo", b"fake ordinary directory\n")
                elif case == 5:
                    audit = self.variable("AuditMode", guest.GLOBAL, b"\x01")
                else:
                    override = self.variable("MokSBStateRT", guest.SHIM, b"\x00")
                with self.assertRaises(guest.Unproven):
                    guest.attest(self.root, "7.0.0-30-generic")
                if case == 5:
                    audit.unlink()
                if case == 6:
                    override.unlink()

    def test_stock_decode_requires_all_authenticated_roles_and_no_duplicates(self):
        data = self.guest_fixture()
        self.assertEqual(set(host.enrolled_keys(data)), {"PK", "KEK", "db", "dbx"})
        for rows in (data["variables"][:-1], data["variables"] + [data["variables"][0]],
                     [{**data["variables"][0], "attr": 7}, *data["variables"][1:]]):
            with self.assertRaises(host.Refused):
                host.enrolled_keys({**data, "variables": rows})

    def test_firmware_deb_must_match_a_real_entry_in_the_signed_index(self):
        deb = self.put("ovmf.deb", b"fake Debian bytes")
        signed = self.put("InRelease", b"fake signed container")
        index = self.put("Packages",
                         ("Package: ovmf-generic\nArchitecture: all\nVersion: 2025.11-3ubuntu7.4\n"
                          "Filename: pool/main/e/edk2/ovmf-generic_2025.11-3ubuntu7.4_all.deb\n"
                          f"Size: {deb.stat().st_size}\nSHA256: {host.file_digest(deb)}\n\n").encode())

        def replay(_root, _files, *, clear):
            clear.write_bytes(
                ("Origin: Ubuntu\nSuite: resolute-updates\nCodename: resolute\nSHA256:\n"
                 f" {host.file_digest(index)} {index.stat().st_size} main/binary-amd64/Packages\n").encode()
            )

        with patch.object(host, "verify_gpg", side_effect=replay):
            self.assertEqual(host.authenticate_ovmf(self.root, deb, signed, index),
                             ("2025.11-3ubuntu7.4", host.file_digest(deb)))
            deb.write_bytes(b"not genuine payload")
            with self.assertRaisesRegex(host.Refused, "ovmf-package-unverified"):
                host.authenticate_ovmf(self.root, deb, signed, index)
            index.write_text("Package: other\n")
            with patch.object(host, "file_digest", side_effect=["0" * 64, "1" * 64]):
                with self.assertRaisesRegex(host.Refused, "ubuntu-package-index-unverified"):
                    host.authenticate_ovmf(self.root, deb, signed, index)

    def test_firmware_enrollment_descriptor_rejects_snakeoil_plain_and_escaping_paths(self):
        deb = self.put("ovmf.deb", b"authenticated fixture")
        code = self.put("firmware-payload/usr/share/OVMF/OVMF_CODE_4M.secboot.fd", b"x")
        var = self.put("firmware-payload/usr/share/OVMF/OVMF_VARS_4M.ms.fd", b"x")
        for path, mib in ((code, 3), (var, 1)):
            with path.open("r+b") as output:
                output.truncate(mib * 1024**2)
        descriptor = {
            "interface-types": ["uefi"], "features": ["secure-boot", "enrolled-keys", "requires-smm"],
            "targets": [{"architecture": "x86_64", "machines": ["pc-q35-*"]}],
            "mapping": {"device": "flash",
                        "executable": {"filename": "/usr/share/OVMF/OVMF_CODE_4M.secboot.fd", "format": "raw"},
                        "nvram-template": {"filename": "/usr/share/OVMF/OVMF_VARS_4M.ms.fd", "format": "raw"}},
        }
        with patch.object(host, "extract_firmware_payload"):
            self.put("firmware-payload/" + host.DESCRIPTOR, json.dumps(descriptor).encode())
            self.assertEqual(host.firmware_files(self.root, deb), (code, var))
            for filename in ("/usr/share/OVMF/OVMF_VARS_4M.fd",
                             "/usr/share/OVMF/OVMF_VARS_4M.snakeoil.fd", "/tmp/bogus"):
                descriptor["mapping"]["nvram-template"]["filename"] = filename
                self.put("firmware-payload/" + host.DESCRIPTOR, json.dumps(descriptor).encode())
                with self.assertRaisesRegex(host.Refused, "nonstock-ovmf-roles"):
                    host.firmware_files(self.root, deb)

    def test_firmware_deb_only_stages_the_descriptor_and_three_approved_paths(self):
        def fake_tar(linkname):
            archive = BytesIO()
            with tarfile.open(fileobj=archive, mode="w") as tar:
                for name in (host.DESCRIPTOR, host.VARS_FILE.lstrip("/"),
                             "usr/share/OVMF/OVMF_CODE_4M.secboot.fd", "usr/share/ovmf/PkKek-1-snakeoil.key"):
                    member = tarfile.TarInfo("./" + name)
                    member.size = 1
                    tar.addfile(member, BytesIO(b"x"))
                alias = tarfile.TarInfo("./usr/share/OVMF/OVMF_CODE_4M.ms.fd")
                alias.type = tarfile.SYMTYPE
                alias.linkname = linkname
                tar.addfile(alias)
            return archive.getvalue()

        deb = self.put("ovmf.deb", b"fixture")
        with patch.object(host, "call", return_value=fake_tar("OVMF_CODE_4M.secboot.fd")):
            extracted = self.root / "private-extract"
            host.extract_firmware_payload(deb, extracted)
            aliases = sorted(str(path.relative_to(extracted)) for path in extracted.rglob("*")
                             if path.is_file() or path.is_symlink())
            self.assertEqual(len(aliases), 4)
            self.assertFalse(any("snakeoil" in name for name in aliases))
        with patch.object(host, "call", return_value=fake_tar("../../host-file")):
            with self.assertRaisesRegex(host.Refused, "unexpected-ovmf-payload-link"):
                host.extract_firmware_payload(deb, self.root / "disallowed")

    def test_efi_extent_uses_catalog_units_but_only_compares_the_complete_fat_volume(self):
        boot = bytearray(1024)
        boot[0], boot[510:512] = 0xEB, b"\x55\xaa"
        struct.pack_into("<H", boot, 11, 512)
        struct.pack_into("<H", boot, 19, 2)
        for sectors in (2, 4):
            path = self.put(f"sample-{sectors}.iso", b"\0" * 2048 + boot + b"\0" * ((sectors - 2) * 512))
            report = f"El Torito boot img : 2 UEFI y none 0x0000 0x00 {sectors} 1\n"
            start, size = host.catalog_extent(report, path.stat().st_size)
            self.assertEqual((start, size), (2048, sectors * 512))
            fat = self.root / f"fat-{sectors}"
            host.copy_efi_fat(path, start, size, fat)
            self.assertEqual(fat.read_bytes(), boot)
            for invalid in (report + report, report.replace("UEFI y", "UEFI n"), report.replace(" 1\n", " 99\n")):
                with self.assertRaises(host.Refused):
                    host.catalog_extent(invalid, path.stat().st_size)

    def test_pe_requires_certificate_directory_not_relocation_directory(self):
        buf = bytearray(4096)
        buf[:2] = b"MZ"
        struct.pack_into("<I", buf, 60, 128)
        buf[128:134] = b"PE\0\0\x64\x86"
        struct.pack_into("<H", buf, 148, 240)
        opt = 152
        buf[opt:opt+2] = b"\x0b\x02"
        struct.pack_into("<I", buf, opt + 108, 16)
        struct.pack_into("<II", buf, opt + 144, 3000, 64)
        struct.pack_into("<IHH", buf, 3000, 64, 0x200, 2)
        host.authenticode_record(self.put("signed-shape.efi", buf))
        struct.pack_into("<II", buf, opt + 144, 0, 0)
        struct.pack_into("<II", buf, opt + 152, 3000, 64)
        with self.assertRaisesRegex(host.Refused, "missing-stock-authenticode-table"):
            host.authenticode_record(self.put("unsigned-shape.efi", buf))

    def test_qmp_prelaunch_no_nic_and_no_guest_disk_before_continue(self):
        iso = self.put("preview.iso", b"fixture iso")
        self.put("ovmf-code.fd", b"fixture code")
        self.put("ovmf-vars.fd", b"fixture vars")
        argv, media = host.preview_command(self.root, iso, "tcg")
        self.assertIn("q35,smm=on,pflash0=firmware-code,pflash1=firmware-vars", argv)
        self.assertIn("driver=cfi.pflash01,property=secure,value=on", argv)
        self.assertEqual({m.name for m in media if not m.read_only}, {"firmware-vars"})
        self.assertNotIn("-kernel", argv)
        self.assertNotIn("-netdev", argv)
        self.assertNotIn("-chardev", argv)
        self.assertEqual(argv[argv.index("-nic") + 1], "none")
        identities = tuple(host.regular_identity(m.path) for m in media)
        qmp = Qmp(media)
        host.prove_paused_preview(qmp, media, identities)
        self.assertEqual(qmp.commands[-1], "cont")
        for mutate in (
            lambda m: m.rows.append({"qdev": "unreviewed-rw"}),
            lambda m: m.nodes[0].update(file="/outside"),
            lambda m: m.pci[0]["devices"].append({"class_info": {"class": 0x0200}}),
        ):
            qmp = Qmp(media)
            mutate(qmp)
            with self.assertRaises(host.Refused):
                host.prove_paused_preview(qmp, media, identities)
            self.assertNotIn("cont", qmp.commands)

    def test_wrong_profile_opts_out_before_any_rootfs_tool(self):
        deb = self.put("fixture.deb", b"never install")
        rootfs = self.root / "rootfs"
        rootfs.mkdir()
        original = self.put("fake-upstream.iso", b"never read")
        environment = {**os.environ, "LOCALZET_REPO": str(REPO), "LOCALZET_DESKTOP_DEB": str(deb),
                       "LOCALZET_DISPOSABLE_VM": "1", "LOCALZET_BASE_ISO_VERIFIED": "1",
                       "LOCALZET_LIVE_VISUAL_TEST": "1", "LOCALZET_SECURE_BOOT_PREVIEW_TEST": "1"}
        failed = subprocess.run(
            ["bash", str(REPO / "packaging/live/customize-rootfs.sh"), str(rootfs)],
            env={**environment, "LOCALZET_ROOTFS_PROFILE": "install", "LOCALZET_LIVE_INSTALLER_MODE": "none"},
            capture_output=True, check=False,
        )
        self.assertEqual(failed.returncode, 2)
        self.assertIn(b"only for an explicitly disposable verified Live preview", failed.stderr)
        failed = subprocess.run(
            ["bash", str(REPO / "scripts/assemble-live-iso.sh"), str(rootfs),
             str(self.root / "ordinary.iso"), str(original)], env={**environment, "LOCALZET_LIVE_INSTALLER_MODE": "none"}, capture_output=True, check=False,
        )
        self.assertEqual(failed.returncode, 2)
        self.assertIn(b"only for the disposable Live preview test ISO", failed.stderr)
        self.assertEqual(list(rootfs.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
