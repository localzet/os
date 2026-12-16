"""Contracts for the isolated Ubuntu Desktop installer smoke."""
import importlib.util
import json
import sys
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from subiquity_autoinstall import (  # noqa: E402
    KEEP_SERIAL, TARGET_SERIAL, build_autoinstall_config, build_user_data,
    patch_grub_for_autoinstall, prepare_autoinstall_iso,
)
spec = importlib.util.spec_from_file_location(
    "qemu_subiquity_install_smoke",
    Path(__file__).resolve().parents[1] / "scripts" / "qemu-subiquity-install-smoke.py",
)
assert spec and spec.loader
qemu_smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qemu_smoke)


HASH = "$6$testsalt$" + "a" * 86


class SubiquityAutoinstallTests(unittest.TestCase):
    def test_acceleration_reapplies_the_narrow_kvm_acl_before_selection(self):
        with patch.object(qemu_smoke, "ensure_kvm_access_for_user") as grant, \
                patch.object(qemu_smoke, "choose_acceleration", return_value="kvm") as choose:
            self.assertEqual(qemu_smoke.select_acceleration("kvm", "runner"), "kvm")

        grant.assert_called_once_with("runner")
        choose.assert_called_once_with("kvm")

    def test_explicit_tcg_does_not_request_a_kvm_acl(self):
        with patch.object(qemu_smoke, "ensure_kvm_access_for_user") as grant, \
                patch.object(qemu_smoke, "choose_acceleration", return_value="tcg") as choose:
            self.assertEqual(qemu_smoke.select_acceleration("tcg", "runner"), "tcg")

        grant.assert_not_called()
        choose.assert_called_once_with("tcg")

    def test_each_qemu_boot_refreshes_kvm_access(self):
        class ExitedGuest:
            returncode = 0

            @staticmethod
            def poll():
                return 0

        with tempfile.TemporaryDirectory() as directory:
            logs = Path(directory)
            serial = logs / "serial.log"
            args = SimpleNamespace(logs=logs, accel="kvm", kvm_acl_user="runner")
            with patch.object(qemu_smoke, "ensure_kvm_access_for_user") as grant, \
                    patch.object(qemu_smoke.subprocess, "Popen", return_value=ExitedGuest()):
                with self.assertRaisesRegex(RuntimeError, "exited before the required marker"):
                    qemu_smoke.run_guest(args, ["qemu"], serial, b"READY", "boot", 1)

        grant.assert_called_once_with("runner")

    def test_autoinstall_smoke_fails_fast_if_cloud_init_never_enters_early_commands(self):
        self.assertEqual(
            qemu_smoke.install_timeout_stage(300, False, False, 300, 1800),
            "autoinstall early-commands marker (300s)",
        )

    def test_autoinstall_smoke_waits_for_install_after_early_commands(self):
        self.assertIsNone(qemu_smoke.install_timeout_stage(299, False, False, 300, 1800))
        self.assertIsNone(qemu_smoke.install_timeout_stage(1200, True, False, 300, 1800))
        self.assertEqual(
            qemu_smoke.install_timeout_stage(
                1800, True, False, 300, 1800, "autoinstall late-commands marker",
            ),
            "autoinstall late-commands marker (1800s)",
        )
        self.assertEqual(
            qemu_smoke.install_timeout_stage(
                480, True, False, 300, 480, "installed boot-ready marker",
            ),
            "installed boot-ready marker (480s)",
        )

    def test_autoinstall_smoke_does_not_time_out_after_late_commands(self):
        self.assertIsNone(qemu_smoke.install_timeout_stage(1801, True, True, 300, 1800))

    def test_serial_diagnostics_are_reported_only_after_a_complete_block(self):
        partial = qemu_smoke.DIAGNOSTICS_START + b"\nseed probe"
        complete = partial + b"\n" + qemu_smoke.DIAGNOSTICS_END
        self.assertIsNone(qemu_smoke.extract_autoinstall_diagnostics(partial))
        self.assertEqual(qemu_smoke.extract_autoinstall_diagnostics(complete), complete)

    def test_serial_diagnostics_select_only_the_diagnostic_block(self):
        before = b"normal boot output\n"
        block = qemu_smoke.DIAGNOSTICS_START + b"\nseed probe\n" + qemu_smoke.DIAGNOSTICS_END
        after = b"later unrelated output\n"
        self.assertEqual(qemu_smoke.extract_autoinstall_diagnostics(before + block + after), block)

    def test_installed_standalone_boot_uses_explicit_device_boot_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = SimpleNamespace(
                accel="kvm", firmware="bios", logs=root,
                ovmf_code=None, ovmf_vars=None,
            )
            standalone = qemu_smoke.vm_command(
                args, root / "source.iso", root / "target.raw", None,
                root, "installed-boot",
            )
            installer = qemu_smoke.vm_command(
                args, root / "source.iso", root / "target.raw", root / "keep.raw",
                root, "subiquity-install",
            )

        self.assertTrue(any("bootindex=1" in argument for argument in standalone))
        self.assertNotIn("order=c", standalone)
        self.assertIn("order=d", installer)
        self.assertIn("virtserialport,chardev=installed-evidence,name=org.localzet.installed-evidence", standalone)
        self.assertFalse(any("installed-evidence" in value for value in installer))

    def test_installed_boot_requires_evidence_channel_not_console(self):
        class ExitedGuest:
            returncode = 0

            @staticmethod
            def poll():
                return 0

        with tempfile.TemporaryDirectory() as directory:
            logs = Path(directory)
            serial = logs / "serial.log"
            serial.write_bytes(b"LOCALZET_INSTALLED_READY\n")
            evidence = logs / "installed-boot.evidence.log"
            args = SimpleNamespace(logs=logs, accel="tcg", kvm_acl_user=None)
            with patch.object(qemu_smoke.subprocess, "Popen", return_value=ExitedGuest()):
                with self.assertRaisesRegex(RuntimeError, "exited before the required marker"):
                    qemu_smoke.run_guest(args, ["qemu"], serial, b"LOCALZET_INSTALLED_READY",
                                         "installed-boot", 1, marker_path=evidence)
                evidence.write_bytes(b"LOCALZET_INSTALLED_FAILED stage=graphical status=1\n")
                with self.assertRaisesRegex(RuntimeError, "LOCALZET_INSTALLED_FAILED stage=graphical"):
                    qemu_smoke.run_guest(args, ["qemu"], serial, b"LOCALZET_INSTALLED_READY",
                                         "installed-boot", 1, marker_path=evidence)
                evidence.write_bytes(b"LOCALZET_INSTALLED_READY\n")
                qemu_smoke.run_guest(args, ["qemu"], serial, b"LOCALZET_INSTALLED_READY",
                                     "installed-boot", 1, marker_path=evidence)

    def test_installed_boot_smoke_captures_qmp_framebuffer_on_failure(self):
        source = (Path(__file__).resolve().parents[1] / "scripts/qemu-subiquity-install-smoke.py").read_text()
        self.assertIn('"-qmp", f"unix:{qmp_socket},server=on,wait=off"', source)
        self.assertIn('capture_framebuffer(args.logs / f"{label}.failure.ppm"', source)
        self.assertIn("screendump", source)

    def test_installed_boot_failure_capture_uses_qmp_screendump(self):
        class FakeStream:
            def __init__(self, destination):
                self.destination = destination
                self.responses = iter((
                    b'{"QMP":{}}\r\n',
                    b'{"return":{}}\r\n',
                    b'{"return":{}}\r\n',
                ))
                self.commands = []

            def readline(self):
                return next(self.responses)

            def write(self, payload):
                command = json.loads(payload)
                self.commands.append(command)
                if command["execute"] == "screendump":
                    Path(command["arguments"]["filename"]).write_bytes(b"P6\n64 64\n255\n" + b"\0" * 12288)
                return len(payload)

        class FakeSocket:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def settimeout(self, _timeout):
                pass

            def connect(self, _path):
                pass

            def makefile(self, *_args, **_kwargs):
                return self.stream

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            qmp = root / "qmp.sock"
            qmp.touch()
            destination = root / "failure.ppm"
            stream = FakeStream(destination)
            with patch.object(qemu_smoke.socket, "socket", return_value=FakeSocket(stream)):
                qemu_smoke.capture_framebuffer(destination, qmp)
            self.assertEqual(
                [item["execute"] for item in stream.commands],
                ["qmp_capabilities", "screendump"],
            )
            self.assertTrue(destination.is_file())

    def test_autoinstall_is_pinned_to_localzet_and_target_serial(self):
        config = build_autoinstall_config(HASH)["autoinstall"]
        self.assertEqual(config["version"], 1)
        self.assertEqual(config["source"], {"id": "localzet-desktop"})
        self.assertEqual(config["storage"]["layout"]["match"]["serial"], TARGET_SERIAL)
        self.assertEqual(config["identity"]["username"], "localzet-test")
        self.assertEqual(config["shutdown"], "poweroff")
        self.assertIn("LOCALZET_AUTOINSTALL_EARLY_COMMANDS_STARTED",
                      " ".join(config["early-commands"]))
        self.assertTrue(any("localzet-installed-test.service" in command
                            for command in config["late-commands"]))

    def test_password_hash_must_be_sha512_crypt_not_plaintext(self):
        with self.assertRaises(ValueError):
            build_autoinstall_config("not-a-hash")

    def test_grub_enables_autoinstall_with_serial_console(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.cfg"
            target = Path(directory) / "target.cfg"
            source.write_text("menuentry 'Try' {\n linux /casper/vmlinuz boot=casper quiet ---\n}\n")
            patch_grub_for_autoinstall(source, target)
            result = target.read_text()
        self.assertIn("console=tty0 console=ttyS0,115200n8", result)
        self.assertIn("autoinstall", result)
        self.assertIn("ds=nocloud", result)

    def test_test_iso_embeds_supported_root_autoinstall_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.iso"
            output = root / "test.iso"
            seed_iso = root / "seed.iso"
            scratch = root / "scratch"
            scratch.mkdir()
            (scratch / "source-grub.cfg").write_text(
                "linux /casper/vmlinuz boot=casper quiet\n", encoding="utf-8",
            )
            (scratch / "md5sum.txt").write_text(
                "abc  ./boot/grub/grub.cfg\n", encoding="utf-8",
            )

            calls = []

            def command(*args, **kwargs):
                argv = args[0]
                calls.append(argv)
                if "-find" in argv:
                    return SimpleNamespace(stdout="/boot/grub/grub.cfg\n")
                if argv[0] == "openssl":
                    return SimpleNamespace(stdout=HASH + "\n")
                return None

            with patch("subiquity_autoinstall.subprocess.run", side_effect=command) as run, \
                    patch("subiquity_autoinstall.secrets.token_urlsafe", return_value="test-secret"):
                self.assertIsNone(prepare_autoinstall_iso(source, output, seed_iso, scratch))
            command = calls[-1]
            run.assert_called()
            self.assertIn((str(scratch / "autoinstall.yaml"), "/autoinstall.yaml"),
                          list(zip(command, command[1:])))
            self.assertIn("partition_cyl_align=all", command)
            embedded = yaml.safe_load((scratch / "autoinstall.yaml").read_text())
            self.assertEqual(embedded["version"], 1)
            self.assertNotIn("autoinstall", embedded)
            user_data = yaml.safe_load((scratch / "nocloud" / "user-data").read_text().split("\n", 1)[1])
            self.assertEqual(user_data["autoinstall"], build_autoinstall_config(HASH)["autoinstall"])
            self.assertEqual((scratch / "nocloud" / "meta-data").read_text(),
                             "instance-id: localzet-subiquity-test\n")
            seed_command = next(call for call in calls if "mkisofs" in call)
            self.assertIn("CIDATA", seed_command)

    def test_opt_in_retains_only_the_random_password_in_memory(self):
        token = "z" * 43  # Synthetic fixture, not a real credential.
        with tempfile.TemporaryDirectory() as temporary:
            scratch = Path(temporary)
            (scratch / "source-grub.cfg").write_text("linux /casper/vmlinuz boot=casper\n")
            (scratch / "md5sum.txt").write_text("abc  ./boot/grub/grub.cfg\n")

            def command(argv, **kwargs):
                self.assertFalse(any(token in value for value in argv))
                if argv[0] == "openssl":
                    self.assertEqual(kwargs["input"], token + "\n")
                    return SimpleNamespace(stdout=HASH + "\n")
                if "-find" in argv:
                    return SimpleNamespace(stdout="/boot/grub/grub.cfg\n")
                self.assertNotIn("input", kwargs)
                return None

            with patch("subiquity_autoinstall.subprocess.run", side_effect=command), \
                    patch("subiquity_autoinstall.secrets.token_urlsafe", return_value=token):
                actual = prepare_autoinstall_iso(
                    scratch / "source.iso", scratch / "test.iso", scratch / "seed.iso", scratch,
                    retain_test_password=True,
                )
            self.assertEqual(actual, token)
            for path in (scratch / "autoinstall.yaml", scratch / "nocloud" / "user-data"):
                written = path.read_text()
                self.assertNotIn(token, written)
                self.assertIn(HASH, written)

    def test_nocloud_seed_is_attached_read_only_only_during_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = SimpleNamespace(accel="kvm", firmware="bios", logs=root)
            install = qemu_smoke.vm_command(
                args, root / "installer.iso", root / "target.raw", root / "keep.raw",
                root, "install", root / "seed.iso", network="nat",
            )
            boot = qemu_smoke.vm_command(
                args, root / "installed.iso", root / "target.raw", None,
                root, "installed-boot", network="isolated",
            )

        self.assertIn(
            f"if=none,id=seed,file={root / 'seed.iso'},format=raw,readonly=on", install,
        )
        self.assertIn("virtio-blk-pci,drive=seed", install)
        self.assertEqual(
            install[install.index("-nic") + 1],
            f"user,model=virtio-net-pci,mac={qemu_smoke.INSTALL_NIC_MAC}",
        )
        self.assertEqual(
            boot[boot.index("-nic") + 1],
            f"user,restrict=on,model=virtio-net-pci,mac={qemu_smoke.INSTALL_NIC_MAC}",
        )
        self.assertFalse(any("id=seed" in value for value in boot))

    def test_grub_patch_rejects_double_injection_and_missing_live_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.cfg"
            target = Path(directory) / "target.cfg"
            source.write_text("linux /casper/vmlinuz boot=casper autoinstall\n")
            with self.assertRaises(ValueError):
                patch_grub_for_autoinstall(source, target)
            source.write_text("linux /vmlinuz root=/dev/sda\n")
            with self.assertRaises(ValueError):
                patch_grub_for_autoinstall(source, target)

    def test_control_disk_identity_is_distinct_from_target(self):
        self.assertNotEqual(KEEP_SERIAL, TARGET_SERIAL)


if __name__ == "__main__":
    unittest.main()
