"""Dry checks for the isolated Secure Boot CI acquisition and activation."""
import hashlib
import importlib.util
from io import BytesIO
import lzma
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import yaml


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "secure_preview_acquisition", REPO / "scripts/fetch-secure-boot-preview-inputs.py")
fetcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fetcher)


def digest(value):
    return hashlib.sha256(value).hexdigest()


class SecureBootCiHookTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_transport_refusals_report_only_fixed_asset_and_kind(self):
        target = self.root / "SHA256SUMS"
        url = "https://releases.ubuntu.com/26.04.1/SHA256SUMS"
        failures = (
            (HTTPError(url, 404, "sensitive response text", {}, None), "http-404"),
            (URLError("sensitive connection text"), "connection"),
            (OSError("sensitive path text"), "io"),
        )
        for failure, kind in failures:
            with self.subTest(kind=kind), patch.object(fetcher.request, "build_opener") as opener:
                opener.return_value.open.side_effect = failure
                with self.assertRaises(fetcher.Refused) as refused:
                    fetcher.fetch(url, target, maximum=256)
                self.assertEqual(str(refused.exception), f"canonical-input-transport:cd-checksums:{kind}")
                self.assertFalse(target.exists())

    def test_isolated_default_off_job_requires_manual_or_exact_reviewed_draft(self):
        path = REPO / ".github/workflows/secure-boot-preview.yml"
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        triggers = workflow.get("on", workflow.get(True))
        inputs = triggers["workflow_dispatch"]["inputs"]
        self.assertIs(inputs["prove_secure_boot_preview"]["default"], False)
        self.assertEqual(inputs["prove_secure_boot_preview"]["type"], "boolean")
        self.assertEqual(set(triggers), {"workflow_dispatch", "pull_request"})
        self.assertEqual(triggers["pull_request"]["types"], ["synchronize"])
        self.assertNotIn("pull_request_target", triggers)
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(set(workflow["jobs"]), {"preview"})
        job = workflow["jobs"]["preview"]
        self.assertEqual(job["runs-on"], "ubuntu-26.04")
        selector = " ".join(job["if"].split())
        manual = (
            "(github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/fix/installer-gtk-live-activation' "
            "&& inputs.prove_secure_boot_preview == true)"
        )
        exact_draft = (
            "(github.event_name == 'pull_request' && github.event.action == 'synchronize' && "
            "github.ref == 'refs/pull/235/merge' && github.event.pull_request.number == 235 && "
            "github.event.pull_request.draft == true && "
            "github.event.pull_request.head.repo.full_name == 'localzet/os' && "
            "github.event.pull_request.head.ref == 'fix/installer-gtk-live-activation' && "
            "github.event.pull_request.base.repo.full_name == 'localzet/os' && "
            "github.event.pull_request.base.ref == 'main' && "
            "github.event.after == github.event.pull_request.head.sha && "
            "github.event.before == '615e3b9a8e09cfdd685191764377d3b15236709b')"
        )
        self.assertEqual(selector, "${{ github.repository == 'localzet/os' && ( "
                         + manual + " || " + exact_draft + " ) }}")
        # Require the identical reviewed-advance clause in the existing positive,
        # login, fault, and timeout selectors; only manual choices differ.
        original = REPO / ".github/workflows/uefi-install-smoke.yml"
        install = yaml.safe_load(original.read_text(encoding="utf-8"))["jobs"]["install"]
        selectors = [install["timeout-minutes"], *(install["env"][key] for key in (
            "LOCALZET_DISPOSABLE_OFFLINE_EXERCISE",
            "LOCALZET_DISPOSABLE_OFFLINE_TTY_LOGIN",
            "LOCALZET_DISPOSABLE_PAUSED_FAULT_PROOF",
        ))]
        self.assertTrue(all(exact_draft in " ".join(control.split()) for control in selectors))
        self.assertEqual(job["steps"][0]["with"]["ref"], "${{ github.event.pull_request.head.sha || github.sha }}")
        self.assertFalse(job.get("continue-on-error"))
        self.assertFalse(job["steps"][0]["with"]["persist-credentials"])

    def test_no_upload_or_ordinary_live_paths_and_exact_no_disk_validator(self):
        path = REPO / ".github/workflows/secure-boot-preview.yml"
        raw = path.read_text(encoding="utf-8")
        workflow = yaml.safe_load(raw)
        script = workflow["jobs"]["preview"]["steps"][-1]["run"]
        self.assertNotIn("upload-artifact", raw)
        self.assertNotIn("gh release", raw)
        self.assertNotIn("dist/localzet-dev.iso", raw)
        self.assertNotIn("qemu-iso-smoke.py", raw)
        self.assertIn('test "$RUNNER_ENVIRONMENT" = github-hosted', script)
        self.assertIn('\"$work/localzet-secure-boot-preview-test.iso\"', script)
        self.assertIn('LOCALZET_ROOTFS_PROFILE=live LOCALZET_LIVE_VISUAL_TEST=1 LOCALZET_SECURE_BOOT_PREVIEW_TEST=1', script)
        self.assertIn('chmod 0400 "$iso" "$iso.sha256"', script)
        self.assertIn('umask 077', script)
        self.assertIn('(umask 022; "$@")', script)
        self.assertIn("fetch-secure-boot-preview-inputs.py", script)
        self.assertIn("qemu-secure-boot-preview.py", script)
        self.assertIn('--packages "$work/inputs/Packages" --ovmf-deb "$work/inputs/ovmf.deb"', script)
        self.assertIn("--disposable-ci --accel kvm", script)
        self.assertNotIn("--accel tcg", script)
        self.assertNotIn("--exercise-install", script)
        self.assertNotIn("$GITHUB_TOKEN", raw)

    def test_fetch_only_canonical_endpoints_and_same_cd_asset_redirects(self):
        cd = "https://releases.ubuntu.com/26.04.1/"
        archive = "https://archive.ubuntu.com/ubuntu/"
        base = archive + "dists/resolute-updates/"
        hashed = base + "main/binary-amd64v3/by-hash/SHA256/" + "a" * 64
        package = archive + "pool/main/e/edk2/ovmf-generic_2025.11-3ubuntu7.4_all.deb"
        for url in (cd + "SHA256SUMS", cd + "SHA256SUMS.gpg", cd + fetcher.proof.UBUNTU_ISO,
                    base + "InRelease", hashed, package):
            with self.subTest(url=url):
                self.assertTrue(fetcher.approved_url(url))
        for url in (
            cd.replace("https:", "http:") + "SHA256SUMS",
            cd.replace("releases.", "releases.evil.") + "SHA256SUMS",
            cd.replace("releases.", "someone@releases.") + "SHA256SUMS",
            cd + "SHA256SUMS?redirect=evil",
            cd + "SHA256SUMS#ambiguous",
            cd + "anything.iso",
            cd.replace("/26.04.1/", "/%32%36.04.1/") + "SHA256SUMS",
            base.replace("resolute-updates", "untrusted-pocket") + "InRelease",
            hashed.replace("amd64v3", "arm64"),
            package.replace("/main/", "/universe/"),
            package.replace("ovmf-generic", "ovmf-snakeoil"),
            base + "../InRelease",
        ):
            with self.subTest(url=url):
                self.assertFalse(fetcher.approved_url(url))

        self.assertTrue(fetcher.approved_redirect(cd + "SHA256SUMS",
                                                   "https://releases.ubuntu.com/resolute/SHA256SUMS"))
        self.assertFalse(fetcher.approved_redirect(cd + "SHA256SUMS", cd + "SHA256SUMS.gpg"))
        self.assertFalse(fetcher.approved_redirect(cd + "SHA256SUMS", base + "InRelease"))
        self.assertFalse(fetcher.approved_redirect(hashed, package))
        with patch.object(fetcher.request, "build_opener") as connect:
            with self.assertRaisesRegex(fetcher.Refused, "unapproved-canonical-endpoint"):
                fetcher.fetch("https://example.invalid/anything", self.root / "download", maximum=100)
        connect.assert_not_called()

    def fixture(self):
        package = b"exact synthetic .deb, not installed or executed"
        version = "2025.11-3ubuntu7.4"
        path = f"pool/main/e/edk2/ovmf-generic_{version}_all.deb"
        raw = (f"Package: ovmf-generic\nArchitecture: all\nVersion: {version}\n"
               f"Filename: {path}\nSize: {len(package)}\nSHA256: {digest(package)}\n\n").encode()
        compressed = lzma.compress(raw)
        release = (f"Origin: Ubuntu\nSuite: {fetcher.POCKET}\nCodename: resolute\n"
                   f"Architectures: amd64 {fetcher.ARCH}\nComponents: main restricted\nAcquire-By-Hash: yes\n"
                   f"SHA256:\n {digest(raw)} {len(raw)} {fetcher.INDEX}\n"
                   f" {digest(compressed)} {len(compressed)} {fetcher.INDEX}.xz\n").encode()
        iso = b"synthetic Ubuntu media"
        sums = f"{digest(iso)} *{fetcher.proof.UBUNTU_ISO}\n".encode()
        cd = "https://releases.ubuntu.com/26.04.1/"
        archive = "https://archive.ubuntu.com/ubuntu/"
        pocket = archive + f"dists/{fetcher.POCKET}/"
        hashed = pocket + fetcher.INDEX.rsplit("/", 1)[0] + "/by-hash/SHA256/" + digest(compressed)
        replies = {
            pocket + "InRelease": b"synthetic authenticated archive envelope",
            hashed: compressed,
            archive + path: package,
            cd + "SHA256SUMS": sums,
            cd + "SHA256SUMS.gpg": b"synthetic CD signature",
            cd + fetcher.proof.UBUNTU_ISO: iso,
        }
        return release, replies, (version, digest(package), digest(iso)), hashed

    def fake_transport(self, replies):
        def read(url, dest, *, maximum, expected=None, duration=120):
            self.assertTrue(fetcher.approved_url(url))
            return fetcher.copy_checked(BytesIO(replies[url]), dest, maximum=maximum,
                                        deadline=time.monotonic() + duration, expected=expected)
        return read

    def fake_gpg(self, release):
        def verify(_root, files, *, clear=None, signers=None):
            # Real signature checking remains in the reused verifier; only its
            # authenticated result is mocked to test the acquisition ordering.
            if files[0].name == "InRelease":
                self.assertIsNotNone(clear)
                self.assertIsNone(signers)
                clear.write_bytes(release)
            else:
                self.assertEqual([x.name for x in files], ["SHA256SUMS.gpg", "SHA256SUMS"])
                self.assertEqual(signers, fetcher.proof.CD_SIGNERS)
        return verify

    def test_signed_compressed_and_raw_indices_gate_exact_package_and_cd_input(self):
        release, replies, (version, package_hash, iso_hash), _ = self.fixture()
        with (patch.object(fetcher.proof, "verify_gpg", side_effect=self.fake_gpg(release)) as gpg,
              patch.object(fetcher, "fetch", side_effect=self.fake_transport(replies)) as read):
            report = fetcher.stage(self.root)
        self.assertEqual(report, {
            "result": "canonical-inputs-authenticated", "ovmf_package_version": version,
            "ovmf_package_sha256": package_hash, "upstream_iso_sha256": iso_hash,
        })
        self.assertEqual(gpg.call_count, 3)  # Archive before selection, package recheck, CD signature.
        self.assertTrue(read.call_args_list[-1].args[0].endswith(fetcher.proof.UBUNTU_ISO))
        self.assertEqual(digest((self.root / "ovmf.deb").read_bytes()), package_hash)

    def test_tampered_compressed_or_raw_index_prevents_package_and_iso_download(self):
        release, replies, _, hashed = self.fixture()
        for case in ("compressed", "raw"):
            with self.subTest(case=case):
                destination = self.root / case
                destination.mkdir(mode=0o700)
                data = release
                responses = replies.copy()
                if case == "compressed":
                    responses[hashed] = bytes([replies[hashed][0] ^ 127]) + replies[hashed][1:]
                else:
                    fields = next(line for line in release.splitlines()
                                  if line.endswith(fetcher.INDEX.encode())).split()
                    data = release.replace(fields[0], b"0" * 64)
                with (patch.object(fetcher.proof, "verify_gpg", side_effect=self.fake_gpg(data)),
                      patch.object(fetcher, "fetch", side_effect=self.fake_transport(responses)) as read):
                    with self.assertRaisesRegex(fetcher.Refused, "canonical-input-digest-mismatch"):
                        fetcher.stage(destination)
                self.assertEqual(read.call_count, 2)
                self.assertFalse((destination / "ovmf.deb").exists())
                self.assertFalse((destination / fetcher.proof.UBUNTU_ISO).exists())

    def test_bad_release_identity_and_duplicate_firmware_are_rejected(self):
        release, replies, _, hashed = self.fixture()
        for changed in (
            release.replace(b"Origin: Ubuntu", b"Origin: Unknown"), release.replace(b"yes", b"no"),
            release.replace(b"SHA256:", b"SHA1:"), release.replace(b"Packages.xz", b"Packages.gz"),
        ):
            with self.assertRaises(fetcher.Refused):
                fetcher.signed_index_checks(changed)
        raw = lzma.decompress(replies[hashed])
        doubled = self.root / "Packages"
        doubled.write_bytes(raw + raw)
        with self.assertRaisesRegex(fetcher.Refused, "ambiguous-canonical-ovmf-package"):
            fetcher.ovmf_record(doubled)


if __name__ == "__main__":
    unittest.main()
