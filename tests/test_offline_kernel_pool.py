"""Dry fixtures for the read-only authenticated ISO package-chain observation."""
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/offline-kernel-pool.py"
spec = importlib.util.spec_from_file_location("offline_kernel_pool", SCRIPT)
probe = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = probe
spec.loader.exec_module(probe)

IMAGE = "linux-image-7.0.0-30-generic"
META = "linux-generic-hwe-24.04"
VERSION = "7.0.0-30.30"
IMAGE_DEB = f"pool/main/l/linux/{IMAGE}_{VERSION}_amd64.deb"
META_DEB = f"pool/main/l/linux/{META}_{VERSION}_amd64.deb"
INDEX = "main/binary-amd64/Packages"


def digest(data):
    return hashlib.sha256(data).hexdigest()


class MockIso:
    def __init__(self, path, scratch, blobs):
        self.scratch = scratch
        self.blobs = blobs
        self.files = set(blobs)
        self.seq = 0

    def extract(self, path):
        self.seq += 1
        target = self.scratch / f"source-{self.seq}"
        target.write_bytes(self.blobs[path])
        return target


def stage(root):
    for directory in ("boot", "usr/lib/modules/7.0.0-30-generic", "var/lib/dpkg", "etc/apt/sources.list.d"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / "boot/vmlinuz-7.0.0-30-generic").write_bytes(b"kernel")
    (root / "boot/initrd.img-7.0.0-30-generic").write_bytes(b"initrd")
    status = "".join(
        f"Package: {name}\nStatus: install ok installed\nVersion: {VERSION}\nArchitecture: amd64\n\n"
        for name in (IMAGE, META)
    )
    (root / "var/lib/dpkg/status").write_text(status, encoding="utf-8")
    (root / "etc/apt/sources.list.d/cdrom.sources").write_text(
        "# fixed-source data\nTypes: deb\nURIs: file:/cdrom/\nSuites: resolute\n"
        "Components: main\nArchitectures: amd64\n"
        "Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n",
        encoding="utf-8",
    )


def image_bytes():
    payloads = {"/" + IMAGE_DEB: b"exact image payload", "/" + META_DEB: b"exact meta payload"}
    packages = "".join(
        f"Package: {name}\nVersion: {VERSION}\nArchitecture: amd64\nFilename: {relative}\n"
        f"Size: {len(payloads['/' + relative])}\nSHA256: {digest(payloads['/' + relative])}\n\n"
        for name, relative in ((IMAGE, IMAGE_DEB), (META, META_DEB))
    ).encode()
    return {
        **payloads,
        "/casper/localzet.manifest": f"{IMAGE} {VERSION}\n{META} {VERSION}\n".encode(),
        "/casper/install-sources.yaml": b"- id: localzet-desktop\n",
        "/dists/resolute/" + INDEX: packages,
        "/dists/resolute/Release": f"Codename: resolute\nSHA256:\n {digest(packages)} {len(packages)} {INDEX}\n".encode(),
        "/dists/resolute/Release.gpg": b"detached signature",
    }


