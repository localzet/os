import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class UbuntuIsoOverlayTests(unittest.TestCase):
    @unittest.skipUnless(
        shutil.which("xorriso") and shutil.which("grub-mkrescue"),
        "xorriso and GRUB are required for the El Torito replay regression",
    )
    def test_xorriso_boot_catalog_comparison_survives_repacking_bios_and_uefi(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            tree = base / "tree"
            (tree / "boot/grub").mkdir(parents=True)
            (tree / "boot/grub/grub.cfg").write_text(
                'set timeout=1\nmenuentry "test" { echo test }\n', encoding="utf-8"
            )
            source_iso = base / "source.iso"
            result_iso = base / "result.iso"
            report_before = base / "before.txt"
            report_after = base / "after.txt"
            added = base / "added-file"
            added.write_text("test", encoding="utf-8")
            subprocess.run(
                ["grub-mkrescue", "-o", str(source_iso), str(tree)],
                check=True, capture_output=True, text=True,
            )

            def write_report(image, target):
                with target.open("w", encoding="utf-8") as output:
                    subprocess.run(
                        ["xorriso", "-indev", str(image), "-report_el_torito", "plain"],
                        check=True, stdout=output, stderr=subprocess.DEVNULL,
                    )

            write_report(source_iso, report_before)
            subprocess.run(
                [
                    "xorriso", "-indev", str(source_iso), "-outdev", str(result_iso),
                    "-boot_image", "any", "replay", "-boot_image", "any",
                    "partition_cyl_align=all", "-overwrite", "on", "-map", str(added),
                    "/added-file", "-commit", "-end",
                ],
                check=True, capture_output=True, text=True,
            )
            write_report(result_iso, report_after)

            subprocess.run(
                [
                    "python3", str(ROOT / "scripts/ubuntu_iso_layers.py"),
                    "compare-boot-catalogs", str(report_before), str(report_after),
                ],
                check=True, capture_output=True, text=True,
            )

    @unittest.skipUnless(shutil.which("xorriso"), "xorriso is required for this ISO command regression")
    def test_xorriso_removal_commands_do_not_consume_following_map_operations(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            old_root = base / "minimal.squashfs"
            old_locale = base / "minimal.ru.squashfs"
            new_root = base / "localzet.squashfs"
            source_iso = base / "source.iso"
            result_iso = base / "result.iso"
            remove_commands = base / "remove-casper.xorriso"
            for path, content in (
                (old_root, "old root"),
                (old_locale, "old locale"),
                (new_root, "new Localzet"),
            ):
                path.write_text(content, encoding="utf-8")
            subprocess.run(
                [
                    "xorriso", "-outdev", str(source_iso),
                    "-map", str(old_root), "/casper/minimal.squashfs",
                    "-map", str(old_locale), "/casper/minimal.ru.squashfs",
                    "-commit", "-end",
                ],
                check=True, capture_output=True, text=True,
            )
            remove_commands.write_text(
                "-rm '/casper/minimal.squashfs'\n"
                "-rm '/casper/minimal.ru.squashfs'\n",
                encoding="utf-8",
            )

            subprocess.run(
                [
                    "xorriso", "-indev", str(source_iso), "-outdev", str(result_iso),
                    "-overwrite", "on",
                    "-options_from_file", str(remove_commands),
                    "-map", str(new_root), "/casper/localzet.squashfs",
                    "-commit", "-end",
                ],
                check=True, capture_output=True, text=True,
            )
            listing = subprocess.run(
                ["xorriso", "-indev", str(result_iso), "-find", "/", "-type", "f"],
                check=True, capture_output=True, text=True,
            ).stdout

            self.assertIn("/casper/localzet.squashfs", listing)
            self.assertNotIn("/casper/minimal.squashfs", listing)
            self.assertNotIn("/casper/minimal.ru.squashfs", listing)

    def run_assembler_with_mocked_base(
        self, iso_files, *, root_mode="interactive-test", requested_mode="interactive-test",
        disposable=True, preview_privilege_residue=False,
    ):
        temporary = tempfile.TemporaryDirectory()
        base = Path(temporary.name)
        source = base / "source"
        scripts = source / "scripts"
        modules = base / "grub-modules"
        rootfs = base / "rootfs"
        stub_bin = base / "bin"
        for directory in (
            scripts,
            source / "packaging/live",
            modules / "i386-pc",
            modules / "x86_64-efi",
            rootfs / "etc/systemd/system/graphical.target.wants",
            rootfs / "etc",
            rootfs / "usr/lib/localzet",
            rootfs / "usr/lib",
            rootfs / "usr/lib/python3/dist-packages/cloudinit/config",
            rootfs / "var/lib/dpkg",
            rootfs / "boot",
            stub_bin,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        assembler = (ROOT / "scripts/assemble-live-iso.sh").read_text(encoding="utf-8")
        assembler = assembler.replace("/usr/lib/grub/", f"{modules}/")
        (scripts / "assemble-live-iso.sh").write_text(assembler, encoding="utf-8")
        shutil.copy2(ROOT / "scripts/ubuntu_iso_layers.py", scripts / "ubuntu_iso_layers.py")
        shutil.copy2(ROOT / "scripts/snap_seed.py", scripts / "snap_seed.py")
        (source / "packaging/live/grub.cfg").write_text("", encoding="utf-8")
        (rootfs / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\n", encoding="utf-8")
        (rootfs / "etc/shadow").write_text("root:*:::::::\n", encoding="utf-8")
        (rootfs / "usr/lib/os-release").write_text("ID=localzet\n", encoding="utf-8")
        (rootfs / "usr/lib/localzet/localzet-live-ready.py").write_text("", encoding="utf-8")
        (rootfs / "usr/lib/python3/dist-packages/cloudinit/config/cc_ubuntu_autoinstall.py").write_text(
            'LIVE_INSTALLER_SNAPS = ("subiquity", "ubuntu-desktop-installer")\n'
            "def handle(name, cfg, cloud, args):\n"
            "    util.wait_for_snap_seeded(cloud)\n"
            '    snap_list, _ = subp.subp(["snap", "list"])\n',
            encoding="utf-8",
        )
        (rootfs / "etc/systemd/system/graphical.target.wants/localzet-live-ready.service").symlink_to(
            "/usr/lib/systemd/system/localzet-live-ready.service"
        )
        (rootfs / "boot/vmlinuz-test").write_bytes(b"kernel")
        (rootfs / "boot/initrd.img-test").write_bytes(b"initrd")
        (base / "ubuntu.iso").write_bytes(b"test ISO")
        (stub_bin / "findmnt").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (stub_bin / "dpkg-query").write_text("#!/bin/sh\nprintf 'base-package 1\\n'\n", encoding="utf-8")
        (stub_bin / "mksquashfs").write_text(
            "#!/bin/sh\nprintf squashfs > \"$2\"\n", encoding="utf-8"
        )
        (stub_bin / "xorriso").write_text(
            "#!/bin/sh\n"
            "case \" $* \" in *' -find '*) printf '%s\\n' \"$MOCK_ISO_FILES\";; esac\n"
            "exit 0\n",
            encoding="utf-8",
        )
        for name in ("findmnt", "dpkg-query", "mksquashfs", "xorriso"):
            (stub_bin / name).chmod(0o755)
        for name in ("grub-mkrescue", "mformat"):
            (stub_bin / name).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            (stub_bin / name).chmod(0o755)

        live = base / "live-rootfs"
        shutil.copytree(rootfs, live, symlinks=True)
        (rootfs / "usr/lib/localzet/rootfs-profile").write_text("install\n")
        (live / "usr/lib/localzet/rootfs-profile").write_text("live\n")
        (live / "usr/lib/localzet/live-installer-mode").write_text(f"{root_mode}\n")
        if root_mode == "none":
            (live / "etc/cloud").mkdir()
            (live / "etc/cloud/cloud-init.disabled").touch()
        if preview_privilege_residue:
            (live / "etc/sudoers.d").mkdir()
            (live / "etc/sudoers.d/localzet-installer").touch()
        env = os.environ.copy()
        env.pop("LOCALZET_LIVE_INSTALLER_MODE", None)
        env.update({"PATH": f"{stub_bin}:{env['PATH']}", "MOCK_ISO_FILES": iso_files,
                    "LOCALZET_LIVE_ROOTFS": str(live), "LOCALZET_DISPOSABLE_VM": str(int(disposable))})
        if requested_mode is not None:
            env["LOCALZET_LIVE_INSTALLER_MODE"] = requested_mode
        result = subprocess.run(
            [
                "bash",
                str(scripts / "assemble-live-iso.sh"),
                str(rootfs),
                str(base / "out.iso"),
                str(base / "ubuntu.iso"),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return temporary, result

    def test_rootfs_builder_rejects_unverified_and_unreadable_base_iso(self):
        builder = (ROOT / "scripts/build-live-rootfs.sh").read_text(encoding="utf-8")

        self.assertIn('LOCALZET_BASE_ISO_VERIFIED:-', builder)
        self.assertIn('[[ "${LOCALZET_BASE_ISO_VERIFIED:-}" == 1 ]]', builder)
        self.assertIn('[[ -f "$base_iso" && ! -L "$base_iso" && -r "$base_iso" ]]', builder)
        self.assertIn('tools=(xorriso dpkg-deb chroot systemctl python3 mount umount mountpoint cp snap)', builder)
        self.assertIn('tools=(mmdebstrap dpkg-deb chroot systemctl mount umount)', builder)
        self.assertIn('python3 "$helper" rootfs-layers "$install_sources" "$build/base-files.txt" --locale ru', builder)
        self.assertIn('mount -t overlay overlay', builder)
        self.assertIn('expected Ubuntu 26.04 (resolute)', builder)

    def test_customizer_writes_desktop_provision_whitelabel(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            rootfs = base / "rootfs"
            stub_bin = base / "bin"
            rootfs.mkdir()
            stub_bin.mkdir()
            for path in (
                "tmp",
                "boot",
                "etc/systemd/system",
                "usr/lib/systemd/system",
                "usr/share/themes/Localzet-Aurora-Blue/gtk-4.0",
            ):
                (rootfs / path).mkdir(parents=True, exist_ok=True)
            (rootfs / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\n", encoding="utf-8")
            (rootfs / "boot/initrd.img-test").write_bytes(b"initrd")
            (rootfs / "usr/lib/systemd/system/gdm.service").write_text("", encoding="utf-8")
            (rootfs / "etc/systemd/system/display-manager.service").symlink_to(
                "/usr/lib/systemd/system/gdm.service"
            )
            (rootfs / "usr/share/themes/Localzet-Aurora-Blue/gtk-4.0/gtk.css").write_text(
                "window { color: #5799f5; }\n", encoding="utf-8"
            )
            desktop_deb = base / "desktop.deb"
            desktop_deb.write_bytes(b"test package")
            (stub_bin / "chroot").write_text(
                "#!/bin/sh\n"
                "printf 'chroot %s\\n' \"$*\" >> \"$COMMAND_LOG\"\n"
                "if [ \"$2\" = lsinitramfs ]; then "
                "printf '%s\\n' 'usr/lib/modules/test/kernel/drivers/pci/controller/vmd.ko'; "
                "exit 0; fi\n"
                "if [ \"$2\" = update-initramfs ] && [ \"${FAIL_UPDATE_INITRAMFS:-0}\" = 1 ]; then exit 7; fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            (stub_bin / "systemctl").write_text(
                "#!/bin/sh\nprintf 'systemctl %s\\n' \"$*\" >> \"$COMMAND_LOG\"\nexit 0\n",
                encoding="utf-8",
            )
            for name in ("mount", "umount"):
                (stub_bin / name).write_text(
                    "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$MOUNT_LOG\"\n"
                    "if [ \"$1\" = \"${FAIL_UNMOUNT_TARGET:-/no-match}\" ]; then exit 9; fi\n"
                    "exit 0\n",
                    encoding="utf-8",
                )
            for stub in (stub_bin / "chroot", stub_bin / "systemctl", stub_bin / "mount", stub_bin / "umount"):
                stub.chmod(0o755)

            command_log = base / "commands.log"
            mount_log = base / "mounts.log"
            env = os.environ.copy()
            env.update(
                {
                    "PATH": f"{stub_bin}:{env['PATH']}",
                    "COMMAND_LOG": str(command_log),
                    "MOUNT_LOG": str(mount_log),
                    "LOCALZET_REPO": str(ROOT),
                    "LOCALZET_DESKTOP_DEB": str(desktop_deb),
                }
            )
            result = subprocess.run(
                ["bash", str(ROOT / "packaging/live/customize-rootfs.sh"), str(rootfs)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            whitelabel = (rootfs / "usr/share/desktop-provision/whitelabel.yaml").read_text(
                encoding="utf-8"
            )
            self.assertIn('app-name: "Localzet OS"', whitelabel)
            self.assertIn("mode: standard", whitelabel)
            self.assertIn('accent-color: "#5799f5"', whitelabel)
            self.assertIn('elevated-button-color: "#5799f5"', whitelabel)
            self.assertIn('elevated-button-text-color: "#091120"', whitelabel)
            self.assertIn("vmd", (rootfs / "etc/initramfs-tools/modules").read_text(encoding="utf-8").splitlines())
            self.assertFalse((rootfs / "usr/lib/localzet/install-desktop-bootstrap.sh").exists())
            self.assertFalse((rootfs / "usr/lib/localzet/live-installer-mode").exists())
            self.assertFalse((rootfs / "usr/lib/systemd/system/localzet-desktop-bootstrap.service").exists())
            self.assertFalse((rootfs / "usr/lib/systemd/system/cloud-init.service.d/localzet-desktop-bootstrap.conf").exists())
            self.assertIn(
                f"systemctl --root={rootfs} enable localzet-live-ready.service NetworkManager.service",
                command_log.read_text(encoding="utf-8"),
            )
            self.assertNotIn("localzet-desktop-bootstrap.service", command_log.read_text(encoding="utf-8"))
            mounted = mount_log.read_text(encoding="utf-8")
            self.assertIn("--bind /dev", mounted)
            self.assertIn("-t proc proc", mounted)
            self.assertIn("-t sysfs sysfs", mounted)
            self.assertIn("-t tmpfs -o mode=755 tmpfs", mounted)
            self.assertIn("update-initramfs -u -k all", command_log.read_text(encoding="utf-8"))

            # A Live-only root has no installed initramfs. It must use the
            # independently verified upstream one without running chroot
            # update-initramfs or mounting runtime filesystems.
            (rootfs / "boot/initrd.img-test").unlink()
            casper = base / "upstream-initrd"
            casper.write_bytes(b"upstream initrd")
            native = stub_bin / "lsinitramfs"
            native.write_text("#!/bin/sh\nprintf '%s\\n' 'usr/lib/modules/test/kernel/drivers/pci/controller/vmd.ko'\n")
            native.chmod(0o755)
            live_env = env | {
                "LOCALZET_ROOTFS_PROFILE": "live",
                "LOCALZET_DISPOSABLE_VM": "1",
                "LOCALZET_BASE_ISO_VERIFIED": "1",
                "LOCALZET_CASPER_INITRD": str(casper),
            }
            command_log.write_text("")
            mount_log.write_text("")
            stale_launcher = rootfs / "etc/xdg/autostart/ubuntu-desktop-bootstrap.desktop"
            stale_launcher.parent.mkdir(parents=True, exist_ok=True)
            stale_launcher.touch()
            live = subprocess.run(
                ["bash", str(ROOT / "packaging/live/customize-rootfs.sh"), str(rootfs)],
                env=live_env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(live.returncode, 0, live.stdout + live.stderr)
            self.assertIn("PASS: Live profile uses verified upstream Casper initrd", live.stdout)
            self.assertEqual((rootfs / "usr/lib/localzet/live-installer-mode").read_text(), "none\n")
            self.assertTrue((rootfs / "etc/cloud/cloud-init.disabled").is_file())
            self.assertFalse(stale_launcher.exists())
            self.assertFalse((rootfs / "usr/lib/localzet/install-desktop-bootstrap.sh").exists())
            self.assertFalse((rootfs / "etc/sudoers.d/localzet-installer").exists())
            self.assertNotIn("update-initramfs", command_log.read_text())
            self.assertEqual(mount_log.read_text(), "")
            self.assertFalse((rootfs / "boot/initrd.img-test").exists())
            denied = subprocess.run(
                ["bash", str(ROOT / "packaging/live/customize-rootfs.sh"), str(rootfs)],
                env=live_env | {"LOCALZET_BASE_ISO_VERIFIED": "0"},
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn("requires a verified upstream Casper initrd", denied.stderr)
            native.write_text("#!/bin/sh\nprintf '%s\\n' 'no-vmd-driver'\n")
            denied = subprocess.run(
                ["bash", str(ROOT / "packaging/live/customize-rootfs.sh"), str(rootfs)],
                env=live_env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn("missing from verified Casper initrd", denied.stderr)
            (rootfs / "boot/initrd.img-test").write_bytes(b"initrd")

            failing_env = env | {
                "FAIL_UPDATE_INITRAMFS": "1",
                "FAIL_UNMOUNT_TARGET": str(rootfs / "run"),
            }
            failed = subprocess.run(
                ["bash", str(ROOT / "packaging/live/customize-rootfs.sh"), str(rootfs)],
                env=failing_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(failed.returncode, 7, failed.stdout + failed.stderr)
            self.assertIn("Failed to unmount rootfs runtime filesystems", failed.stderr)
            self.assertIn(str(rootfs / "run"), failed.stderr)

    def test_assembler_rejects_missing_base_iso_and_requires_official_casper_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            rootfs = base / "rootfs"
            rootfs.mkdir()
            result = subprocess.run(
                [
                    "bash",
                    str(ROOT / "scripts/assemble-live-iso.sh"),
                    str(rootfs),
                    str(base / "out.iso"),
                    str(base / "missing.iso"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((base / "out.iso").exists())

        assembler = (ROOT / "scripts/assemble-live-iso.sh").read_text(encoding="utf-8")
        for path in (
            "/casper/install-sources.yaml",
            "/casper/localzet.squashfs",
            "/md5sum.txt",
            "/boot/grub/grub.cfg",
        ):
            with self.subTest(path=path):
                self.assertIn(path, assembler)
        self.assertIn('grep -Fqx "\'$path\'" "$stage/base-files.txt"', assembler)

        required = (
            "'/casper/install-sources.yaml.backup'\n"
            "'/md5sum.txt'\n"
            "'/casper/vmlinuz'\n"
            "'/casper/initrd'\n"
            "'/boot/grub/grub.cfg'\n"
        )
        temporary, result = self.run_assembler_with_mocked_base(required)
        try:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("/casper/install-sources.yaml", result.stderr)
            patched_module = Path(temporary.name) / "live-rootfs/usr/lib/python3/dist-packages/cloudinit/config/cc_ubuntu_autoinstall.py"
            self.assertIn("ubuntu-desktop-bootstrap", patched_module.read_text(encoding="utf-8"))
            installed_module = Path(temporary.name) / "rootfs/usr/lib/python3/dist-packages/cloudinit/config/cc_ubuntu_autoinstall.py"
            self.assertNotIn("ubuntu-desktop-bootstrap", installed_module.read_text(encoding="utf-8"))
            self.assertFalse((Path(temporary.name) / "out.iso").exists())
        finally:
            temporary.cleanup()

    def test_assembler_rejects_an_installer_root_in_the_default_mode(self):
        for requested_mode in (None, "autoinstall-test"):
            with self.subTest(requested_mode=requested_mode):
                temporary, result = self.run_assembler_with_mocked_base("", requested_mode=requested_mode)
                try:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("installer mode does not match", result.stderr)
                    self.assertFalse((Path(temporary.name) / "out.iso").exists())
                finally:
                    temporary.cleanup()

    def test_assembler_test_mode_requires_disposable_build_acknowledgement(self):
        temporary, result = self.run_assembler_with_mocked_base("", disposable=False)
        try:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("require explicit disposable", result.stderr)
            self.assertFalse((Path(temporary.name) / "out.iso").exists())
        finally:
            temporary.cleanup()

    def test_assembler_preview_rechecks_prepared_root_for_accidental_packaging(self):
        temporary, result = self.run_assembler_with_mocked_base(
            "", root_mode="none", requested_mode=None, preview_privilege_residue=True,
        )
        try:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("artifact forbidden in Live preview", result.stderr)
            self.assertFalse((Path(temporary.name) / "out.iso").exists())
        finally:
            temporary.cleanup()

    def test_assembler_replays_original_boot_images_and_rewrites_installer_metadata(self):
        assembler = (ROOT / "scripts/assemble-live-iso.sh").read_text(encoding="utf-8")

        self.assertIn("-boot_image any replay", assembler)
        self.assertIn("/casper/localzet.squashfs", assembler)
        self.assertIn("/casper/localzet.manifest", assembler)
        self.assertIn("/casper/localzet.size", assembler)
        self.assertIn("/md5sum.txt", assembler)
        self.assertIn('python3 "$helper" rewrite', assembler)
        self.assertIn('patch-grub "$stage/tree/boot/grub/grub.cfg" \\', assembler)
        self.assertIn('"$stage/tree/boot/grub/grub.cfg" --layer "$casper_layer"', assembler)
        self.assertNotIn('"$stage/base-grub.cfg"', assembler)
        self.assertIn('casper_layer=localzet-live.squashfs', assembler)
        root_patch = 'python3 "$helper" enable-desktop-bootstrap-autoinstall "${live_cloud_init_modules[0]}"'
        self.assertIn(root_patch, assembler)
        self.assertLess(assembler.index(root_patch), assembler.index('mksquashfs "$root"'))
        self.assertIn('"$live_root"/usr/lib/python3/dist-packages/cloudinit/config/cc_ubuntu_autoinstall.py', assembler)
        self.assertNotIn("root_cloud_init_modules", assembler)
        self.assertIn('Full independent squashfs', assembler)
        self.assertNotIn('unsquashfs -no-progress -dest "$live_root"', assembler)
        self.assertNotIn('localzet.live.patched.squashfs', assembler)
        self.assertIn('printf -- "-rm \'%s\'\\n" "$path" >> "$remove_commands"', assembler)
        self.assertIn('-options_from_file "$remove_commands"', assembler)
        self.assertIn('compare-boot-catalogs', assembler)
        self.assertNotIn('Repacked ISO changed BIOS/UEFI boot entries', assembler)
        self.assertIn('"layerfs-path=$casper_layer"', assembler)
        self.assertIn('if [[ -f "$live_root/usr/lib/localzet/localzet-visual-test-mode" ]]; then', assembler)
        self.assertIn('append-kernel-parameter', assembler)
        self.assertIn('localzet.visual-test=1', assembler)
        self.assertIn('-extract /casper/initrd "$stage/base-initrd"', assembler)
        self.assertIn('[[ -s "$stage/base-initrd" ]]', assembler)
        self.assertIn('[[ "$path" == /casper/*.squashfs ]]', assembler)
        self.assertNotIn('/casper/filesystem.squashfs', assembler)

    def test_base_iso_rootfs_builder_merges_the_live_layer_above_install_layers(self):
        builder = (ROOT / "scripts/build-live-rootfs.sh").read_text(encoding="utf-8")

        self.assertIn('"$helper" rootfs-layers "$install_sources" "$build/base-files.txt"', builder)
        self.assertIn('-extract /boot/grub/grub.cfg "$boot_config"', builder)
        self.assertIn('--boot-config "$boot_config"', builder)
        self.assertIn('lower_dirs+=("$layer_mount")', builder)
        self.assertIn('for ((left=0, right=${#lower_dirs[@]}-1;', builder)
        self.assertIn('--name ubuntu-desktop-bootstrap --verify-existing', builder)
        self.assertIn('--name ubuntu-desktop-bootstrap --verify-absent', builder)
        self.assertNotIn('snap download', builder)
        self.assertIn('apt-get "${apt_options[@]}" install --yes --no-install-recommends --no-upgrade python3-pyatspi', builder)
        self.assertIn('if [[ "$profile" == live && "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then\n        chroot "$root" apt-get', builder)
        self.assertIn('chroot "$root" /usr/bin/python3 -c \'import pyatspi; import gi\'', builder)



if __name__ == "__main__":
    unittest.main()
