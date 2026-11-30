from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts/ci/office-roundtrip-check.py"


class OfficeRoundTripTests(unittest.TestCase):
    def make_archive(self, directory: Path, name: str, members: dict[str, str]) -> Path:
        path = directory / name
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            for member, content in members.items():
                archive.writestr(member, content)
        return path

    def run_checker(self, path: Path, kind: str, marker: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CHECKER), str(path), kind, marker],
            cwd=ROOT, capture_output=True, text=True,
        )

    def test_xlsx_shared_string_edit_is_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.make_archive(Path(temp), "review.xlsx", {
                "xl/worksheets/sheet1.xml": "<worksheet/>",
                "xl/sharedStrings.xml": "<sst><si><t>LOCALZET XLSX ROUNDTRIP</t></si></sst>",
            })
            result = self.run_checker(path, "xlsx", "LOCALZET XLSX ROUNDTRIP")
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_xlsx_inline_string_edit_is_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.make_archive(Path(temp), "review.xlsx", {
                "xl/worksheets/sheet1.xml": '<worksheet><c r="C5" t="inlineStr"><is><t>LOCALZET XLSX ROUNDTRIP</t></is></c></worksheet>',
            })
            result = self.run_checker(path, "xlsx", "LOCALZET XLSX ROUNDTRIP")
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_pptx_slide_edit_is_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.make_archive(Path(temp), "review.pptx", {
                "ppt/slides/slide1.xml": "<p:sld><a:t>LOCALZET PPTX ROUNDTRIP</a:t></p:sld>",
            })
            result = self.run_checker(path, "pptx", "LOCALZET PPTX ROUNDTRIP")
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_wrong_format_or_missing_marker_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.make_archive(Path(temp), "review.xlsx", {
                "xl/worksheets/sheet1.xml": "<worksheet><c>42</c></worksheet>",
            })
            self.assertNotEqual(self.run_checker(path, "xlsx", "missing").returncode, 0)
            self.assertNotEqual(self.run_checker(path, "pptx", "missing").returncode, 0)

    def test_invalid_archive_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "broken.xlsx"
            path.write_text("not a zip", encoding="utf-8")
            self.assertNotEqual(self.run_checker(path, "xlsx", "marker").returncode, 0)


if __name__ == "__main__":
    unittest.main()
