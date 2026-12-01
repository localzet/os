import hashlib
import importlib.util
import os
import json
import subprocess
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ci/check-redistribution-eligibility.py"
SPEC = importlib.util.spec_from_file_location("redistribution_gate", SCRIPT)
gate = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(gate)


class RedistributionGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "root"
        self.root.mkdir()
        self.inventory = {
            "status": "reviewed",
            "redistribution_approved": True,
            "license_review_required": [],
            "packages": [],
            "copyright_review_required": [],
        }
        self.office = {
            "source": {"mapping_status": "verified"},
            "licensing": {"redistribution_status": "verified"},
            "updates": {"status": "verified"},
        }
        self.usernet = {
            "source": {"build_mapping_status": "verified"},
            "licensing": {"license_review_status": "verified", "redistribution_status": "verified"},
        }
        self.netbird = {
            "assets": {
                "netbird": {"name": "netbird_0.83.1_linux_amd64.deb", "size": 4,
                            "sha256": hashlib.sha256(b"cli!").hexdigest()},
                "netbird-ui": {"name": "netbird-ui_0.83.1_linux_amd64.deb", "size": 3,
                               "sha256": hashlib.sha256(b"ui!").hexdigest()},
            },
            "source": {"mapping_status": "verified"},
            "licensing": {"license_review_status": "verified", "redistribution_status": "verified"},
            "updates": {"status": "verified"},
        }
        self.telegram = Path(self.temp.name) / "telegram"
        self.telegram.mkdir()
        app_ref = "app/org.telegram.desktop/x86_64/stable"
        runtime_ref = "runtime/org.gnome.Platform/x86_64/51"
        app_commit = "a" * 64
        runtime_commit = "8aba85f0de529e165481ae5e7162643aae8b85ef3522e09680b7fb7fa277dcac"
        self.runtime_ref = runtime_ref
        self.runtime_commit = runtime_commit
        refs = [
            (app_ref, app_commit, "6.2.0", "GPL-3.0", "LICENSE", b"Telegram GPL-3.0 fixture\n"),
            (runtime_ref, runtime_commit, "24.08", "MIT", "COPYING", b"Runtime MIT fixture\n"),
        ]
        runtime_value = runtime_ref.removeprefix("runtime/")
        app_info = (
            "ID: org.telegram.desktop\n"
            f"Ref: {app_ref}\n"
            "License: GPL-3.0\n"
            "Origin: flathub\n"
            f"Commit: {app_commit}\n"
            f"Runtime: {runtime_value}\n"
        )
        (self.telegram / "app-info.txt").write_text(app_info, encoding="utf-8")
        (self.telegram / "app-commit").write_text(app_commit + "\n", encoding="utf-8")
        (self.telegram / "permissions.txt").write_text("shared=network;filesystem=host;\n", encoding="utf-8")
        mask_text = (
            "runtime/org.freedesktop.Platform.GL.default/x86_64/*-extra\n"
            "runtime/org.freedesktop.Platform.codecs-extra/x86_64/*-extra\n"
        )
        (self.telegram / "masks.txt").write_text(mask_text, encoding="utf-8")
        manifest_dir = self.telegram / "manifests"
        manifest_dir.mkdir()
        installed_review = self.root / "usr/share/localzet/telegram-review"
        installed_review.mkdir(parents=True)
        installed_manifest_dir = installed_review / "manifests"
        installed_manifest_dir.mkdir()
        ref_rows = ["\t".join(("ref", "commit", "origin"))]
        provenance_rows = [
            "\t".join(("ref", "commit", "origin", "version", "license", "manifest_sha256", "license_file_count"))
        ]
        license_rows = ["\t".join(("ref", "path", "type", "target", "sha256"))]
        self.telegram_payloads = {}
        for ref, commit, version, license_id, license_path, license_bytes in refs:
            ref_rows.append("\t".join((ref, commit, "flathub")))
            manifest = {
                "id": ref,
                "modules": [{
                    "name": "fixture",
                    "sources": [{
                        "type": "archive",
                        "url": "https://example.invalid/source.tar.gz",
                        "sha256": "c" * 64,
                    }],
                }],
            }
            manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
            manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
            slug = ref.translate(str.maketrans({"/": "_", ".": "_"}))
            (manifest_dir / f"{slug}.json").write_bytes(manifest_bytes)
            (installed_manifest_dir / f"{slug}.json").write_bytes(manifest_bytes)
            kind, app_id, arch, ref_branch = ref.split("/")
            payload_root = (
                self.root / "var/lib/flatpak" / kind / app_id / arch / ref_branch / commit
                / "files"
            )
            payload_root.mkdir(parents=True)
            (payload_root / "manifest.json").write_bytes(manifest_bytes)
            license_root = payload_root / "share/licenses"
            license_root.mkdir(parents=True)
            (license_root / license_path).write_bytes(license_bytes)
            self.telegram_payloads[ref] = payload_root
            license_sha = hashlib.sha256(license_bytes).hexdigest()
            license_rows.append("\t".join((ref, license_path, "file", "", license_sha)))
            provenance_rows.append("\t".join((
                ref, commit, "flathub", version, license_id, manifest_sha, "1"
            )))
        for name, rows in (
            ("refs.tsv", ref_rows),
            ("provenance.tsv", provenance_rows),
            ("licenses.tsv", license_rows),
        ):
            (self.telegram / name).write_text("\n".join(rows) + "\n", encoding="utf-8")
        for name in ("app-commit", "app-info.txt", "permissions.txt", "masks.txt", "refs.tsv",
                     "provenance.tsv", "licenses.tsv"):
            (installed_review / name).write_bytes((self.telegram / name).read_bytes())
        for path in manifest_dir.iterdir():
            (installed_manifest_dir / path.name).write_bytes(path.read_bytes())
        desktop = self.root / "var/lib/flatpak/exports/share/applications/org.telegram.desktop.desktop"
        desktop.parent.mkdir(parents=True)
        desktop.write_text("[Desktop Entry]\nName=Telegram\n", encoding="utf-8")
        self.add_gl_extension_fixture()


    def add_gl_extension_fixture(self):
        base_ref = "runtime/org.freedesktop.Platform/x86_64/26.08"
        base_commit = "d" * 64
        gl_ref = "runtime/org.freedesktop.Platform.GL.default/x86_64/26.08"
        gl_commit = "e" * 64
        source_commit = "f" * 40
        base_manifest = {
            "id": base_ref,
            "modules": [{"name": "base", "sources": [{
                "type": "archive", "url": "https://example.invalid/runtime.tar.gz",
                "sha256": "a" * 64,
            }]}],
        }
        base_bytes = json.dumps(base_manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
        base_sha = hashlib.sha256(base_bytes).hexdigest()
        base_slug = base_ref.translate(str.maketrans({"/": "_", ".": "_"}))
        (self.telegram / "manifests" / f"{base_slug}.json").write_bytes(base_bytes)
        installed_review = self.root / "usr/share/localzet/telegram-review"
        (installed_review / "manifests" / f"{base_slug}.json").write_bytes(base_bytes)
        base_payload = (
            self.root / "var/lib/flatpak/runtime/org.freedesktop.Platform/x86_64/26.08"
            / base_commit / "files"
        )
        (base_payload / "share/licenses").mkdir(parents=True)
        (base_payload / "manifest.json").write_bytes(base_bytes)
        (base_payload / "share/licenses/COPYING").write_text("Freedesktop runtime MIT fixture\n", encoding="utf-8")
        self.telegram_payloads[base_ref] = base_payload
        base_license_sha = hashlib.sha256(b"Freedesktop runtime MIT fixture\n").hexdigest()

        gl_slug = gl_ref.translate(str.maketrans({"/": "_", ".": "_"}))
        element = (
            "# SPDX-License-Identifier: MIT\n"
            "kind: flatpak_image\n"
            "build-depends:\n"
            "  - elements/extensions/mesa/mesa-metainfo.bst\n"
            "  - elements/extensions/mesa/mesa.bst\n"
            "metadata:\n"
            "  Runtime:\n"
            "    name: org.freedesktop.Platform.GL.default\n"
            "  ExtensionOf:\n"
            "    ref: runtime/org.freedesktop.Platform/x86_64/26.08\n"
        )
        element_bytes = element.encode("utf-8")
        element_sha = hashlib.sha256(element_bytes).hexdigest()
        source_data = {
            "schema": "localzet.flatpak.buildstream.v1",
            "gitlab_commit_verified": True,
            "ref": gl_ref,
            "ostree_commit": gl_commit,
            "origin": "flathub",
            "version": "26.2.8",
            "license": "MIT",
            "source_repository": "https://gitlab.com/freedesktop-sdk/freedesktop-sdk",
            "source_commit": source_commit,
            "element": "elements/flatpak-images/mesa.bst",
            "element_sha256": element_sha,
        }
        source_bytes = (json.dumps(source_data, sort_keys=True, indent=2) + "\n").encode("utf-8")
        info_text = (
            "Mesa - Mesa - The 3D Graphics Library\n"
            "ID: org.freedesktop.Platform.GL.default\n"
            f"Ref: {gl_ref}\n"
            "Version: 26.2.8\n"
            "License: MIT\n"
            "Origin: flathub\n"
            f"Commit: {gl_commit}\n"
            f"Subject: {source_commit}\n"
        )
        metadata_text = (
            "[Runtime]\n"
            "name = org.freedesktop.Platform.GL.default\n"
            "runtime = org.freedesktop.Platform/x86_64/26.08\n"
            "sdk = org.freedesktop.Sdk/x86_64/26.08\n\n"
            "[ExtensionOf]\n"
            "ref = runtime/org.freedesktop.Platform/x86_64/26.08\n"
        )
        for name in ("sources", "infos", "metadata"):
            (self.telegram / name).mkdir(exist_ok=True)
            (installed_review / name).mkdir(exist_ok=True)
        (self.telegram / "manifests" / f"{gl_slug}.bst").write_bytes(element_bytes)
        (installed_review / "manifests" / f"{gl_slug}.bst").write_bytes(element_bytes)
        (self.telegram / "sources" / f"{gl_slug}.json").write_bytes(source_bytes)
        (installed_review / "sources" / f"{gl_slug}.json").write_bytes(source_bytes)
        (self.telegram / "infos" / f"{gl_slug}.txt").write_text(info_text, encoding="utf-8")
        (installed_review / "infos" / f"{gl_slug}.txt").write_text(info_text, encoding="utf-8")
        (self.telegram / "metadata" / f"{gl_slug}.ini").write_text(metadata_text, encoding="utf-8")
        (installed_review / "metadata" / f"{gl_slug}.ini").write_text(metadata_text, encoding="utf-8")
        gl_payload = (
            self.root / "var/lib/flatpak/runtime/org.freedesktop.Platform.GL.default/x86_64/26.08"
            / gl_commit / "files"
        )
        (gl_payload / "share/licenses").mkdir(parents=True)
        (gl_payload / "share/licenses/COPYING").write_text("Mesa MIT fixture\n", encoding="utf-8")
        self.telegram_payloads[gl_ref] = gl_payload
        gl_license_sha = hashlib.sha256(b"Mesa MIT fixture\n").hexdigest()

        with (self.telegram / "refs.tsv").open("a", encoding="utf-8") as stream:
            stream.write(f"{base_ref}\t{base_commit}\tflathub\n")
            stream.write(f"{gl_ref}\t{gl_commit}\tflathub\n")
        with (self.telegram / "provenance.tsv").open("a", encoding="utf-8") as stream:
            stream.write(f"{base_ref}\t{base_commit}\tflathub\t26.08\tMIT\t{base_sha}\t1\n")
            stream.write(f"{gl_ref}\t{gl_commit}\tflathub\t26.2.8\tMIT\t{element_sha}\t1\n")
        with (self.telegram / "licenses.tsv").open("a", encoding="utf-8") as stream:
            stream.write(f"{base_ref}\tCOPYING\tfile\t\t{base_license_sha}\n")
            stream.write(f"{gl_ref}\tCOPYING\tfile\t\t{gl_license_sha}\n")
        for name in ("refs.tsv", "provenance.tsv", "licenses.tsv"):
            (installed_review / name).write_bytes((self.telegram / name).read_bytes())

    def add_codecs_extra_fixture(self):
        ref = "runtime/org.freedesktop.Platform.codecs-extra/x86_64/26.08-extra"
        commit = "1" * 64
        source_commit = "2" * 40
        slug = ref.translate(str.maketrans({"/": "_", ".": "_"}))
        element = (
            "# SPDX-License-Identifier: MIT\n"
            "kind: flatpak_image\n"
            "build-depends:\n"
            "  - elements/extensions/codecs-extra/ffmpeg.bst\n"
            "metadata:\n"
            "  Runtime:\n"
            "    name: org.freedesktop.Platform.codecs-extra\n"
            "  ExtensionOf:\n"
            "    ref: runtime/org.freedesktop.Platform/x86_64/26.08\n"
        )
        element_bytes = element.encode("utf-8")
        element_sha = hashlib.sha256(element_bytes).hexdigest()
        source_data = {
            "schema": "localzet.flatpak.buildstream.v1",
            "gitlab_commit_verified": True,
            "ref": ref,
            "ostree_commit": commit,
            "origin": "flathub",
            "version": "26.08-extra",
            "license": "LGPL-2.1",
            "source_repository": "https://gitlab.com/freedesktop-sdk/freedesktop-sdk",
            "source_commit": source_commit,
            "element": "elements/flatpak-images/platform-codecs-extra.bst",
            "element_sha256": element_sha,
        }
        source_bytes = (json.dumps(source_data, sort_keys=True, indent=2) + "\n").encode("utf-8")
        info_text = (
            "Codecs Extra Extension - Patent-restricted codecs\n"
            "ID: org.freedesktop.Platform.codecs-extra\n"
            f"Ref: {ref}\n"
            "License: LGPL-2.1\n"
            "Origin: flathub\n"
            f"Commit: {commit}\n"
            f"Subject: {source_commit}\n"
        )
        metadata_text = (
            "[Runtime]\n"
            "name = org.freedesktop.Platform.codecs-extra\n\n"
            "[ExtensionOf]\n"
            "ref = runtime/org.freedesktop.Platform/x86_64/26.08\n"
        )
        installed_review = self.root / "usr/share/localzet/telegram-review"
        (self.telegram / "manifests" / f"{slug}.bst").write_bytes(element_bytes)
        (installed_review / "manifests" / f"{slug}.bst").write_bytes(element_bytes)
        (self.telegram / "sources" / f"{slug}.json").write_bytes(source_bytes)
        (installed_review / "sources" / f"{slug}.json").write_bytes(source_bytes)
        (self.telegram / "infos" / f"{slug}.txt").write_text(info_text, encoding="utf-8")
        (installed_review / "infos" / f"{slug}.txt").write_text(info_text, encoding="utf-8")
        (self.telegram / "metadata" / f"{slug}.ini").write_text(metadata_text, encoding="utf-8")
        (installed_review / "metadata" / f"{slug}.ini").write_text(metadata_text, encoding="utf-8")

        payload_root = (
            self.root / "var/lib/flatpak/runtime/org.freedesktop.Platform.codecs-extra/x86_64/26.08-extra"
            / commit / "files"
        )
        license_root = payload_root / "share/licenses"
        license_root.mkdir(parents=True)
        license_bytes = b"Freedesktop codecs-extra LGPL-2.1 fixture\n"
        (license_root / "COPYING").write_bytes(license_bytes)
        self.telegram_payloads[ref] = payload_root
        license_sha = hashlib.sha256(license_bytes).hexdigest()
        with (self.telegram / "refs.tsv").open("a", encoding="utf-8") as stream:
            stream.write(f"{ref}\t{commit}\tflathub\n")
        with (self.telegram / "provenance.tsv").open("a", encoding="utf-8") as stream:
            stream.write(
                f"{ref}\t{commit}\tflathub\t26.08-extra\tLGPL-2.1\t{element_sha}\t1\n"
            )
        with (self.telegram / "licenses.tsv").open("a", encoding="utf-8") as stream:
            stream.write(f"{ref}\tCOPYING\tfile\t\t{license_sha}\n")
        for name in ("refs.tsv", "provenance.tsv", "licenses.tsv"):
            (installed_review / name).write_bytes((self.telegram / name).read_bytes())

    def add_license_symlink(self, ref, relative, target, digest=None):
        payload = self.telegram_payloads[ref]
        link = payload / "share/licenses" / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        if digest is None:
            kind = ref.split("/", 1)[0]
            mount_prefix = "/app" if kind == "app" else "/usr"
            if os.path.isabs(target):
                if target != mount_prefix and not target.startswith(mount_prefix + "/"):
                    raise AssertionError("Fixture absolute symlink is outside its Flatpak mount")
                resolved = payload / target[len(mount_prefix):].lstrip("/")
            else:
                resolved = link.parent / target
            digest = hashlib.sha256(resolved.resolve(strict=True).read_bytes()).hexdigest()
        with (self.telegram / "licenses.tsv").open("a", encoding="utf-8") as stream:
            stream.write(f"{ref}\t{relative}\tsymlink\t{target}\t{digest}\n")
        provenance = self.telegram / "provenance.tsv"
        rows = provenance.read_text(encoding="utf-8").splitlines()
        updated = False
        for index, row in enumerate(rows):
            fields = row.split("\t")
            if len(fields) == 7 and fields[0] == ref:
                fields[6] = str(int(fields[6]) + 1)
                rows[index] = "\t".join(fields)
                updated = True
                break
        if not updated:
            raise AssertionError(f"Missing provenance row for {ref}")
        provenance.write_text("\n".join(rows) + "\n", encoding="utf-8")
        installed = self.root / "usr/share/localzet/telegram-review"
        for name in ("licenses.tsv", "provenance.tsv"):
            (installed / name).write_bytes((self.telegram / name).read_bytes())

    def add_empty_build_license_placeholder(self, ref, with_sibling_license=True):
        payload = self.telegram_payloads[ref]
        component = payload / "share/licenses/freedesktop-sdk/zstd"
        new_license_rows = []
        if with_sibling_license:
            component.mkdir(parents=True, exist_ok=True)
            license_bytes = b"Zstandard BSD license fixture\n"
            (component / "LICENSE").write_bytes(license_bytes)
            new_license_rows.append((
                "freedesktop-sdk/zstd/LICENSE", "file", "",
                hashlib.sha256(license_bytes).hexdigest(),
            ))
        placeholder = component / "build/LICENSE"
        placeholder.parent.mkdir(parents=True, exist_ok=True)
        placeholder.write_bytes(b"")
        new_license_rows.append((
            "freedesktop-sdk/zstd/build/LICENSE", "empty-placeholder", "",
            hashlib.sha256(b"").hexdigest(),
        ))
        with (self.telegram / "licenses.tsv").open("a", encoding="utf-8") as stream:
            for relative, entry_type, target, digest in new_license_rows:
                stream.write(f"{ref}\t{relative}\t{entry_type}\t{target}\t{digest}\n")
        provenance = self.telegram / "provenance.tsv"
        rows = provenance.read_text(encoding="utf-8").splitlines()
        for index, row in enumerate(rows):
            fields = row.split("\t")
            if len(fields) == 7 and fields[0] == ref:
                fields[6] = str(int(fields[6]) + len(new_license_rows))
                rows[index] = "\t".join(fields)
                break
        else:
            raise AssertionError(f"Missing provenance row for {ref}")
        provenance.write_text("\n".join(rows) + "\n", encoding="utf-8")
        installed = self.root / "usr/share/localzet/telegram-review"
        for name in ("licenses.tsv", "provenance.tsv"):
            (installed / name).write_bytes((self.telegram / name).read_bytes())

    def evaluate(self):
        return gate.evaluate(self.root, self.inventory, self.office, self.usernet,
                             self.netbird, self.telegram)

    def test_verified_minimal_inventory_is_allowed(self):
        self.assertTrue(self.evaluate()["allowed"])

    def test_cached_netbird_debs_block_when_source_or_license_unverified(self):
        cache = self.root / "usr/share/localzet/network-preload/netbird"
        cache.mkdir(parents=True)
        (cache / "netbird_0.83.1_linux_amd64.deb").write_bytes(b"cli!")
        (cache / "netbird-ui_0.83.1_linux_amd64.deb").write_bytes(b"ui!")
        self.netbird["source"]["mapping_status"] = "unverified"
        result = self.evaluate()
        self.assertTrue(result["netbird_bundled"])
        self.assertFalse(result["allowed"])
        self.assertTrue(any("NetBird is installed or bundled" in item for item in result["blockers"]))

    def test_cached_netbird_requires_exact_complete_package_set(self):
        cache = self.root / "usr/share/localzet/network-preload/netbird"
        cache.mkdir(parents=True)
        (cache / "netbird_0.83.1_linux_amd64.deb").write_bytes(b"cli!")
        self.assertFalse(self.evaluate()["allowed"])

    def test_cached_netbird_requires_exact_hashes(self):
        cache = self.root / "usr/share/localzet/network-preload/netbird"
        cache.mkdir(parents=True)
        (cache / "netbird_0.83.1_linux_amd64.deb").write_bytes(b"evil")
        (cache / "netbird-ui_0.83.1_linux_amd64.deb").write_bytes(b"ui!")
        self.assertFalse(self.evaluate()["allowed"])

    def test_cached_netbird_symlink_blocks(self):
        cache = self.root / "usr/share/localzet/network-preload/netbird"
        cache.mkdir(parents=True)
        target = self.root / "target.deb"
        target.write_bytes(b"cli!")
        (cache / "netbird_0.83.1_linux_amd64.deb").symlink_to(target)
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_usernet_blocks_until_mapping_and_license_review(self):
        self.inventory["packages"] = [{"binary": "usernet"}]
        self.usernet["licensing"]["license_review_status"] = "pending"
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_onlyoffice_blocks_until_source_and_updates_verified(self):
        office = self.root / "opt/onlyoffice/desktopeditors"
        office.mkdir(parents=True)
        self.office["source"]["mapping_status"] = "unverified"
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_package_inventory_detects_onlyoffice_without_payload_paths(self):
        self.inventory["packages"] = [{
            "binary": "onlyoffice-desktopeditors:amd64",
            "package": "onlyoffice-desktopeditors",
            "version": "10.0.0-169",
        }]
        result = self.evaluate()
        self.assertTrue(result["office_installed"])
        self.office["source"]["mapping_status"] = "unverified"
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_netbird_packages_block_without_corresponding_source_and_license_review(self):
        self.inventory["packages"] = [{
            "binary": "netbird:amd64", "package": "netbird", "version": "0.83.1",
        }]
        result = self.evaluate()
        self.assertTrue(result["netbird_installed"])
        self.assertTrue(result["netbird_present"])
        self.assertFalse(result["allowed"])
        self.assertTrue(any("NetBird is installed or bundled" in item for item in result["blockers"]))

    def test_unreviewed_package_inventory_blocks_even_when_notices_exist(self):
        self.inventory["status"] = "review-required"
        self.inventory["redistribution_approved"] = False
        self.inventory["license_review_required"] = ["example-package"]
        result = self.evaluate()
        self.assertFalse(result["allowed"])
        self.assertTrue(any("not approved for redistribution" in item for item in result["blockers"]))

    def test_false_redistribution_approval_blocks(self):
        self.inventory["redistribution_approved"] = False
        self.assertFalse(self.evaluate()["allowed"])

    def test_pending_license_review_blocks_even_if_approval_flag_is_true(self):
        self.inventory["license_review_required"] = ["example-package"]
        self.assertFalse(self.evaluate()["allowed"])

    def test_missing_license_review_inventory_is_incomplete(self):
        del self.inventory["license_review_required"]
        with self.assertRaisesRegex(ValueError, "Package inventory is incomplete"):
            self.evaluate()

    def test_missing_copyright_blocks(self):
        self.inventory["copyright_review_required"] = ["example-package"]
        self.assertFalse(self.evaluate()["allowed"])

    def test_flatpak_license_symlink_inside_same_ref_is_verified(self):
        ref = "app/org.telegram.desktop/x86_64/stable"
        payload = self.telegram_payloads[ref]
        target = payload / "share/doc/copyright"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"Telegram GPL-3.0 fixture\n")
        self.add_license_symlink(ref, "LICENSE-ALIAS", "../doc/copyright")
        self.assertTrue(self.evaluate()["allowed"])

    def test_flatpak_license_symlink_cannot_escape_its_ref(self):
        ref = "app/org.telegram.desktop/x86_64/stable"
        outside = self.root / "outside-license"
        outside.write_bytes(b"external license text\n")
        self.add_license_symlink(
            ref, "ESCAPED-LICENSE", str(outside),
            hashlib.sha256(outside.read_bytes()).hexdigest(),
        )
        self.assertFalse(self.evaluate()["allowed"])

    def test_flatpak_runtime_absolute_license_symlink_is_resolved_inside_usr_mount(self):
        ref = "runtime/org.gnome.Platform/x86_64/51"
        payload = self.telegram_payloads[ref]
        target = payload / "share/doc/SDL3_ttf/copyright"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"SDL3_ttf license text\n")
        self.add_license_symlink(
            ref, "SDL3_ttf/LICENSE.txt", "/usr/share/doc/SDL3_ttf/copyright"
        )
        self.assertTrue(self.evaluate()["allowed"])

    def test_flatpak_app_absolute_license_symlink_is_resolved_inside_app_mount(self):
        ref = "app/org.telegram.desktop/x86_64/stable"
        payload = self.telegram_payloads[ref]
        target = payload / "share/doc/SDL3_ttf/copyright"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"SDL3_ttf app license text\n")
        self.add_license_symlink(
            ref, "SDL3_ttf/LICENSE.txt", "/app/share/doc/SDL3_ttf/copyright"
        )
        self.assertTrue(self.evaluate()["allowed"])

    def test_flatpak_absolute_license_symlink_cannot_cross_ref_mounts(self):
        ref = "app/org.telegram.desktop/x86_64/stable"
        payload = self.telegram_payloads[ref]
        target = payload / "share/doc/copyright"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"cross mount license text\n")
        self.add_license_symlink(
            ref, "CROSS-MOUNT", "/usr/share/doc/copyright",
            hashlib.sha256(target.read_bytes()).hexdigest(),
        )
        self.assertFalse(self.evaluate()["allowed"])

    def test_flatpak_license_symlink_target_is_pinned(self):
        ref = "app/org.telegram.desktop/x86_64/stable"
        payload = self.telegram_payloads[ref]
        doc = payload / "share/doc"
        doc.mkdir(parents=True, exist_ok=True)
        (doc / "first").write_bytes(b"same license bytes\n")
        (doc / "second").write_bytes(b"same license bytes\n")
        self.add_license_symlink(ref, "LICENSE-ALIAS", "../doc/first")
        link = payload / "share/licenses/LICENSE-ALIAS"
        link.unlink()
        link.symlink_to("../doc/second")
        self.assertFalse(self.evaluate()["allowed"])

    def test_flatpak_license_dangling_symlink_blocks(self):
        ref = "app/org.telegram.desktop/x86_64/stable"
        self.add_license_symlink(
            ref, "MISSING-LICENSE", "missing-license",
            hashlib.sha256(b"missing").hexdigest(),
        )
        self.assertFalse(self.evaluate()["allowed"])

    def test_flatpak_license_directory_symlink_blocks(self):
        ref = "app/org.telegram.desktop/x86_64/stable"
        payload = self.telegram_payloads[ref]
        target = payload / "share/doc"
        target.mkdir(parents=True, exist_ok=True)
        (payload / "share/licenses" / "docs").symlink_to(target, target_is_directory=True)
        self.assertFalse(self.evaluate()["allowed"])


    def test_pinned_gnome_runtime_empty_build_placeholder_is_recorded_with_real_license(self):
        self.add_empty_build_license_placeholder(self.runtime_ref)
        self.assertTrue(self.evaluate()["allowed"])

    def test_pinned_freedesktop_26_08_runtime_empty_build_placeholder_is_recorded_with_real_license(self):
        ref = "runtime/org.freedesktop.Platform/x86_64/26.08"
        commit = "95c9b964fabab97a570f3f11660ff1590215c20a474b04bee37f15d7a394b631"
        payload = Path(self.temp.name) / "freedesktop-26.08"
        component = payload / "share/licenses/freedesktop-sdk/zstd"
        component.mkdir(parents=True)
        (component / "LICENSE").write_bytes(b"Zstandard BSD license fixture\n")
        placeholder = component / "build/LICENSE"
        placeholder.parent.mkdir(parents=True)
        placeholder.write_bytes(b"")
        self.assertTrue(gate.empty_build_license_placeholder(
            payload, placeholder, "runtime", ref, commit
        ))
        self.assertIsNotNone(gate.safe_license_target(
            payload, placeholder, "empty-placeholder", "", "runtime", ref, commit
        ))
        self.assertFalse(gate.empty_build_license_placeholder(
            payload, placeholder, "runtime", ref, "f" * 64
        ))

    def test_freedesktop_26_08_placeholder_without_component_license_blocks(self):
        ref = "runtime/org.freedesktop.Platform/x86_64/26.08"
        commit = "95c9b964fabab97a570f3f11660ff1590215c20a474b04bee37f15d7a394b631"
        payload = Path(self.temp.name) / "freedesktop-26.08-empty"
        placeholder = payload / "share/licenses/freedesktop-sdk/zstd/build/LICENSE"
        placeholder.parent.mkdir(parents=True)
        placeholder.write_bytes(b"")
        self.assertFalse(gate.empty_build_license_placeholder(
            payload, placeholder, "runtime", ref, commit
        ))

    def test_empty_build_placeholder_without_component_license_blocks(self):
        self.add_empty_build_license_placeholder(self.runtime_ref, with_sibling_license=False)
        self.assertFalse(self.evaluate()["allowed"])

    def test_empty_build_placeholder_is_bound_to_exact_runtime_commit(self):
        self.add_empty_build_license_placeholder(self.runtime_ref)
        payload = self.telegram_payloads[self.runtime_ref]
        placeholder = payload / "share/licenses/freedesktop-sdk/zstd/build/LICENSE"
        self.assertIsNone(gate.safe_license_target(
            payload, placeholder, "empty-placeholder", "", "runtime",
            self.runtime_ref, "f" * 64,
        ))

    def test_empty_license_outside_pinned_build_path_blocks(self):
        payload = self.telegram_payloads[self.runtime_ref]
        empty = payload / "share/licenses/EMPTY-LICENSE"
        empty.write_bytes(b"")
        self.assertFalse(gate.empty_build_license_placeholder(
            payload, empty, "runtime", self.runtime_ref, self.runtime_commit
        ))

    def test_empty_build_placeholder_symlink_blocks(self):
        payload = self.telegram_payloads[self.runtime_ref]
        component = payload / "share/licenses/freedesktop-sdk/zstd"
        component.mkdir(parents=True, exist_ok=True)
        (component / "LICENSE").write_bytes(b"Zstandard BSD license fixture\n")
        placeholder = component / "build/LICENSE"
        placeholder.parent.mkdir(parents=True, exist_ok=True)
        placeholder.symlink_to("../LICENSE")
        self.assertFalse(gate.empty_build_license_placeholder(
            payload, placeholder, "runtime", self.runtime_ref, self.runtime_commit
        ))

    def test_gl_extension_source_commit_must_match_signed_subject(self):
        slug = "runtime_org_freedesktop_Platform_GL_default_x86_64_26_08"
        info = self.telegram / "infos" / f"{slug}.txt"
        installed = self.root / "usr/share/localzet/telegram-review/infos" / f"{slug}.txt"
        tampered = info.read_text(encoding="utf-8").replace("Subject: " + "f" * 40,
                                                            "Subject: " + "a" * 40)
        info.write_text(tampered, encoding="utf-8")
        installed.write_text(tampered, encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_gl_extension_element_hash_must_match_pinned_source_receipt(self):
        slug = "runtime_org_freedesktop_Platform_GL_default_x86_64_26_08"
        manifest = self.telegram / "manifests" / f"{slug}.bst"
        installed = self.root / "usr/share/localzet/telegram-review/manifests" / f"{slug}.bst"
        tampered = manifest.read_text(encoding="utf-8") + "# altered\n"
        manifest.write_text(tampered, encoding="utf-8")
        installed.write_text(tampered, encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_gl_extension_requires_the_declared_base_runtime(self):
        slug = "runtime_org_freedesktop_Platform_GL_default_x86_64_26_08"
        metadata = self.telegram / "metadata" / f"{slug}.ini"
        installed = self.root / "usr/share/localzet/telegram-review/metadata" / f"{slug}.ini"
        changed = metadata.read_text(encoding="utf-8").replace(
            "runtime/org.freedesktop.Platform/x86_64/26.08",
            "runtime/org.freedesktop.Platform/x86_64/25.08",
        )
        metadata.write_text(changed, encoding="utf-8")
        installed.write_text(changed, encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_gl_extension_license_hash_is_verified(self):
        gl_ref = "runtime/org.freedesktop.Platform.GL.default/x86_64/26.08"
        payload = self.telegram_payloads[gl_ref]
        (payload / "share/licenses/COPYING").write_text("tampered Mesa license\n", encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_missing_installed_telegram_app_blocks_even_with_valid_review_metadata(self):
        desktop = self.root / "var/lib/flatpak/exports/share/applications/org.telegram.desktop.desktop"
        desktop.unlink()
        self.assertFalse(self.evaluate()["allowed"])

    def test_installed_telegram_commit_must_match_reviewed_commit(self):
        commit = self.root / "usr/share/localzet/telegram-review/app-commit"
        commit.write_text("b" * 64 + "\n", encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_missing_telegram_identity_blocks(self):
        (self.telegram / "refs.tsv").write_text("", encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_telegram_payload_license_hash_mismatch_blocks(self):
        payload = self.telegram_payloads["app/org.telegram.desktop/x86_64/stable"]
        (payload / "share/licenses/LICENSE").write_bytes(b"tampered license\n")
        self.assertFalse(self.evaluate()["allowed"])

    def test_telegram_payload_manifest_must_match_reviewed_source(self):
        payload = self.telegram_payloads["runtime/org.gnome.Platform/x86_64/51"]
        (payload / "manifest.json").write_text("{}", encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_patent_restricted_codecs_extension_blocks_even_with_source_receipt(self):
        self.add_codecs_extra_fixture()
        self.assertFalse(self.evaluate()["allowed"])

    def test_patent_restricted_mesa_extra_branch_blocks(self):
        ref = "runtime/org.freedesktop.Platform.GL.default/x86_64/26.08-extra"
        commit = "f" * 64
        with (self.telegram / "refs.tsv").open("a", encoding="utf-8") as stream:
            stream.write(f"{ref}\t{commit}\tflathub\n")
        with (self.telegram / "provenance.tsv").open("a", encoding="utf-8") as stream:
            stream.write(
                f"{ref}\t{commit}\tflathub\t26.08-extra\tMIT\t"
                + "a" * 64 + "\t1\n"
            )
        installed = self.root / "usr/share/localzet/telegram-review"
        for name in ("refs.tsv", "provenance.tsv"):
            (installed / name).write_bytes((self.telegram / name).read_bytes())
        self.assertFalse(self.evaluate()["allowed"])

    def test_missing_patent_codec_mask_blocks(self):
        masks = self.telegram / "masks.txt"
        masks.write_text(
            "runtime/org.freedesktop.Platform.GL.default/x86_64/*-extra\n",
            encoding="utf-8",
        )
        installed = self.root / "usr/share/localzet/telegram-review/masks.txt"
        installed.write_text(masks.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertFalse(self.evaluate()["allowed"])

    def test_missing_installed_mask_receipt_blocks(self):
        installed = self.root / "usr/share/localzet/telegram-review/masks.txt"
        installed.unlink()
        self.assertFalse(self.evaluate()["allowed"])

    def test_preload_flatpak_info_is_written_as_snapshot_not_copied_as_path(self):
        script_path = ROOT / "scripts/install-telegram-rootfs.sh"
        script = script_path.read_text(encoding="utf-8")
        self.assertIn('info="$(flatpak info --system "$ref")"', script)
        self.assertIn('printf \'%s\\n\' "$info" > "$receipt/infos/$slug.txt"', script)
        self.assertNotIn('cp -- "$info" "$receipt/infos/$slug.txt"', script)
        syntax = subprocess.run(["bash", "-n", str(script_path)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        self.assertEqual(script.count("for kind in app runtime; do"), 1)


if __name__ == "__main__":
    unittest.main()
