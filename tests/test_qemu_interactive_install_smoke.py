"""Keep QEMU acceleration fallback narrow and fail closed."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "qemu-interactive-install-smoke.py"
SPEC = importlib.util.spec_from_file_location("qemu_interactive_install_smoke", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class QemuAccelerationFallbackTests(unittest.TestCase):
    def test_exact_host_kvm_permission_failure_allows_tcg_retry(self):
        log = (
            "qemu-system-x86_64: -accel kvm: Could not access KVM kernel module: Permission denied\n"
            "qemu-system-x86_64: -accel kvm: failed to initialize kvm: Permission denied\n"
        )
        self.assertTrue(MODULE.should_retry_with_tcg("kvm", log))

    def test_guest_or_other_qemu_failures_are_not_hidden(self):
        log = (
            "qemu-system-x86_64: Could not open '/tmp/target.raw': Permission denied\n"
            "qemu-system-x86_64: failed to initialize kvm: Permission denied\n"
        )
        self.assertFalse(MODULE.should_retry_with_tcg("kvm", log))
        self.assertFalse(MODULE.should_retry_with_tcg(
            "kvm", "qemu-system-x86_64: failed to initialize kvm: Invalid argument\n"
        ))

    def test_tcg_never_retries_itself(self):
        log = (
            "qemu-system-x86_64: -accel kvm: Could not access KVM kernel module: Permission denied\n"
            "qemu-system-x86_64: -accel kvm: failed to initialize kvm: Permission denied\n"
        )
        self.assertFalse(MODULE.should_retry_with_tcg("tcg", log))

    def test_about_capture_closes_first_session_components_before_screenshot(self):
        source = SCRIPT.read_text(encoding="utf-8")
        start = source.index('if b"LOCALZET_CANDIDATE_ABOUT_CAPTURE_READY"')
        end = source.index('if b"LOCALZET_CANDIDATE_APPEARANCE_CAPTURE_READY"', start)
        about_handler = source[start:end]
        self.assertIn('self.key("alt-f4")', about_handler)
        self.assertLess(about_handler.index('self.key("alt-f4")'),
                        about_handler.index('self.capture("about")'))


if __name__ == "__main__":
    unittest.main()
