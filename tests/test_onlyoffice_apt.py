import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ci/audit-onlyoffice-apt.sh"
WORKFLOW = (ROOT / ".github/workflows/onlyoffice-apt-provenance.yml").read_text()


class OnlyOfficeAptTests(unittest.TestCase):
    def test_signed_channel_is_scoped_and_fail_closed(self):
        source = SCRIPT.read_text()
        self.assertIn("https://download.onlyoffice.com/GPG-KEY-ONLYOFFICE", source)
        self.assertIn("E09CA29F6E178040EF22B4098320CA65CB2DE8E5", source)
        self.assertIn("signed-by=$work/onlyoffice.gpg", source)
        self.assertIn("Dir::Etc::sourcelist=$source_list", source)
        self.assertIn("Dir::State::lists=$apt_root/lists", source)
        self.assertIn("chown _apt:root", source)
        self.assertIn('chmod 0755 "$work"', source)
        self.assertIn('chmod 0644 "$work/onlyoffice.gpg" "$source_list"', source)
        self.assertIn('download_dir="$work/download"', source)
        self.assertIn('chown _apt:root "$download_dir"', source)
        self.assertIn('chown _apt:root "$work/source"', source)
        self.assertIn('candidate="$(apt-cache "${apt_options[@]}" policy onlyoffice-desktopeditors', source)
        self.assertNotIn("/etc/apt/sources.list.d", source)
        self.assertNotIn("/usr/share/keyrings/onlyoffice.gpg", source)
        self.assertIn("Acquire::AllowInsecureRepositories=false", source)
        self.assertIn("APT::Get::AllowUnauthenticated=false", source)
        self.assertNotRegex(source, r"(?im)^\\s*deb\\s+\\[[^]]*trusted\\s*=\\s*yes")
        self.assertNotIn("apt-key", source)
        self.assertNotIn("allow-unauthenticated", source.lower().replace("apt::get::allowunauthenticated=false",""))
        self.assertIn("ubuntu-26.04", WORKFLOW)
        self.assertIn("audit-onlyoffice-apt.sh", WORKFLOW)
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


if __name__ == "__main__":
    unittest.main()