class OfflineKernelPoolTests(unittest.TestCase):
    def run_audit(self, blobs, gpg_status=0):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            stage(root)
            catalog = root / "trusted-upstream.yaml"
            catalog.write_text(f"version: 2\nkernel:\n  default: {META}\n", encoding="utf-8")
            factory = lambda path, scratch: MockIso(path, scratch, blobs)
            with patch.object(probe, "Iso", side_effect=factory), \
                    patch.object(probe.subprocess, "run", return_value=SimpleNamespace(returncode=gpg_status)) as gpg:
                result = probe.audit(root, root / "authentic-repack.iso", catalog)
            return result, gpg.call_args

    def test_exact_baked_kernel_availability_requires_signed_index_and_verified_deb(self):
        report, command = self.run_audit(image_bytes())
        self.assertEqual(report["exact_reinstall_set"], "available")
        self.assertTrue(report["repacked_manifest_match"])
        self.assertEqual(report["causality"], "not-assessed")
        self.assertEqual(report["kernel_catalog"]["upstream_default"], META)
        self.assertIsNone(report["kernel_catalog"]["repacked_default"])
        self.assertEqual(report["kernel_catalog"]["legacy_reference"], "linux-generic")
        self.assertEqual({package["status"] for package in report["packages"]}, {"signed-payload-verified"})
        self.assertEqual(command.args[0][:5], ["gpgv", "--homedir", command.args[0][2], "--keyring",
                                               "/usr/share/keyrings/ubuntu-archive-keyring.gpg"])
        self.assertTrue(report["baked_kernels"][0]["modules"])

    def test_signed_index_can_name_absent_or_corrupt_payload(self):
        for replacement, expected in ((None, "indexed-payload-missing"), (b"different", "indexed-payload-hash-mismatch")):
            with self.subTest(expected=expected):
                blobs = image_bytes()
                if replacement is None:
                    blobs.pop("/" + IMAGE_DEB)
                else:
                    blobs["/" + IMAGE_DEB] = replacement
                report, _ = self.run_audit(blobs)
                self.assertEqual(report["exact_reinstall_set"], "incomplete")
                self.assertEqual(next(p for p in report["packages"] if p["package"] == IMAGE)["status"], expected)

    def test_invalid_signature_or_index_cannot_certify_any_payload(self):
        blobs = image_bytes()
        report, _ = self.run_audit(blobs, gpg_status=2)
        self.assertEqual(report["index_checks"][0]["status"], "release-signature-invalid")
        self.assertEqual(report["exact_reinstall_set"], "unavailable")
        blobs["/dists/resolute/" + INDEX] += b"\n"
        report, _ = self.run_audit(blobs)
        self.assertEqual(report["index_checks"][0]["status"], "package-index-hash-mismatch")
        self.assertEqual(report["exact_reinstall_set"], "unavailable")

    def test_wrong_repacked_manifest_cannot_be_used_as_evidence(self):
        blobs = image_bytes()
        blobs["/casper/localzet.manifest"] = f"{IMAGE} 0.0.0\n{META} {VERSION}\n".encode()
        report, command = self.run_audit(blobs)
        self.assertIsNone(command)
        self.assertEqual(report["reason"], "prepared-root-and-repacked-manifest-disagree")
        self.assertEqual(report["exact_reinstall_set"], "unavailable")
        self.assertTrue(report["baked_installed"])

    def test_rejects_non_local_source_without_changing_trust(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            stage(root)
            path = root / "etc/apt/sources.list.d/cdrom.sources"
            path.unlink()
            mode, sources = probe.local_sources(root)
            self.assertEqual(mode, "subiquity-cdrom-fallback")
            self.assertEqual(sources[0].components, ("main", "restricted"))
            path.write_text("Types: deb\nURIs: https://example.invalid\nSuites: resolute\nComponents: main\n",
                            encoding="utf-8")
            with self.assertRaisesRegex(probe.Unavailable, "unsupported-effective-cdrom-uri"):
                probe.local_sources(root)

    def test_workflow_observation_is_read_only_before_disposable_cleanup(self):
        workflow = (ROOT / ".github/workflows/uefi-install-smoke.yml").read_text()
        start = workflow.index('echo "::group::Observe signed offline kernel packages (read-only)"')
        end = workflow.index('echo "::endgroup::"', start)
        block = workflow[start:end]
        self.assertIn("if ! timeout 180s python3 scripts/offline-kernel-pool.py", block)
        self.assertIn('dist/upstream/install-sources.yaml', block)
        self.assertIn('dist/localzet-subiquity-test.iso', block)
        self.assertNotIn("sudo ", block)
        self.assertNotIn("apt-get", block)
        self.assertNotIn("upload", block)
        self.assertGreater(workflow.index('sudo rm -rf -- "$RUNNER_TEMP/install-root"', start), end)


if __name__ == "__main__":
    unittest.main()
