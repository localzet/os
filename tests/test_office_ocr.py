import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts/ci/office_ocr.py"
spec = importlib.util.spec_from_file_location("office_ocr", MODULE_PATH)
office_ocr = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(office_ocr)


class OfficeOcrTests(unittest.TestCase):
    def test_exact_marker(self):
        self.assertTrue(office_ocr.contains_marker("LOCALZET XLSX RENDER", "LOCALZET XLSX RENDER"))

    def test_one_glyph_confusion_is_tolerated(self):
        self.assertTrue(office_ocr.contains_marker("LOCAIZET XLSX RENDER", "LOCALZET XLSX RENDER"))

    def test_cyrillic_visual_confusables_are_normalized(self):
        # Tesseract produced these Cyrillic glyphs for the actual PPTX window.
        self.assertTrue(office_ocr.contains_marker("LOCALZET РРТХ RENDER", "LOCALZET PPTX RENDER"))
        self.assertTrue(office_ocr.contains_marker("ЛОСАЛЗЕТ РРТХ RENDER", "LOCALZET PPTX RENDER"))

    def test_two_glyph_errors_are_rejected(self):
        self.assertFalse(office_ocr.contains_marker("LOCAIZET XISX RENDER", "LOCALZET XLSX RENDER"))

    def test_non_contiguous_or_wrong_format_marker_is_rejected(self):
        self.assertFalse(office_ocr.contains_marker("LOCALZET OTHER XLSX RENDER", "LOCALZET XLSX RENDER"))
        self.assertFalse(office_ocr.contains_marker("LOCALZET PPTX RENDER", "LOCALZET XLSX RENDER"))


if __name__ == "__main__":
    unittest.main()
