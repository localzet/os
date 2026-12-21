import re
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call

import yaml


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ubuntu_iso_layers as layers


class UbuntuIsoLayerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.metadata = self.root / "install-sources.yaml"

    def tearDown(self):
        self.temporary.cleanup()

    def write_metadata(self, source=None, extra_sources=None, *, version=1, kernel=None):
        if source is None:
            source = {"default": True, "type": "fsimage-layered", "path": "ubuntu.squashfs"}
        document = {"version": version,
                    "kernel": {"path": "casper/vmlinuz"} if kernel is None else kernel,
                    "sources": [source]}
        if extra_sources:
            document["sources"].extend(extra_sources)
        self.metadata.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
        return document

    def test_load_install_source_selects_only_default_layered_source(self):
        expected = {"default": True, "type": "fsimage-layered", "path": "ubuntu.squashfs"}
        self.write_metadata(
            {"default": False, "type": "fsimage", "path": "recovery.squashfs"},
            [expected],
        )

        self.assertEqual(layers.load_install_source(self.metadata), expected)

    def test_source_path_cli_returns_the_default_install_layer(self):
        self.write_metadata({"default": True, "type": "fsimage-layered", "path": "minimal.squashfs"})
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/ubuntu_iso_layers.py"), "source-path", str(self.metadata)],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout.strip(), "minimal.squashfs")

    def test_visual_kernel_parameter_is_appended_only_to_live_entries_and_is_idempotent(self):
        source = self.root / "grub.cfg"
        output = self.root / "patched.cfg"
        source.write_text(
            "menuentry 'live' {\n"
            " linux /casper/vmlinuz boot=casper quiet ---\n"
            " initrd /casper/initrd\n"
            "}\nmenuentry 'installed' {\n linux /vmlinuz root=/dev/sda\n}\n",
            encoding="utf-8",
        )
        layers.append_kernel_parameter(source, output, "localzet.visual-test=1")
        layers.append_kernel_parameter(output, output, "localzet.visual-test=1")
        result = output.read_text(encoding="utf-8")
        self.assertEqual(result.count("localzet.visual-test=1"), 1)
        self.assertIn("boot=casper localzet.visual-test=1 quiet", result)
        self.assertIn("linux /vmlinuz root=/dev/sda", result)

    def test_visual_kernel_parameter_requires_live_entry_and_safe_token(self):
        source = self.root / "grub.cfg"
        source.write_text("linux /vmlinuz root=/dev/sda\n", encoding="utf-8")
        with self.assertRaisesRegex(layers.IsoSourceError, "no Linux boot=casper"):
            layers.append_kernel_parameter(source, self.root / "out.cfg", "localzet.visual-test=1")
        with self.assertRaisesRegex(layers.IsoSourceError, "Invalid GRUB kernel parameter"):
            layers.append_kernel_parameter(source, self.root / "out.cfg", "x=1 quiet ---")

    def test_load_install_source_rejects_missing_multiple_or_unsupported_defaults(self):
        cases = (
            ([{"default": False, "type": "fsimage-layered", "path": "ubuntu.squashfs"}], "exactly one"),
            (
                [
                    {"default": True, "type": "fsimage-layered", "path": "ubuntu.squashfs"},
                    {"default": True, "type": "fsimage-layered", "path": "other.squashfs"},
                ],
                "exactly one",
            ),
            ([{"default": True, "type": "fsimage", "path": "ubuntu.squashfs"}], "Unsupported"),
        )
        for sources, message in cases:
            with self.subTest(sources=sources):
                self.metadata.write_text(yaml.safe_dump({"sources": sources}), encoding="utf-8")
                with self.assertRaisesRegex(layers.IsoSourceError, message):
                    layers.load_install_source(self.metadata)

    def test_load_install_source_rejects_unsafe_or_non_squashfs_paths(self):
        invalid_paths = (
            "",
            ".",
            "..",
            "../ubuntu.squashfs",
            "/casper/ubuntu.squashfs",
            "casper/ubuntu.squashfs",
            "ubuntu.squashfs/child",
            "ubuntu.img",
            "ubuntu.squashfs?download=1",
            r"..\ubuntu.squashfs",
        )
        for path in invalid_paths:
            with self.subTest(path=path):
                self.write_metadata({"default": True, "type": "fsimage-layered", "path": path})
                with self.assertRaises(layers.IsoSourceError):
                    layers.load_install_source(self.metadata)

    def test_layer_paths_resolve_each_prefix_and_optional_available_russian_layer(self):
        source = {"path": "ubuntu.base.2026.squashfs"}
        available = {
            "casper/ubuntu.squashfs",
            "casper/ubuntu.base.squashfs",
            "casper/ubuntu.base.2026.squashfs",
            "casper/ubuntu.base.2026.ru.squashfs",
        }

        self.assertEqual(
            layers.layer_paths(source, available),
            [
                "ubuntu.squashfs",
                "ubuntu.base.squashfs",
                "ubuntu.base.2026.squashfs",
                "ubuntu.base.2026.ru.squashfs",
            ],
        )
        self.assertEqual(
            layers.layer_paths(source, available - {"casper/ubuntu.base.2026.ru.squashfs"}),
            ["ubuntu.squashfs", "ubuntu.base.squashfs", "ubuntu.base.2026.squashfs"],
        )

    def test_layer_paths_fail_when_any_install_prefix_is_unavailable(self):
        with self.assertRaisesRegex(layers.IsoSourceError, "ubuntu.base.squashfs"):
            layers.layer_paths(
                {"path": "ubuntu.base.2026.squashfs"},
                {"ubuntu.squashfs", "ubuntu.base.2026.squashfs"},
            )

    def test_rootfs_layer_paths_include_live_layer_as_the_final_overlay(self):
        source = {"path": "minimal.standard.squashfs"}
        available = {
            "casper/minimal.squashfs",
            "casper/minimal.standard.squashfs",
            "casper/minimal.standard.ru.squashfs",
            "casper/minimal.standard.live.squashfs",
        }

        self.assertEqual(
            layers.rootfs_layer_paths(source, available),
            [
                "minimal.squashfs",
                "minimal.standard.squashfs",
                "minimal.standard.ru.squashfs",
                "minimal.standard.live.squashfs",
            ],
        )

    def test_upstream_grub_leaf_can_be_deeper_than_default_install_source(self):
        grub = self.root / "upstream-grub.cfg"
        grub.write_text(
            "menuentry 'Try or Install Ubuntu' {\n"
            " linux /casper/vmlinuz boot=casper layerfs-path=minimal.standard.live.squashfs quiet ---\n"
            "}\nmenuentry 'Safe graphics' {\n"
            " linux /casper/vmlinuz boot=casper layerfs-path=minimal.standard.live.squashfs nomodeset ---\n"
            "}\n", encoding="utf-8")
        available = {"minimal.squashfs", "minimal.ru.squashfs",
                     "minimal.standard.squashfs", "minimal.standard.live.squashfs"}
        leaf = layers.upstream_boot_layer(grub)
        self.assertEqual(leaf, "minimal.standard.live.squashfs")
        self.assertEqual(layers.rootfs_layer_paths(
            {"path": "minimal.squashfs"}, available, boot_layer=leaf),
            ["minimal.squashfs", "minimal.ru.squashfs",
             "minimal.standard.squashfs", "minimal.standard.live.squashfs"])
        self.write_metadata({"default": True, "type": "fsimage-layered", "path": "minimal.squashfs"})
        file_list = self.root / "files"
        file_list.write_text("\n".join(sorted(available)), encoding="utf-8")
        cli = subprocess.run(
            [sys.executable, str(ROOT / "scripts/ubuntu_iso_layers.py"),
             "rootfs-layers", str(self.metadata), str(file_list),
             "--boot-config", str(grub)], capture_output=True, text=True, check=True)
        self.assertEqual(cli.stdout.splitlines(),
                         ["minimal.squashfs", "minimal.ru.squashfs",
                          "minimal.standard.squashfs", "minimal.standard.live.squashfs"])

    def test_verified_ubuntu_grub_uses_initramfs_default_layer(self):
        grub = self.root / "upstream-grub.cfg"
        grub.write_text("linux /casper/vmlinuz --- quiet splash\n"
                        "linux /casper/vmlinuz nomodeset --- quiet splash\n", encoding="utf-8")
        default = self.root / "default-layer.conf"
        default.write_text("LAYERFS_PATH=minimal.standard.live.squashfs\n", encoding="utf-8")
        self.assertEqual(layers.upstream_boot_layer(grub, default), "minimal.standard.live.squashfs")
        for invalid in ("LAYERFS_PATH=$layer\n", "LAYERFS_PATH=../evil.squashfs\n",
                        "LAYERFS_PATH=a.squashfs\nLAYERFS_PATH=b.squashfs\n"):
            default.write_text(invalid, encoding="utf-8")
            with self.assertRaises(layers.IsoSourceError):
                layers.upstream_boot_layer(grub, default)

    def test_upstream_boot_layer_fails_closed_for_dynamic_missing_or_conflicting_paths(self):
        grub = self.root / "upstream-grub.cfg"
        for text in (
            "linux /casper/vmlinuz boot=casper quiet ---\n",
            "linux /casper/vmlinuz boot=casper layerfs-path=$layer ---\n",
            "linux /casper/vmlinuz boot=casper layerfs-path=../other.squashfs ---\n",
            "linux /casper/vmlinuz boot=casper layerfs-path=a.squashfs layerfs-path=b.squashfs ---\n",
            "linux /casper/vmlinuz boot=casper layerfs-path=a.squashfs ---\n"
            "linux /casper/vmlinuz boot=casper layerfs-path=b.squashfs ---\n",
        ):
            with self.subTest(text=text):
                grub.write_text(text, encoding="utf-8")
                with self.assertRaises(layers.IsoSourceError):
                    layers.upstream_boot_layer(grub)

    def test_boot_chain_requires_all_prefixes_and_catalog_ancestry(self):
        with self.assertRaisesRegex(layers.IsoSourceError, "missing"):
            layers.rootfs_layer_paths({"path": "minimal.squashfs"},
                {"minimal.squashfs", "minimal.standard.live.squashfs"},
                boot_layer="minimal.standard.live.squashfs")
        with self.assertRaisesRegex(layers.IsoSourceError, "not an ancestor"):
            layers.rootfs_layer_paths({"path": "minimal.squashfs"},
                {"minimal.squashfs", "other.squashfs"}, boot_layer="other.squashfs")

    def test_rootfs_layer_paths_do_not_duplicate_live_layer_when_source_is_live_root(self):
        source = {"path": "minimal.squashfs"}

        self.assertEqual(
            layers.rootfs_layer_paths(source, {"minimal.squashfs"}),
            ["minimal.squashfs"],
        )

    def test_live_layer_path_is_derived_and_must_exist(self):
        source = {"path": "ubuntu.base.2026.squashfs"}
        expected = "ubuntu.base.2026.live.squashfs"

        self.assertEqual(layers.live_layer_path(source, {"casper/" + expected}), expected)
        self.assertEqual(layers.live_layer_path(source, {"ubuntu.base.2026.squashfs"}), source["path"])
        with self.assertRaisesRegex(layers.IsoSourceError, "Casper root layer missing"):
            layers.live_layer_path(source, {"unrelated.squashfs"})

    def test_live_cloud_init_accepts_renamed_ubuntu_desktop_bootstrap_snap(self):
        module = self.root / "cc_ubuntu_autoinstall.py"
        module.write_text(
            'LIVE_INSTALLER_SNAPS = ("subiquity", "ubuntu-desktop-installer")\n'
            "def handle(name, cfg, cloud, args):\n"
            "    util.wait_for_snap_seeded(cloud)\n"
            '    snap_list, _ = subp.subp(["snap", "list"])\n',
            encoding="utf-8",
        )

        layers.enable_desktop_bootstrap_autoinstall(module)
        patched = module.read_text(encoding="utf-8")
        self.assertIn("ubuntu-desktop-bootstrap", patched)
        self.assertIn("subiquity", patched)
        self.assertIn("ubuntu-desktop-installer", patched)
        bootstrap_call = 'subp.subp(["/usr/lib/localzet/install-desktop-bootstrap.sh"])'
        self.assertIn(bootstrap_call, patched)
        self.assertLess(patched.index("util.wait_for_snap_seeded(cloud)"), patched.index(bootstrap_call))
        self.assertLess(patched.index(bootstrap_call), patched.index('subp.subp(["snap", "list"])'))

        runtime = Mock()
        runtime.subp.subp.side_effect = [
            ("", ""),
            ("ubuntu-desktop-bootstrap 1.0 1 stable canonical✓ -", ""),
        ]
        namespace = {"util": runtime.util, "subp": runtime.subp, "re": re, "LOG": runtime.LOG}
        exec(compile(patched, str(module), "exec"), namespace)
        cloud = object()
        namespace["handle"]("ubuntu_autoinstall", None, cloud, [])
        self.assertEqual(runtime.mock_calls[:3], [
            call.util.wait_for_snap_seeded(cloud),
            call.subp.subp(["/usr/lib/localzet/install-desktop-bootstrap.sh"]),
            call.subp.subp(["snap", "list"]),
        ])

        layers.enable_desktop_bootstrap_autoinstall(module)
        patched = module.read_text(encoding="utf-8")
        self.assertEqual(patched.count("ubuntu-desktop-bootstrap"), 1)
        self.assertEqual(patched.count(bootstrap_call), 1)

    def test_live_cloud_init_refuses_unknown_handler_order(self):
        module = self.root / "cc_ubuntu_autoinstall.py"
        module.write_text(
            'LIVE_INSTALLER_SNAPS = ("subiquity", "ubuntu-desktop-installer")\n'
            '    snap_list, _ = subp.subp(["snap", "list"])\n'
            "    util.wait_for_snap_seeded(cloud)\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(layers.IsoSourceError, "checks snaps before seed completion"):
            layers.enable_desktop_bootstrap_autoinstall(module)

    def test_live_cloud_init_refuses_unrecognized_installer_guard(self):
        module = self.root / "cc_ubuntu_autoinstall.py"
        module.write_text(
            'LIVE_INSTALLER_SNAPS = ("other-installer",)\n'
            "    util.wait_for_snap_seeded(cloud)\n"
            '    snap_list, _ = subp.subp(["snap", "list"])\n',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(layers.IsoSourceError, "Unrecognized installer snap list"):
            layers.enable_desktop_bootstrap_autoinstall(module)

    def test_patch_grub_accepts_a_single_casper_root_layer(self):
        source = self.root / "grub.cfg"
        output = self.root / "patched.cfg"
        source.write_text("linux /casper/vmlinuz boot=casper quiet\n", encoding="utf-8")

        layers.patch_grub_config(source, output, "localzet.squashfs")

        self.assertIn("layerfs-path=localzet.squashfs", output.read_text(encoding="utf-8"))

    def test_patch_localzet_grub_config_selects_requested_casper_layer(self):
        source = ROOT / "packaging/live/grub.cfg"
        output = self.root / "patched-localzet-grub.cfg"

        layers.patch_grub_config(source, output, "localzet.squashfs")

        patched = output.read_text(encoding="utf-8")
        self.assertEqual(patched.count("layerfs-path=localzet.squashfs"), 2)
        self.assertNotIn("layerfs-path=localzet.live.squashfs", patched)

    def test_patch_grub_rejects_unsafe_casper_layer_names(self):
        source = self.root / "grub.cfg"
        output = self.root / "patched.cfg"
        source.write_text("linux /casper/vmlinuz boot=casper\n", encoding="utf-8")
        with self.assertRaisesRegex(layers.IsoSourceError, "Unsafe Casper layer path"):
            layers.patch_grub_config(source, output, "../root.squashfs")

    def test_rewrite_preserves_version_two_kernel_policy_and_desktop_variant(self):
        required = {"default": "linux-generic-hwe-24.04"}
        self.write_metadata(
            {
                "default": True,
                "type": "fsimage-layered",
                "path": "ubuntu.squashfs",
                "variant": "desktop",
                "locale_support": "langpack",
                "preinstalled_langs": ["en", "ru", ""],
                "variations": {
                    "standard": {"path": "ubuntu.squashfs", "size": 1},
                    "extra": {"path": "ubuntu.extra.squashfs", "size": 1,
                              "snapd_system_label": "enhanced-secureboot-desktop"},
                },
            },
            [{"default": False, "type": "fsimage", "path": "recovery.squashfs"}],
            version=2, kernel=required,
        )
        output = self.root / "rewritten.yaml"
        layers.rewrite_install_sources(self.metadata, output, 987654)
        rewritten = yaml.safe_load(output.read_text(encoding="utf-8"))

        self.assertEqual(set(rewritten), {"version", "kernel", "sources"})
        self.assertEqual(rewritten["version"], 2)
        self.assertEqual(rewritten["kernel"], required)
        entry, = rewritten["sources"]
        self.assertEqual(entry["variant"], "desktop")
        self.assertEqual(
            {key: entry[key] for key in ("default", "path", "size", "type")},
            {"default": True, "path": "localzet.squashfs", "size": 987654, "type": "fsimage"},
        )
        self.assertEqual(entry["id"], "localzet-desktop")
        for unavailable in ("preinstalled_langs", "variations", "snapd_system_label", "locale_support"):
            self.assertNotIn(unavailable, entry)

    def test_rewrite_preserves_valid_optional_bridge_policy(self):
        source = {"default": True, "type": "fsimage-layered",
                  "path": "ubuntu.squashfs", "variant": "desktop"}
        kernel = {"default": "linux-generic-hwe-24.04",
                  "bridge": "linux-generic-hwe-26.04", "bridge_reasons": ["zfs", "drivers"]}
        self.write_metadata(source, version=2, kernel=kernel)
        output = self.root / "rewritten.yaml"
        layers.rewrite_install_sources(self.metadata, output, 1000)
        self.assertEqual(yaml.safe_load(output.read_text(encoding="utf-8"))["kernel"], kernel)

    def test_rewrite_refuses_legacy_and_unrecognized_catalogs(self):
        source = {"default": True, "type": "fsimage-layered",
                  "path": "ubuntu.squashfs", "variant": "desktop"}
        output = self.root / "rewritten.yaml"
        self.metadata.write_text(yaml.safe_dump([source]), encoding="utf-8")
        with self.assertRaisesRegex(layers.IsoSourceError, "Legacy source-list"):
            layers.rewrite_install_sources(self.metadata, output, 1000)
        self.assertFalse(output.exists())

        for version in (1, 3, True, "2", None):
            with self.subTest(version=version):
                self.write_metadata(source, version=version, kernel={"default": "linux-generic-hwe-24.04"})
                with self.assertRaisesRegex(layers.IsoSourceError, "version 2"):
                    layers.rewrite_install_sources(self.metadata, output, 1000)
                self.assertFalse(output.exists())

        catalog = self.write_metadata(source, version=2, kernel={"default": "linux-generic-hwe-24.04"})
        for changed in (
            catalog | {"something-new": True},
            catalog | {"sources": [source | {"variant": "server"}]},
        ):
            self.metadata.write_text(yaml.safe_dump(changed), encoding="utf-8")
            with self.assertRaises(layers.IsoSourceError):
                layers.rewrite_install_sources(self.metadata, output, 1000)
            self.assertFalse(output.exists())

    def test_rewrite_refuses_ambiguous_or_inconsistent_kernel_metadata(self):
        source = {"default": True, "type": "fsimage-layered",
                  "path": "ubuntu.squashfs", "variant": "desktop"}
        default = {"default": "linux-generic-hwe-24.04"}
        output = self.root / "rewritten.yaml"
        for kernel in (
            {}, [], "linux-generic-hwe-24.04", {"default": "linux-generic=7.0"},
            {"default": "../linux-generic"}, {"default": "linux-generic:amd64"},
            default | {"selector": "guess"}, default | {"bridge": "linux-generic"},
            default | {"bridge_reasons": ["drivers"]},
            default | {"bridge": "linux-generic", "bridge_reasons": ["drivers", "drivers"]},
            default | {"bridge": "linux-generic", "bridge_reasons": ["unknown"]},
            default | {"bridge": True, "bridge_reasons": ["zfs"]},
        ):
            with self.subTest(kernel=kernel):
                self.write_metadata(source, version=2, kernel=kernel)
                with self.assertRaises(layers.IsoSourceError):
                    layers.rewrite_install_sources(self.metadata, output, 1000)
                self.assertFalse(output.exists())

        catalog = self.write_metadata(source, version=2, kernel=default)
        content = yaml.safe_dump(catalog, sort_keys=False)
        content = content.replace("  default: linux-generic-hwe-24.04\n",
                                  "  default: linux-generic-hwe-24.04\n  default: linux-generic\n")
        self.metadata.write_text(content, encoding="utf-8")
        with self.assertRaisesRegex(layers.IsoSourceError, "duplicate"):
            layers.rewrite_install_sources(self.metadata, output, 1000)
        self.assertFalse(output.exists())

    def test_rewrite_rejects_nonpositive_image_size_without_output(self):
        self.write_metadata()
        output = self.root / "rewritten.yaml"

        with self.assertRaisesRegex(layers.IsoSourceError, "positive"):
            layers.rewrite_install_sources(self.metadata, output, 0)
        self.assertFalse(output.exists())

    def test_patch_grub_updates_each_casper_linux_line_once_and_is_idempotent(self):
        source = self.root / "grub.cfg"
        output = self.root / "patched.cfg"
        source.write_text(
            "menuentry 'Desktop' {\n"
            "  linux /casper/vmlinuz boot=casper quiet ---\n"
            "  linuxefi /casper/vmlinuz boot=casper maybe-ubiquity ---\n"
            "  initrd /casper/initrd\n"
            "}\n",
            encoding="utf-8",
        )

        layers.patch_grub_config(source, output)
        once = output.read_text(encoding="utf-8")
        layers.patch_grub_config(output, output)
        twice = output.read_text(encoding="utf-8")

        self.assertEqual(twice, once)
        for line in twice.splitlines():
            if line.lstrip().startswith(("linux ", "linuxefi ")) and "boot=casper" in line:
                self.assertEqual(line.count("layerfs-path=localzet.live.squashfs"), 1)
        self.assertEqual(twice.count("layerfs-path=localzet.live.squashfs"), 2)
        self.assertNotIn("layerfs-path", next(line for line in twice.splitlines() if "initrd " in line))

    def test_patch_grub_fails_closed_without_casper_linux_entry(self):
        source = self.root / "grub.cfg"
        output = self.root / "patched.cfg"
        source.write_text(
            "linux /casper/vmlinuz quiet ---\n"
            "initrd /casper/initrd\n",
            encoding="utf-8",
        )

        with self.assertRaisesRegex(layers.IsoSourceError, "no Linux boot=casper"):
            layers.patch_grub_config(source, output)
        self.assertFalse(output.exists())

    def test_patch_grub_replaces_conflicting_existing_layer_path(self):
        source = self.root / "grub.cfg"
        output = self.root / "patched.cfg"
        source.write_text(
            "linux /casper/vmlinuz boot=casper layerfs-path=ubuntu.live.squashfs ---\n",
            encoding="utf-8",
        )

        layers.patch_grub_config(source, output)
        patched = output.read_text(encoding="utf-8")

        self.assertIn("layerfs-path=localzet.live.squashfs", patched)
        self.assertEqual(patched.count("layerfs-path="), 1)
        self.assertNotIn("layerfs-path=ubuntu.live.squashfs", patched)

    def test_boot_catalog_signature_ignores_regenerated_addresses_but_keeps_choices(self):
        original = self.root / "boot-before.txt"
        repacked = self.root / "boot-after.txt"
        report = (
            "El Torito catalog  : 1625  1\n"
            "El Torito cat path : /boot.catalog\n"
            "El Torito boot img :   1  BIOS  y   none  0x0000  0x00      4        {bios_lba}\n"
            "El Torito boot img :   2  UEFI  y   none  0x0000  0x00   5760          {uefi_lba}\n"
            "El Torito img path :   1  /boot/grub/i386-pc/eltorito.img\n"
            "El Torito img opts :   1  boot-info-table grub2-boot-info\n"
            "El Torito img path :   2  /efi.img\n"
        )
        original.write_text(report.format(bios_lba=3040, uefi_lba=74), encoding="utf-8")
        repacked.write_text(report.format(bios_lba=3072, uefi_lba=106), encoding="utf-8")

        layers.compare_boot_catalogs(original, repacked)

        repacked.write_text(
            report.format(bios_lba=3072, uefi_lba=106).replace("/efi.img", "/efi-other.img"),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(layers.IsoSourceError, "changed BIOS/UEFI boot choices"):
            layers.compare_boot_catalogs(original, repacked)

        invalid_choices = (
            report.format(bios_lba=3072, uefi_lba=106).replace("0x00   5760", "0x00   4096"),
            report.format(bios_lba=3072, uefi_lba=106).replace("UEFI  y   none", "UEFI  n   none"),
        )
        for invalid in invalid_choices:
            with self.subTest(invalid=invalid):
                repacked.write_text(invalid, encoding="utf-8")
                with self.assertRaisesRegex(layers.IsoSourceError, "changed BIOS/UEFI boot choices"):
                    layers.compare_boot_catalogs(original, repacked)

    def test_boot_catalog_allows_only_xorriso_uefi_partition_alignment_padding(self):
        original = self.root / "boot-before.txt"
        repacked = self.root / "boot-after.txt"
        report = (
            "El Torito catalog  : 1625  1\n"
            "El Torito cat path : /boot.catalog\n"
            "El Torito boot img :   1  BIOS  y   none  0x0000  0x00 {bios_size:>5}  3040\n"
            "El Torito boot img :   2  UEFI  y   none  0x0000  0x00 {uefi_size:>5}  74\n"
        )
        original.write_text(report.format(uefi_size=10296, bios_size=4), encoding="utf-8")

        repacked.write_text(report.format(uefi_size=12288, bios_size=4), encoding="utf-8")
        layers.compare_boot_catalogs(original, repacked)

        for invalid_size in (10297, 14336):
            with self.subTest(invalid_size=invalid_size):
                repacked.write_text(
                    report.format(uefi_size=invalid_size, bios_size=4), encoding="utf-8"
                )
                with self.assertRaisesRegex(layers.IsoSourceError, "changed BIOS/UEFI boot choices"):
                    layers.compare_boot_catalogs(original, repacked)

        repacked.write_text(report.format(uefi_size=10296, bios_size=8), encoding="utf-8")
        with self.assertRaisesRegex(layers.IsoSourceError, "changed BIOS/UEFI boot choices"):
            layers.compare_boot_catalogs(original, repacked)

    def test_boot_catalog_requires_one_bios_and_one_uefi_entry(self):
        report = self.root / "boot-report.txt"
        report.write_text(
            "El Torito catalog  : 1625  1\n"
            "El Torito cat path : /boot.catalog\n"
            "El Torito boot img :   1  BIOS  y   none  0x0000  0x00      4        3040\n"
            "El Torito img path :   1  /boot/grub/i386-pc/eltorito.img\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(layers.IsoSourceError, "exactly one BIOS and one UEFI"):
            layers.boot_catalog_signature(report)

    def test_boot_catalog_accepts_an_unreported_image_path_only_when_both_reports_agree(self):
        original = self.root / "boot-before.txt"
        repacked = self.root / "boot-after.txt"
        report = (
            "El Torito catalog  : 1625  1\n"
            "El Torito cat path : /boot.catalog\n"
            "El Torito boot img :   1  BIOS  y   none  0x0000  0x00      4        3040\n"
            "El Torito boot img :   2  UEFI  y   none  0x0000  0x00   5760          74\n"
            "El Torito img path :   1  /boot/grub/i386-pc/eltorito.img\n"
        )
        original.write_text(report, encoding="utf-8")
        repacked.write_text(report, encoding="utf-8")

        layers.compare_boot_catalogs(original, repacked)

        repacked.write_text(report + "El Torito img path :   2  /efi.img\n", encoding="utf-8")
        with self.assertRaisesRegex(layers.IsoSourceError, "changed BIOS/UEFI boot choices"):
            layers.compare_boot_catalogs(original, repacked)


if __name__ == "__main__":
    unittest.main()
